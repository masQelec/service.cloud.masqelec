import unittest

from unittest.mock import patch

from test_legacy_transaction import (
    RecoveryTests, PLAN,
    SimulatedPowerLoss, tx
)


class PostStartTests(RecoveryTests):

    def prepare_media_pending(self):

        self.ops.media_available = False

        self.assertEqual(
            self.run_recovery(PLAN),
            "DEFERRED_MEDIA_VERIFICATION"
        )

        self.assertEqual(
            self.phase(), "MOUNTS_HEALTHY"
        )

    def test_reboot_after_mount_health(self):

        self.prepare_media_pending()

        self.ops.running = False
        self.ops.configuration = "REFRESHED"
        self.ops.media_available = True

        self.assertEqual(
            self.run_recovery(),
            "RECOVERY_COMPLETED"
        )

        self.assertEqual(self.ops.install_calls, 1)
        self.assertEqual(self.ops.start_calls, 2)

        self.assertEqual(
            self.ops.configuration, "REFRESHED"
        )

        self.assert_completed()

    def test_activity_blocks_post_start_restart(self):

        self.prepare_media_pending()

        self.ops.running = False
        self.ops.idle_allowed = False

        self.assertEqual(
            self.run_recovery(),
            "DEFERRED_ACTIVITY"
        )

        self.assertEqual(self.ops.install_calls, 1)
        self.assertEqual(self.ops.start_calls, 1)

        self.assertTrue(self.current.exists())

    def test_reboot_before_archive(self):

        with patch.object(
            tx, "_archive",
            side_effect=SimulatedPowerLoss()
        ):

            with self.assertRaises(
                SimulatedPowerLoss
            ):
                self.run_recovery(PLAN)

        self.assertEqual(
            self.phase(), "MEDIA_VERIFIED"
        )

        self.ops.running = False
        self.ops.configuration = "REFRESHED"

        self.assertEqual(
            self.run_recovery(),
            "RECOVERY_COMPLETED"
        )

        self.assertEqual(self.ops.install_calls, 1)
        self.assertEqual(self.ops.start_calls, 2)

        self.assert_completed()

    def test_unknown_configuration_after_reboot(self):

        self.prepare_media_pending()

        self.ops.running = False
        self.ops.configuration = "UNKNOWN"

        self.assertEqual(
            self.run_recovery(),
            "BLOCKED_CONFIGURATION_CHANGED"
        )

        self.assertEqual(self.ops.install_calls, 1)
        self.assertEqual(self.ops.start_calls, 1)

        self.assertTrue(self.current.exists())


if __name__ == "__main__":

    names = (
        "test_reboot_after_mount_health",
        "test_activity_blocks_post_start_restart",
        "test_reboot_before_archive",
        "test_unknown_configuration_after_reboot",
    )

    suite = unittest.TestSuite(
        PostStartTests(name)
        for name in names
    )

    result = unittest.TextTestRunner(
        verbosity=2
    ).run(suite)

    raise SystemExit(
        0 if result.wasSuccessful() else 1
    )
