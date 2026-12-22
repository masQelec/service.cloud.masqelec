import unittest

from types import SimpleNamespace
from unittest.mock import Mock, patch

from lib import cloud_daemon

import test_backend_reload as fixtures


class ReloadDecisionTests(unittest.TestCase):

    setUp = fixtures.ReloadTests.setUp

    def configure(self, changed=True):
        self.worker.revision_detector = Mock()
        self.worker.revision_detector.changed.return_value = changed
        self.worker.reload_due = 0
        self.worker.reload_requested = False

    def check(self):
        return cloud_daemon.Daemon.check_backend_revision(
            self.worker
        )

    def test_disabled_detector(self):
        self.worker.revision_detector = None
        self.assertFalse(self.check())

    def test_unchanged_source(self):
        self.configure(changed=False)

        self.assertFalse(self.check())
        self.assertFalse(self.worker.reload_requested)

    def test_changed_idle_source(self):
        self.configure()

        self.assertTrue(self.check())
        self.assertTrue(self.worker.reload_requested)

    def test_busy_ipc_defers_reload(self):
        self.configure()

        self.worker.ipc.enter_request()

        try:
            self.assertFalse(self.check())
            self.assertFalse(self.worker.reload_requested)
        finally:
            self.worker.ipc.leave_request()

    def test_gaming_skips_detector(self):
        self.configure()

        with patch.object(
            cloud_daemon,
            "operating_mode",
            return_value="GAMING",
        ):
            self.assertFalse(self.check())

        self.worker.revision_detector.changed.assert_not_called()

    def test_check_interval(self):
        self.configure(changed=False)

        with patch.object(
            cloud_daemon.time,
            "monotonic",
            side_effect=[100, 110, 161],
        ):
            self.check()
            self.check()
            self.check()

        self.assertEqual(
            self.worker.revision_detector.changed.call_count,
            2,
        )


if __name__ == "__main__":
    unittest.main()
