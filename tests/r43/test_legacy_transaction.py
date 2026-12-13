import os
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from lib import rclone_legacy_recovery_transaction as tx
from lib import rclone_two_mount_boot_guard as guard
from lib import rclone_two_mount_writer_fence as fence


PLAN = "a" * 64


class SimulatedPowerLoss(BaseException):
    pass


class Backend:

    def __init__(self):

        self.configuration = "BEFORE"
        self.running = True

        self.allowed = True
        self.idle_allowed = True
        self.freeze_allowed = True
        self.media_available = True

        self.stop_calls = 0
        self.install_calls = 0
        self.start_calls = 0

        self.interrupt = None

    def eligible(self):
        return self.allowed

    def idle(self):
        return self.idle_allowed

    def prepare(self, folder, plan):

        assert plan == PLAN

        path = folder / "synthetic-plan"

        path.write_text(plan)
        path.chmod(0o600)

        return True

    def validate(self, folder, plan):

        return (
            (folder / "synthetic-plan").read_text()
            == plan
        )

    def observe(self, folder, plan):
        return self.configuration

    def frozen(self):
        return not self.running

    def stop_safe(self):
        return self.freeze_allowed

    def stop(self):

        self.stop_calls += 1
        self.running = False

        if self.interrupt == "stop":
            raise SimulatedPowerLoss()

        return True

    def install(self, folder, plan):

        assert not self.running

        assert tx.read_state(folder)["phase"] == "COMMITTING"

        self.install_calls += 1

        self.configuration = "CANDIDATE"

        if self.interrupt == "install":
            raise SimulatedPowerLoss()

        return True

    def start_safe(self):
        return self.configuration in (
            "CANDIDATE", "REFRESHED"
        )

    def start_missing(self):

        assert not self.running

        self.start_calls += 1

        self.running = True

        if self.interrupt == "start":

            self.configuration = "REFRESHED"

            raise SimulatedPowerLoss()

        return True

    def healthy(self):

        return self.running and self.configuration in (
            "CANDIDATE", "REFRESHED"
        )

    def media_verified(self):
        return self.media_available


