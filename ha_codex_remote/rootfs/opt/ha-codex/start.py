#!/usr/bin/env python3
"""Manage only processes inside this add-on. Credentials never enter the status UI."""
import json
import os
import re
import secrets
import signal
import shutil
import subprocess as sp
import threading
import tempfile
import time
import urllib.request
from pathlib import Path

import config_read
from device_login import DeviceLogin

DATA = Path("/data")
RUNTIME = Path("/run/ha-codex")
CDP = "http://127.0.0.1:9222"
DEFAULTS = {
    "config_read_enabled": False, "config_read_files": [],
    "remote_auto_start": True, "allowed_user_ids": [],
    "browser_mode": "desktop", "browser_persistent_profile": True,
    "browser_width": 1440, "browser_height": 900,
    "browser_start_url": "about:blank",
}


def options(raw):
    result = DEFAULTS | raw
    for name in ("remote_auto_start", "browser_persistent_profile"):
        if type(result[name]) is not bool:
            raise ValueError(f"{name} must be a boolean")
    if result["browser_mode"] not in ("disabled", "headless", "desktop"):
        raise ValueError("Invalid browser_mode")
    ids = result["allowed_user_ids"]
    if not isinstance(ids, list) or not all(
        isinstance(value, str) and re.fullmatch(r"[a-f0-9]{32}", value) for value in ids
    ):
        raise ValueError("Invalid allowed_user_ids")
    for name, low, high in (("browser_width", 800, 2560), ("browser_height", 600, 1600)):
        if type(result[name]) is not int or not low <= result[name] <= high:
            raise ValueError(f"Invalid {name}")
    url = result["browser_start_url"]
    if not isinstance(url, str) or not (url == "about:blank" or url.startswith(("http://", "https://"))):
        raise ValueError("browser_start_url must be about:blank or an HTTP(S) URL")
    return result


def private_dir(path, uid, gid):
    # Refuse symlinks before changing ownership. Never change host /config permissions.
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink() or not path.is_dir():
        raise RuntimeError(f"Unsafe persistent directory: {path}")
    os.chown(path, uid, gid, follow_symlinks=False)
    os.chmod(path, 0o700)


def env_for(home, user):
    # Explicit allowlist: don't pass SUPERVISOR_TOKEN or other host secrets.
    return {
        "HOME": str(home), "USER": user, "LOGNAME": user,
        "PATH": "/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8",
        "TERM": "xterm-256color",
    }


def user_args(uid, umask=0o077, extra_groups=()):
    return {"user": uid, "group": uid, "extra_groups": list(extra_groups), "umask": umask}


def restricted(args, cwd):
    # Popen changes directory before dropping privileges. Only isolate.py may enter cwd.
    return ["/usr/bin/setpriv", "--no-new-privs", "/usr/bin/python3",
            "/opt/ha-codex/isolate.py", "--cwd", os.fspath(cwd), *args]


def command(args, env, uid, cwd, timeout=30):
    try:
        p = sp.run(restricted(args, cwd), env=env, cwd="/", **user_args(uid), capture_output=True,
                   text=True, timeout=timeout, errors="replace")
        return p.returncode, p.stdout, p.stderr
    except (OSError, sp.TimeoutExpired):
        return 124, "", ""


def log(msg):
    print(msg, flush=True)


def cdp_ready():
    try:
        with urllib.request.urlopen(CDP + "/json/version", timeout=1) as response:
            return isinstance(json.load(response).get("webSocketDebuggerUrl"), str)
    except Exception:
        return False


def daemon_running(code, output):
    if code != 0:
        return False
    try:
        return json.loads(output).get("status") == "running"
    except (ValueError, AttributeError):
        return False


class Service:
    def __init__(self, name, args, env=None, uid=0, cwd="/", quiet=False, umask=0o077, *, extra_groups=()):
        self.extra_groups = extra_groups
        self.umask = umask
        self.name, self.args, self.env, self.uid, self.cwd = name, args, env, uid, cwd
        self.quiet, self.process, self.next_start = quiet, None, 0

    def tick(self):
        if self.process is not None and self.process.poll() is None:
            return
        if time.monotonic() < self.next_start:
            return
        if self.process is not None:
            log(f"{self.name} exited; restarting")
        self.next_start = time.monotonic() + 5
        try:
            self.process = sp.Popen(
                restricted(self.args, self.cwd) if self.uid else self.args,
                env=self.env, cwd="/", start_new_session=True,
                **user_args(self.uid, self.umask, self.extra_groups),
                stdout=sp.DEVNULL if self.quiet else None,
                stderr=sp.DEVNULL if self.quiet else None,
            )
        except OSError:
            log(f"Unable to launch {self.name}")

    def stop(self):
        if self.process is not None and self.process.poll() is None:
            try:
                if self.name == "Chromium":
                    # Let Chromium flush tabs and cookies before stopping the display.
                    self.process.terminate()
                else:
                    os.killpg(self.process.pid, signal.SIGTERM)
                self.process.wait(timeout=5)
            except sp.TimeoutExpired:
                os.killpg(self.process.pid, signal.SIGKILL)
                self.process.wait()
            except ProcessLookupError:
                pass


