from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from lib import backend_activation as a, backend_owner as o, quiesce


class ActivationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        self.root = home / "run"
        self.path = o.schedule_path(home / "profile")
        self.state = {"ActiveState": "inactive", "MainPID": "0", "Job": "0",
                      "UnitFileState": "disabled"}
        self.commands = []
        self.now = 0
        self.available = True
        self.stop_works = True

    def run_systemctl(self, *args):
        self.commands.append(args[0])
        self.assertTrue(o.activating(self.root))
        if args[0] == "start":
            self.assertEqual(o.selected(self.path), o.DAEMON)
            self.state.update(ActiveState="active", MainPID="123")
        elif args[0] == "stop" and self.stop_works:
            self.state.update(ActiveState="inactive", MainPID="0")
        elif args[0] == "enable":
            self.state["UnitFileState"] = "enabled"

    def sleep(self, seconds):
        self.now += seconds

    def activate(self, **kw):
        options = dict(run=self.run_systemctl, register=lambda: "BACKEND_UNIT_READY",
                       check=lambda: True, inspect=lambda _: self.state.copy(),
                       probe=lambda root, pid, version: self.available and pid == 123 and version == "2.3.43",
                       clock=lambda: self.now, sleep=self.sleep)
        options.update(kw)
        return a.activate(self.path, "2.3.43", self.root, **options)

    def test_select_start_enable_and_idempotent(self):
        self.assertEqual(self.activate(), "BACKEND_ACTIVE")
        self.assertEqual(o.selected(self.path), o.DAEMON)
        self.assertEqual(self.commands, ["start", "enable"])
        self.assertEqual(self.activate(), "BACKEND_ACTIVE")
        self.assertEqual(self.commands, ["start", "enable"])
        self.assertFalse(o.activating(self.root))

    def test_probe_failure_restores_addon(self):
        self.available = False
        self.assertEqual(self.activate(), "BACKEND_ADDON_FALLBACK")
        self.assertEqual(self.commands, ["start", "stop"])
        self.assertEqual(o.selected(self.path), o.ADDON)

    def test_uncertain_stop_does_not_restore_addon(self):
        self.available = self.stop_works = False
        self.assertEqual(self.activate(), "BLOCKED_BACKEND_ROLLBACK")
        self.assertEqual(o.selected(self.path), o.DAEMON)

    def test_existing_unverified_daemon_never_stopped(self):
        o.select(self.path, o.DAEMON, self.root)
        self.state.update(ActiveState="active", MainPID="123")
        self.available = False
        self.assertEqual(self.activate(), "BLOCKED_BACKEND_EXISTING_UNIT")
        self.assertEqual(self.commands, [])
        self.assertEqual(o.selected(self.path), o.DAEMON)

    def test_gaming_session_prevents_start(self):
        self.root.mkdir(mode=0o700)
        quiesce.write_state(self.root, "session-v1", {"mode": "GAMING"})
        self.assertEqual(self.activate(), "DEFERRED_BACKEND_BUSY")
        self.assertEqual(self.commands, [])
        self.assertEqual(o.selected(self.path), o.ADDON)

    def test_kodi_lease_prevents_start(self):
        with o.addon(self.path, self.root):
            self.assertEqual(self.activate(), "DEFERRED_BACKEND_BUSY")
        self.assertEqual(self.commands, [])

    def test_unqualified_and_conflicting_unit(self):
        self.assertEqual(self.activate(check=lambda: False), "DEFERRED_BACKEND_RUNTIME")
        self.assertEqual(self.activate(register=lambda: "BLOCKED_BACKEND_UNIT_CONFLICT"),
                         "BLOCKED_BACKEND_UNIT_CONFLICT")
        self.assertEqual(self.commands, [])

    def test_active_unit_with_addon_owner_not_taken_over(self):
        self.state.update(ActiveState="active", MainPID="123")
        self.assertEqual(self.activate(), "BLOCKED_BACKEND_EXISTING_UNIT")
        self.assertEqual(self.commands, [])

    def test_daemon_does_not_dispatch_work_during_activation(self):
        worker = a.cloud_daemon.Daemon(self.path, self.root, "fixture", "2.3.43",
            observe=lambda root: {"route": "AVAILABLE", "presence": "PRESENT"}, log=Mock())
        worker.schedule = Mock()
        worker.catalog = Mock()
        worker.slot = Mock()
        worker.recovery = Mock()
        with quiesce._lock("backend-activation", o.EXCLUSIVE, self.root):
            worker.tick()
            self.assertEqual(worker.ticks, 1)
            worker.schedule.run.assert_not_called()
            worker.catalog.tick.assert_not_called()
            worker.slot.tick.assert_not_called()
            worker.recovery.tick.assert_not_called()
        worker.tick()
        worker.catalog.tick.assert_called_once()
        worker.slot.tick.assert_called_once()
        worker.recovery.tick.assert_called_once()

    def test_wrong_peer_blocks_readiness(self):
        with patch.object(a.socket, "socket") as sock:
            conn = sock.return_value.__enter__.return_value
            conn.getsockopt.return_value = a.struct.pack("iII", 124, 0, 0)
            self.assertFalse(a.ready(self.root, 123, "2.3.43"))
            conn.sendall.assert_not_called()


if __name__ == "__main__":
    unittest.main()