class RecoveryTests(unittest.TestCase):

    def setUp(self):

        temp = tempfile.TemporaryDirectory()

        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name)

        self.parent = self.root / "legacy"
        self.writer = self.root / "writer"

        self.current = self.parent / "current"

        self.ops = Backend()

        self.enterContext(
            patch.object(
                guard,
                "LEGACY_TXN_PARENT",
                str(self.parent)
            )
        )

    def run_recovery(self, plan=None, authorized=True):

        return tx.execute(
            self.parent,
            self.ops,
            plan=plan,
            authorized=authorized,
            fence_parent=str(self.writer)
        )

    def phase(self):

        return tx.read_state(
            self.current
        )["phase"]

    def interrupted(self, step):

        self.ops.interrupt = step

        with self.assertRaises(
            SimulatedPowerLoss
        ):

            self.run_recovery(PLAN)

        self.ops.interrupt = None

        self.assertTrue(
            guard.legacy_recovery_pending()
        )

    def assert_completed(self):

        self.assertFalse(self.current.exists())

        self.assertFalse(
            guard.legacy_recovery_pending()
        )

        archives = list(
            self.parent.glob("verified-*")
        )

        self.assertEqual(len(archives), 1)

        self.assertEqual(
            tx.read_state(archives[0])["phase"],
            "MEDIA_VERIFIED"
        )

    def test_normal_recovery(self):

        self.assertEqual(
            self.run_recovery(PLAN),
            "RECOVERY_COMPLETED"
        )

        self.assert_completed()

        self.assertEqual(
            self.ops.install_calls, 1
        )

    def test_unauthorized(self):

        self.assertEqual(
            self.run_recovery(
                PLAN, authorized=False
            ),
            "BLOCKED_NOT_AUTHORIZED"
        )

        self.assertEqual(self.ops.stop_calls, 0)
        self.assertEqual(self.ops.install_calls, 0)

    def test_activity_before_preparation(self):

        self.ops.idle_allowed = False

        self.assertEqual(
            self.run_recovery(PLAN),
            "DEFERRED_ACTIVITY"
        )

        self.assertFalse(self.current.exists())

    def test_power_loss_after_stop(self):

        self.interrupted("stop")

        self.assertEqual(self.phase(), "STOPPING")

        self.assertEqual(
            self.run_recovery(),
            "RECOVERY_COMPLETED"
        )

        self.assertEqual(self.ops.stop_calls, 1)
        self.assertEqual(self.ops.install_calls, 1)

        self.assert_completed()

    def test_power_loss_after_install(self):

        self.interrupted("install")

        self.assertEqual(self.phase(), "COMMITTING")

        self.assertEqual(
            self.run_recovery(),
            "RECOVERY_COMPLETED"
        )

        self.assertEqual(self.ops.install_calls, 1)

        self.assert_completed()

    def test_power_loss_after_start_and_refresh(self):

        self.interrupted("start")

        self.assertEqual(
            self.phase(), "START_REQUESTED"
        )

        self.assertEqual(
            self.ops.configuration, "REFRESHED"
        )

        self.assertEqual(
            self.run_recovery(),
            "RECOVERY_COMPLETED"
        )

        self.assertEqual(self.ops.install_calls, 1)
        self.assertEqual(self.ops.start_calls, 1)

        self.assertEqual(
            self.ops.configuration, "REFRESHED"
        )

        self.assert_completed()

    def test_changed_configuration_blocks(self):

        self.interrupted("stop")

        self.ops.configuration = "UNKNOWN"

        self.assertEqual(
            self.run_recovery(),
            "BLOCKED_CONFIGURATION_CHANGED"
        )

        self.assertEqual(self.ops.install_calls, 0)

        self.assertTrue(self.current.exists())

    def test_refresh_before_start_authorized_blocks(self):

        self.interrupted("install")

        self.ops.configuration = "REFRESHED"

        self.assertEqual(
            self.run_recovery(),
            "BLOCKED_CONFIGURATION_CHANGED"
        )

        self.assertEqual(self.ops.install_calls, 1)

        self.assertTrue(self.current.exists())

    def test_native_autostart_after_install_blocks(self):

        self.interrupted("install")

        self.ops.running = True

        self.assertEqual(
            self.run_recovery(),
            "BLOCKED_NATIVE_WRITERS"
        )

        self.assertEqual(self.ops.install_calls, 1)

        self.assertTrue(self.current.exists())

    def test_native_autostart_before_install(self):

        self.interrupted("stop")

        # Model systemd restarting the original services.
        self.ops.running = True

        self.assertEqual(
            self.run_recovery(),
            "RECOVERY_COMPLETED"
        )

        self.assertEqual(self.ops.stop_calls, 2)
        self.assertEqual(self.ops.install_calls, 1)

        self.assert_completed()

    def test_unknown_writer_blocks_stop(self):

        self.ops.freeze_allowed = False

        self.assertEqual(
            self.run_recovery(PLAN),
            "BLOCKED_NATIVE_WRITERS"
        )

        self.assertEqual(self.ops.stop_calls, 0)
        self.assertEqual(self.ops.install_calls, 0)

    def test_media_verification_pending(self):

        self.ops.media_available = False

        self.assertEqual(
            self.run_recovery(PLAN),
            "DEFERRED_MEDIA_VERIFICATION"
        )

        self.assertEqual(
            self.phase(), "MOUNTS_HEALTHY"
        )

        self.ops.media_available = True

        self.assertEqual(
            self.run_recovery(),
            "RECOVERY_COMPLETED"
        )

        self.assertEqual(self.ops.install_calls, 1)
        self.assertEqual(self.ops.start_calls, 1)

        self.assert_completed()

    def test_changed_plan_rejected(self):

        self.interrupted("stop")

        self.assertEqual(
            self.run_recovery("b" * 64),
            "BLOCKED_PLAN_CHANGED"
        )

        self.assertEqual(self.ops.install_calls, 0)

    def test_corrupted_journal_blocks(self):

        self.interrupted("stop")

        path = self.current / tx.STATE_FILE

        path.write_text("invalid")

        self.assertEqual(
            self.run_recovery(),
            "RECOVERY_REVIEW_REQUIRED"
        )

        self.assertEqual(self.ops.install_calls, 0)

    def test_concurrent_writer_blocks(self):

        with fence.hold(str(self.writer)):

            self.assertEqual(
                self.run_recovery(PLAN),
                "DEFERRED_WRITER_BUSY"
            )

        self.assertEqual(self.ops.stop_calls, 0)

    def test_other_storage_transaction_blocks(self):

        self.interrupted("stop")

        self.ops.allowed = False

        self.assertEqual(
            self.run_recovery(),
            "BLOCKED_RECOVERY_CONFLICT"
        )

        self.assertEqual(self.ops.install_calls, 0)

    def test_completed_transaction_not_repeated(self):

        self.assertEqual(
            self.run_recovery(PLAN),
            "RECOVERY_COMPLETED"
        )

        self.assertEqual(
            self.run_recovery(),
            "NO_PENDING"
        )

        self.assertEqual(self.ops.install_calls, 1)
        self.assertEqual(self.ops.start_calls, 1)

    def test_ordinary_writer_blocked_after_interruption(self):

        self.interrupted("install")

        operations = []

        result = fence.run_serialized(
            lambda: operations.append(True),
            parent=str(self.writer)
        )

        self.assertEqual(
            result,
            "BLOCKED_LEGACY_RECOVERY"
        )

        self.assertEqual(operations, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
