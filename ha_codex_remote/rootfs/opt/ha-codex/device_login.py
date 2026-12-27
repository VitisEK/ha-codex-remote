"""Run the official Codex device login behind the admin-only Ingress."""
import base64
import json
import math
import os
import re
import socketserver
import stat
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlencode

VERIFY_URL = "https://auth.openai.com/codex/device"
ANSI = re.compile(re.escape(chr(27)) + r"\[[0-?]*[ -/]*[@-~]")
USER_CODE = re.compile(r"[A-Z0-9]{4,8}(?:-[A-Z0-9]{4,8}){1,2}")
ACTOR_ID = re.compile(r"[a-f0-9]{32}")
AUDIT_RESULTS = frozenset({"requested", "generated", "failed"})
AUDIT_LIMIT = 100
AUDIT_BYTES = 16 * 1024
PAIR_INTERVAL = 30


class PairingAudit:
    """Keep admission and redacted results in a private, bounded history."""

    def __init__(self, directory):
        self.directory = directory
        self.path = directory / "events.json"
        self.lock = threading.Lock()
        self.in_flight = False
        self.next_request = 0.0
        self.recovered = False

    def check_directory(self):
        # /data itself is root-owned. Do not repair potentially hostile paths.
        info = self.directory.lstat()
        if info.st_uid != 0 or info.st_mode != (stat.S_IFDIR | 0o700):
            raise OSError("Unsafe pairing history directory")

    def read(self):
        try:
            self.check_directory()
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return []
        with os.fdopen(fd, "rb") as source:
            info = os.fstat(fd)
            if (info.st_uid != 0 or info.st_mode != (stat.S_IFREG | 0o600)
                    or info.st_nlink != 1 or info.st_size > AUDIT_BYTES):
                raise OSError("Unsafe pairing history file")
            raw = source.read(AUDIT_BYTES + 1)
            if len(raw) > AUDIT_BYTES:
                raise ValueError("Oversized pairing history")
            events = json.loads(raw)
        if not isinstance(events, list) or len(events) > AUDIT_LIMIT:
            raise ValueError("Invalid pairing history")
        for event in events:
            if (not isinstance(event, dict)
                    or event.keys() != {"at", "actor", "event", "result"}
                    or event["event"] != "remote_pair"
                    or not isinstance(event["result"], str)
                    or event["result"] not in AUDIT_RESULTS
                    or not isinstance(event["actor"], str)
                    or not ACTOR_ID.fullmatch(event["actor"])):
                raise ValueError("Invalid pairing history entry")
            if not isinstance(event["at"], str) or not re.fullmatch(
                    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", event["at"]):
                raise ValueError("Invalid pairing history timestamp")
            datetime.fromisoformat(event["at"])
        return events

    def append(self, events, actor, result, now):
        self.directory.mkdir(mode=0o700, exist_ok=True)
        self.check_directory()
        for stale in self.directory.glob(".events-*"):
            stale.unlink()
        events = (events + [{
            "at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "actor": actor,
            "event": "remote_pair",
            "result": result,
        }])[-AUDIT_LIMIT:]
        record = json.dumps(events, separators=(",", ":"), ensure_ascii=True).encode("ascii")
        if len(record) > AUDIT_BYTES:
            raise ValueError("Oversized pairing history")
        fd, temp = tempfile.mkstemp(prefix=".events-", dir=self.directory)
        try:
            with os.fdopen(fd, "wb") as target:
                target.write(record)
                target.flush()
                os.fsync(target.fileno())
            os.replace(temp, self.path)
            directory = os.open(self.directory, os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            Path(temp).unlink(missing_ok=True)

    def begin(self, actor):
        with self.lock:
            if self.in_flight:
                return PAIR_INTERVAL
            now_mono = time.monotonic()
            if now_mono < self.next_request:
                return math.ceil(self.next_request - now_mono)
            events = self.read()
            now = datetime.now(timezone.utc)
            if not self.recovered:
                # Recover the cooldown once, then use a monotonic clock.
                self.recovered = True
                for event in reversed(events):
                    if event["result"] == "requested":
                        elapsed = (now - datetime.fromisoformat(event["at"])).total_seconds()
                        remaining = PAIR_INTERVAL - max(0.0, elapsed)
                        if remaining > 0:
                            self.next_request = now_mono + remaining
                            return math.ceil(remaining)
                        break
            self.append(events, actor, "requested", now)
            self.in_flight = True
            self.next_request = now_mono + PAIR_INTERVAL
            return None

    def finish(self, actor, result):
        with self.lock:
            try:
                self.append(self.read(), actor, result, datetime.now(timezone.utc))
            finally:
                self.in_flight = False

    def history(self):
        with self.lock:
            return self.read()


class DeviceLogin:
    def __init__(self, host, user_args, restricted, runtime):
        self.host = host
        self.user_args = user_args
        self.restricted = restricted
        self.lock = threading.Lock()
        self.state = {"phase": "idle"}
        self.process = None
        self.closed = False
        self.pairing_audit = PairingAudit(Path("/data/pairing-audit"))
        path = runtime / "device-login.sock"
        path.unlink(missing_ok=True)
        login = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def reply(self, status, data, retry_after=None):
                body = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Cache-Control", "no-store")
                if retry_after is not None:
                    self.send_header("Retry-After", str(retry_after))
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def pairing_actor(self):
                # nginx overwrites this header after checking Supervisor origin and allowlist.
                headers = self.headers.get_all("X-Codex-Pair-Actor", [])
                if (len(headers) == 1 and ACTOR_ID.fullmatch(headers[0])
                        and headers[0] in login.host.opts["allowed_user_ids"]):
                    return headers[0]
                return None

            def do_GET(self):
                if self.path == "/remote-pair/audit":
                    if self.pairing_actor() is None:
                        self.reply(403, {"phase": "error"})
                        return
                    try:
                        events = login.pairing_audit.history()
                    except (OSError, ValueError, TypeError):
                        self.reply(503, {"phase": "error"})
                        return
                    self.reply(200, {"events": events})
                    return
                if self.path != "/device-login":
                    self.reply(404, {"phase": "error"})
                    return
                with login.lock:
                    state = login.state
                self.reply(200, state)

            def do_POST(self):
                if self.headers.get("X-Codex-Login") != "start":
                    self.reply(403, {"phase": "error"})
                    return
                if self.path == "/remote-pair":
                    actor = self.pairing_actor()
                    if actor is None:
                        self.reply(403, {"phase": "error"})
                        return
                    try:
                        pairing, retry_after = login.audited_pair(actor)
                    except (OSError, ValueError, TypeError):
                        self.reply(503, {"phase": "error"})
                        return
                    if retry_after is not None:
                        self.reply(429, {"phase": "rate_limited"}, retry_after)
                    else:
                        self.reply(200 if pairing else 502, pairing or {"phase": "error"})
                elif self.path == "/device-login":
                    self.reply(202, login.start())
                else:
                    self.reply(404, {"phase": "error"})

        self.server = socketserver.ThreadingUnixStreamServer(str(path), Handler)
        os.chown(path, 0, 33)  # nginx worker group (www-data)
        path.chmod(0o660)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def start(self):
        with self.lock:
            if not self.closed and self.state["phase"] not in ("starting", "pending"):
                self.state = {"phase": "starting"}
                threading.Thread(target=self.run, daemon=True).start()
            return self.state

    def run(self):
        phase = "error"
        timer = None
        proc = None
        try:
            code, out, err = self.host.agent("codex", "login", "status", timeout=10)
            if code == 0 and "chatgpt" in (out + err).lower():
                phase = "signed_in"
                return
            with self.lock:
                if self.closed:
                    return
                proc = subprocess.Popen(
                    self.restricted(["codex", "login", "--device-auth"], self.host.workspace),
                    env=self.host.env, cwd="/", **self.user_args(self.host.uid),
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, text=True, errors="replace",
                )
                self.process = proc
            timer = threading.Timer(915, proc.kill)
            timer.daemon = True
            timer.start()
            seen_url = False
            for line in proc.stdout:
                value = ANSI.sub("", line).strip()
                if value == VERIFY_URL:
                    seen_url = True
                elif seen_url and USER_CODE.fullmatch(value):
                    with self.lock:
                        self.state = {"phase": "pending", "code": value}
            if proc.wait() == 0:
                phase = "signed_in"
        except OSError:
            pass
        finally:
            if timer:
                timer.cancel()
            if proc:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
                proc.stdout.close()
            with self.lock:
                self.process = None
                self.state = {"phase": phase}

    def pair_remote(self):
        code, output, _ = self.host.agent("codex", "remote-control", "pair", "--json", timeout=20)
        if code:
            return None
        try:
            result = json.loads(output)
            token = result["pairingCode"]
            if not isinstance(token, str) or not token or len(token) > 1600:
                return None
            link = "https://chatgpt.com/codex/pair?" + urlencode({"pairing_code": token})
            png = subprocess.run(
                ["qrencode", "-t", "PNG", "-s", "6", "-o", "-"],
                input=link.encode(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                check=True, timeout=5,
            ).stdout
            return {
                "link": link,
                "qr": "data:image/png;base64," + base64.b64encode(png).decode("ascii"),
                "manualCode": result.get("manualPairingCode"),
                "expiresAt": result["expiresAt"],
            }
        except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
            return None

    def audited_pair(self, actor):
        wait = self.pairing_audit.begin(actor)
        if wait is not None:
            return None, wait
        pairing = None
        try:
            pairing = self.pair_remote()
        finally:
            # Never return a credential unless its success was recorded.
            self.pairing_audit.finish(actor, "generated" if pairing else "failed")
        return pairing, None

    def close(self):
        with self.lock:
            self.closed = True
            if self.process and self.process.poll() is None:
                self.process.terminate()
        self.server.shutdown()
        self.server.server_close()
