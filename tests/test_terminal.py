import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import start


class Terminal(unittest.TestCase):
    def test_service_groups(self):
        host = Mock(opts=start.options({"browser_mode": "headless"}), services=[],
                    uid=10000, workspace=Path("/workspace"), env={})
        host.agent.return_value = (0, "", "")
        with tempfile.TemporaryDirectory() as data, patch.object(start, "DATA", Path(data)):
            with patch.object(start, "private_dir"):
                start.Host.setup(host)
        self.assertEqual([s.name for s in host.services], ["Chromium", "Terminal", "Ingress"])
        for service in host.services:
            with self.subTest(service=service.name), patch.object(start.sp, "Popen") as launch:
                service.tick()
                args = launch.call_args.kwargs
                self.assertEqual(args["cwd"], "/")
                expected = start.restricted(service.args, service.cwd) if service.uid else service.args
                self.assertEqual(launch.call_args.args[0], expected)
                if service.name == "Terminal":
                    self.assertEqual(service.cwd, str(host.workspace))
                    self.assertEqual((args["user"], args["group"]), (10000, 10000))
                    self.assertEqual(args["extra_groups"], [10002])
                    self.assertEqual(args["umask"], 0o117)
                    self.assertTrue(service.args[-1].startswith("umask 077;"))
                else:
                    self.assertEqual(args["extra_groups"], [])
                    self.assertEqual(args["umask"], 0o077)
        self.assertEqual(start.user_args(10000)["extra_groups"], [])
