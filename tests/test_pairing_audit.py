import http.client
import json
import os
from pathlib import Path
import socket
import stat
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import Mock, patch

import device_login


ACTOR = "a" * 32
OTHER = "b" * 32


class PairingAdmission(unittest.TestCase):
    def test_audit_failure_never_starts_pairing_or_replies_with_credential(self):
        login = device_login.DeviceLogin.__new__(device_login.DeviceLogin)
        login.pairing_audit = Mock()
        login.pair_remote = Mock(return_value={"manualCode": "synthetic"})

        login.pairing_audit.begin.side_effect = OSError
        with self.assertRaises(OSError):
            login.audited_pair(ACTOR)
        login.pair_remote.assert_not_called()

        login.pairing_audit.begin.side_effect = None
        login.pairing_audit.begin.return_value = None
        login.pairing_audit.finish.side_effect = OSError
        with self.assertRaises(OSError):
            login.audited_pair(ACTOR)
        login.pairing_audit.finish.assert_called_once_with(ACTOR, "generated")


class UnixHttp(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=3)
        self.path = str(path)

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


@unittest.skipUnless(os.name == "posix" and os.geteuid() == 0, "verifies root-only Linux audit storage")
class PairingHistory(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.audit = device_login.PairingAudit(self.root / "audit")

    def test_global_interval_recovered_after_restart_and_single_flight(self):
        self.assertIsNone(self.audit.begin(ACTOR))
        self.assertEqual(self.audit.begin(OTHER), device_login.PAIR_INTERVAL)
        restarted = device_login.PairingAudit(self.audit.directory)
        self.assertGreater(restarted.begin(OTHER), 0)
        self.audit.finish(ACTOR, "failed")
        self.assertGreater(self.audit.begin(OTHER), 0)
        events = self.audit.history()
        self.assertEqual([x["result"] for x in events], ["requested", "failed"])
        self.assertEqual({x["actor"] for x in events}, {ACTOR})

    def test_bounded_history_and_private_files(self):
        self.audit.read()
        now = datetime.now(timezone.utc)
        self.audit.append([{
            "at": "2026-01-01T00:00:00Z", "actor": OTHER,
            "event": "remote_pair", "result": "requested",
        }] * device_login.AUDIT_LIMIT, ACTOR, "generated", now)
        self.assertEqual(stat.S_IMODE(self.audit.directory.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.audit.path.stat().st_mode), 0o600)
        self.assertEqual(len(self.audit.history()), device_login.AUDIT_LIMIT)
        self.assertEqual(self.audit.history()[-1]["actor"], ACTOR)
        self.assertLess(self.audit.path.stat().st_size, device_login.AUDIT_BYTES)
        self.audit.path.unlink()
        unrelated = self.root / "not-the-audit"
        unrelated.write_text("unchanged", encoding="utf-8")
        self.audit.path.symlink_to(unrelated)
        with self.assertRaises(OSError):
            self.audit.begin(ACTOR)
        self.assertEqual(unrelated.read_text(encoding="utf-8"), "unchanged")

    def test_panel_admits_only_allowed_actor_records_no_pairing_data(self):
        host = Mock(opts={"allowed_user_ids": [ACTOR]})
        with patch.object(device_login, "PairingAudit", return_value=self.audit):
            login = device_login.DeviceLogin(host, None, None, self.root)
        self.addCleanup(login.close)
        login.pair_remote = Mock(return_value={"manualCode": "synthetic-secret"})

        def request(method, path, actor, *, intent=True):
            connection = UnixHttp(self.root / "device-login.sock")
            try:
                headers = {"X-Codex-Pair-Actor": actor} if actor is not None else {}
                if intent:
                    headers["X-Codex-Login"] = "start"
                connection.request(method, path, headers=headers)
                response = connection.getresponse()
                return response.status, response.getheader("Retry-After"), json.loads(response.read())
            finally:
                connection.close()

        pair, history = "/remote-pair", "/remote-pair/audit"
        for invalid in (None, OTHER, ACTOR.upper()):
            self.assertEqual(request("POST", pair, invalid)[0], 403)
            self.assertEqual(request("GET", history, invalid)[0], 403)
        self.assertEqual(request("POST", pair, ACTOR, intent=False)[0], 403)
        login.pair_remote.assert_not_called()
        self.assertEqual(request("POST", pair, ACTOR)[0], 200)
        status, retry_after, _ = request("POST", pair, ACTOR)
        self.assertEqual(status, 429)
        self.assertGreater(int(retry_after), 0)
        login.pair_remote.assert_called_once()
        status, _, data = request("GET", history, ACTOR, intent=False)
        self.assertEqual(status, 200)
        self.assertNotIn("synthetic-secret", json.dumps(data))
        self.assertEqual([x["result"] for x in data["events"]], ["requested", "generated"])
        self.assertEqual({x["actor"] for x in data["events"]}, {ACTOR})


if __name__ == "__main__":
    unittest.main()