class Host:
    def __init__(self, opts):
        self.opts = opts
        self.uid = 10000
        self.home = DATA / "agent-user"
        private_dir(self.home, self.uid, self.uid)
        codexhome = self.home / ".codex"
        private_dir(codexhome, self.uid, self.uid)
        self.workspace = self.home / "workspace"
        private_dir(self.workspace, self.uid, self.uid)
        self.env = env_for(self.home, "codexagent") | {"CODEX_HOME": str(codexhome)}
        config = codexhome / "config.toml"
        # Create defaults only once, without following an existing symlink.
        try:
            fd = os.open(config, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "w") as f:
                os.fchown(f.fileno(), self.uid, self.uid)
                f.write('cli_auth_credentials_store = "file"\nsandbox_mode = "workspace-write"\napproval_policy = "on-request"\n')
        except FileExistsError:
            pass
        self.stop_event = threading.Event()
        self.status = {"auth": "checking", "remote": "checking", "browser": "starting",
                       "browserMode": opts["browser_mode"], "agentMode": "unprivileged",
                       "autoStart": opts["remote_auto_start"], "mcp": "checking"}
        self.status_lock = threading.Lock()
        RUNTIME.mkdir(exist_ok=True, mode=0o755)
        if RUNTIME.is_symlink() or RUNTIME.stat().st_uid != 0 or RUNTIME.stat().st_mode & 0o022:
            raise RuntimeError("Unsafe runtime directory")
        config_read.publish(RUNTIME, opts["config_read_enabled"], opts["config_read_files"])
        terminal = RUNTIME / "terminal"
        private_dir(terminal, 0, 10002)
        terminal.chmod(0o2770)
        allowlist = RUNTIME / "allowed-users.conf"
        allowlist.write_text("".join(f"{value} 1;\n" for value in sorted(set(opts["allowed_user_ids"]))))
        allowlist.chmod(0o644)
        self.services = []
        self.remote_ready = False
        self.browser_check_at = 0
        self.temporary_profile = None
        self.setup()
        self.device_login = DeviceLogin(self, user_args, restricted, RUNTIME)

    def agent(self, *args, timeout=30):
        return command(list(args), self.env, self.uid, self.workspace, timeout)

    def set_status(self, **kwargs):
        with self.status_lock:
            self.status.update(kwargs)
            self.status["updatedAt"] = int(time.time())
            tmp = RUNTIME / "status.tmp"
            with tmp.open("w") as f:
                json.dump(self.status, f)
            os.chmod(tmp, 0o644)
            tmp.replace(RUNTIME / "status.json")

    def setup(self):
        code, version, _ = self.agent("codex", "--version")
        self.set_status(cli=version.strip() if code == 0 else "unknown")
        mode = self.opts["browser_mode"]
        # Reserved add-on-managed name. Never modify other MCP entries.
        if mode == "disabled":
            self.agent("codex", "mcp", "remove", "ha_embedded_browser")
            self.set_status(browser="disabled", mcp="disabled")
        else:
            code, _, _ = self.agent("codex", "mcp", "add", "ha_embedded_browser",
                                     "--", "playwright-mcp", "--cdp-endpoint", CDP)
            self.set_status(mcp="configured" if code == 0 else "error")
            if code:
                log("Browser MCP setup failed; see documentation to retry manually.")
            browser_home = DATA / "browser-home"
            private_dir(browser_home, 10001, 10001)
            if self.opts["browser_persistent_profile"]:
                profile = DATA / "browser-profile"
            else:
                profile = Path(tempfile.mkdtemp(prefix="ha-codex-browser-"))
                self.temporary_profile = profile
            private_dir(profile, 10001, 10001)
            width, height = self.opts["browser_width"], self.opts["browser_height"]
            env = env_for(browser_home, "codexbrowser")
            args = ["chromium", f"--user-data-dir={profile}", "--remote-debugging-address=127.0.0.1",
                    "--remote-debugging-port=9222", "--disable-dev-shm-usage", "--no-first-run",
                    "--no-default-browser-check", "--disable-setuid-sandbox", "--password-store=basic", "--disable-extensions",
                    f"--window-size={width},{height}"]
            existing_sessions = profile / "Default" / "Sessions"
            restore = self.opts["browser_persistent_profile"] and existing_sessions.is_dir()
            if restore:
                args.append("--restore-last-session")
            if mode == "headless":
                args.append("--headless=new")
            else:
                env["DISPLAY"] = ":99"
                authority = browser_home / ".Xauthority"
                env["XAUTHORITY"] = str(authority)
                result, _, _ = command(
                    ["xauth", "add", ":99", "MIT-MAGIC-COOKIE-1", secrets.token_hex(16)],
                    env, 10001, browser_home,
                )
                if result:
                    raise RuntimeError("Could not configure X11 authentication")
                self.services.extend([
                    Service("Xvfb", ["Xvfb", ":99", "-screen", "0", f"{width}x{height}x24",
                                     "-nolisten", "tcp", "-auth", str(authority)], env, 10001, quiet=True),
                    Service("Openbox", ["openbox"], env, 10001, quiet=True),
                    Service("VNC", ["x11vnc", "-display", ":99", "-localhost", "-rfbport", "5900",
                                    "-forever", "-shared", "-nopw", "-noxdamage"], env, 10001, quiet=True),
                    Service("noVNC", ["websockify", "--web", "/usr/share/novnc",
                                      "127.0.0.1:6080", "127.0.0.1:5900"], env, 10001, quiet=True),
                ])
                args.append("--start-maximized")
            if not restore:
                args.append(self.opts["browser_start_url"])
            self.services.append(Service("Chromium", args, env, 10001, quiet=True))
        self.services.extend([
            Service("Terminal", ["ttyd", "-i", str(RUNTIME / "terminal/ttyd.sock"), "-W", "-O",
                                 "-b", "/terminal", "--", "bash", "--noprofile", "--norc", "-c",
                                 "umask 077; exec bash --noprofile --norc -i"],
                    self.env, self.uid, str(self.workspace), quiet=True, umask=0o117, extra_groups=(10002,)),
            Service("Ingress", ["nginx", "-g", "daemon off;"], env_for(Path("/root"), "root")),
        ])

    def remote_tick(self):
        # The managed app server is the official implementation; no custom relay protocol.
        supported, _, _ = self.agent("codex", "remote-control", "pair", "--help")
        if supported:
            self.set_status(remote="unsupported")
            return
        auth, out, err = self.agent("codex", "login", "status")
        if auth == 124:
            self.set_status(auth="checking", remote="retrying")
            return
        if auth:
            self.remote_ready = False
            self.set_status(auth="login_required", remote="waiting_login")
            return
        if "api key" in (out + err).lower():
            self.remote_ready = False
            self.set_status(auth="chatgpt_required", remote="waiting_login")
            return
        self.set_status(auth="signed_in")
        if not self.opts["remote_auto_start"]:
            self.set_status(remote="manual")
            return
        code, output, _ = self.agent("codex", "app-server", "daemon", "version")
        running = daemon_running(code, output)
        if running and self.remote_ready:
            self.set_status(remote="started")
            return
        self.set_status(remote="starting")
        code, _, _ = self.agent("codex", "remote-control", "start", "--json", timeout=90)
        self.remote_ready = code == 0
        self.set_status(remote="started" if self.remote_ready else "retrying")
        if not self.remote_ready:
            log("Codex Remote start did not succeed. Will retry; use terminal to diagnose.")

    def watch_remote(self):
        while not self.stop_event.is_set():
            try:
                self.remote_tick()
            except Exception:
                self.set_status(remote="retrying")
                log("Remote health check failed; retrying.")
            self.stop_event.wait(20)

    def run(self):
        thread = threading.Thread(target=self.watch_remote, daemon=True)
        thread.start()
        log("HA Codex Remote started; enable pairing in the Ingress terminal.")
        try:
            while not self.stop_event.is_set():
                for service in self.services:
                    service.tick()
                if self.opts["browser_mode"] != "disabled" and time.monotonic() >= self.browser_check_at:
                    self.browser_check_at = time.monotonic() + 5
                    self.set_status(browser="ready" if cdp_ready() else "starting")
                self.stop_event.wait(1)
        finally:
            self.stop_event.set()
            self.device_login.close()
            # Don't block indefinitely on a transient connection during shutdown.
            thread.join(timeout=3)
            self.agent("codex", "remote-control", "stop", timeout=8)
            for service in reversed(self.services):
                service.stop()
            if self.temporary_profile is not None:
                shutil.rmtree(self.temporary_profile, ignore_errors=True)


def main():
    raw = json.loads((DATA / "options.json").read_text()) if (DATA / "options.json").exists() else {}
    host = Host(options(raw))
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: host.stop_event.set())
    host.run()


if __name__ == "__main__":
    main()
