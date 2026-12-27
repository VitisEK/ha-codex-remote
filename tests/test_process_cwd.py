import os
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import isolate
import start


class ProcessCwd(unittest.TestCase):
    workspace = Path("/synthetic/work space; --cwd")

    def assert_launch(self, launch, uid, cwd, args):
        launch.assert_called_once()
        call = launch.call_args
        self.assertEqual(call.kwargs["cwd"], "/")
        self.assertEqual(call.kwargs["user"], uid)
        self.assertEqual(call.args[0], start.restricted(args, cwd))

    def test_commands(self):
        for uid, args in [(10000, ["codex", "--version"]), (10001, ["xauth", "info"])]:
            with self.subTest(uid=uid), patch.object(start.sp, "run") as launch:
                start.command(args, {}, uid, self.workspace)
                self.assert_launch(launch, uid, self.workspace, args)

    def test_device_login(self):
        login = start.DeviceLogin.__new__(start.DeviceLogin)
        login.host = Mock(uid=10000, env={}, workspace=self.workspace)
        login.host.agent.return_value = (1, "", "")
        login.lock, login.closed = threading.Lock(), False
        login.user_args, login.restricted = start.user_args, start.restricted
        with patch.object(start.sp, "Popen", side_effect=OSError) as launch:
            login.run()
            self.assert_launch(launch, 10000, self.workspace, ["codex", "login", "--device-auth"])
            self.assertEqual(login.state, {"phase": "error"})

    def test_wrapper(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root / "isolate.py"
            script.write_bytes(Path(isolate.__file__).read_bytes())
            script.chmod(0o644)
            root.chmod(0o755)
            workspace = root / self.workspace.name
            workspace.mkdir(mode=0o755)
            workspace.chmod(0o755)
            credentials = start.user_args(65534) if os.geteuid() == 0 else {}

            def run(cwd):
                argv = start.restricted(["/bin/pwd"], cwd)
                argv[argv.index("/opt/ha-codex/isolate.py")] = str(script)
                return subprocess.run(argv, cwd="/", env={}, capture_output=True,
                                      text=True, timeout=5, **credentials)

            result = run(workspace)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), str(workspace.resolve()))
            workspace.chmod(0)
            for cwd in (workspace, root / "missing", "."):
                with self.subTest(cwd=cwd):
                    result = run(cwd)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(result.stdout, "")
