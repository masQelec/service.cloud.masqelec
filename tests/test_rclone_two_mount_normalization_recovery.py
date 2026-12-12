import os
import tempfile
import unittest

from pathlib import Path
from unittest.mock import Mock, patch

from lib import rclone_two_mount_rollout as rollout
from lib import rclone_two_mount_journal as journal
from lib import rclone_two_mount_normalization as norm
from lib import rclone_two_mount_writer_fence as fence
from lib import rclone_two_mount_normalization_runtime as rt
from lib import rclone_two_mount_normalization_recovery as recovery


class RecoveryTests(unittest.TestCase):

    def setUp(self):

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name)
        self.parent = self.root / "transactions"
        self.parent.mkdir(mode=0o700)

        self.tx = self.parent / rollout.CANDIDATE_ID
        self.state = self.root / "mode.json"

        self.fence_parent = str(
            self.root / "writer-fence"
        )

        self.pending = Mock(return_value=False)
        self.idle = Mock(return_value=True)

    def prepare(self, phase="legacy_restored"):

        self.tx.mkdir(mode=0o700)

        journal._write_new(
            str(self.tx / "phase.json"),
            journal._state_bytes(phase)
        )

        journal._write_new(
            str(
                self.tx /
                "canonical-recovery-candidate.conf"
            ),
            b"synthetic"
        )

    def advance(self, target):

        previous = None

        for phase in norm.PHASES:

            norm._store(
                str(self.tx),
                previous,
                phase
            )

            previous = phase

            if phase == target:
                return

        self.fail("Unknown phase")

    def classify(self):

        return recovery.classify(
            str(self.parent),
            str(self.state),
            client_pending=self.pending
        )

    def tick(self, **overrides):

        options = {
            "authorized": True,
            "fence_parent": self.fence_parent,
            "idle": self.idle,
            "mounts_clear": lambda: True,
            "layout_verified": lambda: True,
            "live_health": lambda: True,
            "client_pending": self.pending,
            "invoke": Mock(),
        }

        options.update(overrides)

        return recovery.tick(
            str(self.parent),
            "synthetic-config",
            "synthetic-units",
            str(self.state),
            **options
        )

    def test_empty_device(self):
        self.assertEqual(self.classify(), "NO_PENDING")

    def test_new_normalization(self):
        self.prepare()
        self.assertEqual(self.classify(), "NORMALIZE")

    def test_migration_owns_unfinished_rollback(self):
        self.prepare("rollback_required")
        self.assertEqual(self.classify(), "NO_PENDING")

    def test_resume_every_normalization_phase(self):

        self.prepare()
        previous = None

        for phase in norm.PHASES:

            norm._store(
                str(self.tx),
                previous,
                phase
            )

            self.assertEqual(
                self.classify(),
                "RESUME_NORMALIZATION"
            )

            previous = phase

    def test_archive_before_rename(self):

        self.prepare()
        self.advance("verified")

        rt._prepare_archive(str(self.parent))

        self.assertEqual(
            self.classify(),
            "RESUME_ARCHIVE"
        )

    def test_archive_after_rename(self):

        self.prepare()
        self.advance("verified")

        destination = rt._prepare_archive(
            str(self.parent)
        )

        os.rename(self.tx, destination)

        self.assertEqual(
            self.classify(),
            "RESUME_ARCHIVE"
        )

    def test_overlapping_archive_blocks(self):

        self.prepare()
        self.advance("verified")

        destination = rt._prepare_archive(
            str(self.parent)
        )

        os.mkdir(destination, 0o700)

        self.assertEqual(
            self.classify(),
            "BLOCKED_ARCHIVE_STATE"
        )

    def test_mode_conflict_blocks(self):

        self.prepare()
        self.state.touch()

        self.assertEqual(
            self.classify(),
            "BLOCKED_MODE_CONFLICT"
        )

    def test_client_recovery_conflict(self):

        self.prepare()
        self.pending.return_value = True

        self.assertEqual(
            self.classify(),
            "BLOCKED_CLIENT_RECOVERY"
        )

    def test_conflicting_phases(self):

        self.prepare("rollback_required")
        self.advance("claimed")

        self.assertEqual(
            self.classify(),
            "BLOCKED_CONFLICTING_PHASES"
        )

    def test_invalid_receipt_blocks(self):

        self.prepare()

        journal._write_new(
            str(self.parent / rt.guard.ARCHIVE_PENDING),
            b"invalid"
        )

        self.assertEqual(
            self.classify(),
            "BLOCKED_RECOVERY_STATE"
        )

    def test_unauthorized_no_io(self):

        with patch.object(fence, "hold") as hold:

            self.assertEqual(
                self.tick(authorized=False),
                "BLOCKED_NOT_AUTHORIZED"
            )

        hold.assert_not_called()

    def test_busy_no_runtime(self):

        with fence.hold(self.fence_parent):

            with patch.object(rt, "execute") as execute:

                self.assertEqual(
                    self.tick(),
                    "DEFERRED_WRITER_BUSY"
                )

            execute.assert_not_called()

    def test_activity_no_runtime(self):

        self.prepare()
        self.idle.return_value = False

        with patch.object(rt, "execute") as execute:

            self.assertEqual(
                self.tick(),
                "DEFERRED_ACTIVITY"
            )

        execute.assert_not_called()

    def test_missing_guard_no_runtime(self):

        self.prepare()

        with patch.object(rt, "execute") as execute:

            self.assertEqual(
                self.tick(live_health=None),
                "BLOCKED_MISSING_RUNTIME_GUARDS"
            )

        execute.assert_not_called()

    def test_runtime_uses_existing_lease(self):

        self.prepare()

        def run(*args, **options):

            self.assertTrue(
                options["fence_owned"]()
            )

            self.assertTrue(
                options["archive_verified"]
            )

            with self.assertRaises(BlockingIOError):

                with fence.hold(self.fence_parent):

                    self.fail("Recovery fence not held")

            return "NORMALIZATION_ARCHIVED"

        with patch.object(
            rt, "execute", side_effect=run
        ) as execute:

            self.assertEqual(
                self.tick(),
                "NORMALIZATION_ARCHIVED"
            )

        execute.assert_called_once()

        self.assertFalse(
            execute.call_args.kwargs["fence_owned"]()
        )


if __name__ == "__main__":
    unittest.main()
