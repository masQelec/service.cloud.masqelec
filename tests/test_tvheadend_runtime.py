import unittest

from types import SimpleNamespace
from unittest import mock

from lib import tvheadend_runtime as runtime
from lib import tvheadend_health as health


class RuntimeAdapterTests(unittest.TestCase):

    def test_unauthorized_no_runtime_changes(self):

        with mock.patch.object(
            runtime.install,
            "is_coreelec_root",
        ) as platform:

            self.assertEqual(
                runtime.run(
                    branch="21",
                    base="",
                    authorized=False,
                ),
                "NOT_AUTHORIZED",
            )

            platform.assert_not_called()

    def test_routine_notifications_suppressed(self):

        gui = mock.Mock()
        notifier = runtime.make_notifier(mock.Mock(), gui)

        for event in (
            "DEFERRED_ACTIVITY",
            "DOWNLOADING",
            "INSTALLING",
            "UPDATED",
        ):
            notifier(event)

        gui.Dialog.assert_not_called()

    def test_failure_notifications_preserved(self):

        for event in ("ROLLED_BACK", "RECOVERY_REQUIRED"):

            with self.subTest(event=event):

                gui = mock.Mock()
                notifier = runtime.make_notifier(mock.Mock(), gui)

                notifier(event)

                gui.Dialog.return_value.notification.assert_called_once_with(
                    "Cloud masQelec",
                    runtime.NOTIFICATIONS[event][0],
                    gui.NOTIFICATION_ERROR,
                    5000,
                    False,
                )

    def test_offline_service_recovery_allowed(self):

        stopped = health.ServiceState(
            "loaded",
            "inactive",
            "dead",
            0,
            0,
            "disabled",
        )

        with mock.patch.object(
            runtime.activity,
            "check_kodi_activity",
            return_value=SimpleNamespace(
                allowed=True
            ),
        ), mock.patch.object(
            runtime.health,
            "read_service",
            return_value=stopped,
        ), mock.patch.object(
            runtime.health,
            "find_tvheadend_processes",
            return_value=(),
        ):

            self.assertTrue(
                runtime.recovery_allowed(
                    mock.Mock(),
                    mock.Mock(),
                )
            )


if __name__ == "__main__":
    unittest.main()
