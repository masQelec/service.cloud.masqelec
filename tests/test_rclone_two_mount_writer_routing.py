import ast
import tempfile
import unittest

from pathlib import Path
from unittest.mock import Mock, patch

from lib import rclone_two_mount_writer_fence as fence
from lib import rclone_two_mount_boot_guard as guard
from lib import rclone_two_mount_journal as journal
from lib import rclone_two_mount_rollout as rollout


class RoutingTests(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name)
        self.parent = self.root / "transactions"

        self.parent.mkdir(mode=0o700)

        self.tx = self.parent / rollout.CANDIDATE_ID

        self.tx.mkdir(mode=0o700)

        self.operation = Mock()

        self.fence_parent = str(
            self.root / "writer-fence"
        )

        journal._write_new(
            str(self.tx / "phase.json"),
            journal._state_bytes("rollback_required")
        )

        journal._write_new(
            str(
                self.tx /
                "canonical-recovery-candidate.conf"
            ),
            b"synthetic"
        )

    def pending(self, **options):
        return fence.normalization_pending(
            str(self.parent),
            **options
        )

    def test_rollback_candidate_allows_recovery_only(self):
        self.assertTrue(self.pending())

        self.assertFalse(
            self.pending(allow_rollback=True)
        )

        with patch.object(
            guard,
            "client_recovery_pending",
            return_value=False
        ):
            self.assertEqual(
                fence.run_serialized(
                    self.operation,
                    recovery=True,
                    parent=self.fence_parent,
                    txn_parent=str(self.parent)
                ),
                "EXECUTED"
            )

        self.operation.assert_called_once()

    def test_restored_candidate_blocks_ordinary_recovery(self):
        journal._replace_private(
            str(self.tx / "phase.json"),
            journal._state_bytes("legacy_restored")
        )

        self.assertTrue(
            self.pending(allow_rollback=True)
        )

    def test_normalization_marker_has_priority(self):
        (self.tx / "normalization.json").touch()

        self.assertTrue(
            self.pending(allow_rollback=True)
        )

    def test_archive_marker_has_priority(self):
        (self.parent / guard.ARCHIVE_PENDING).touch()

        self.assertTrue(
            self.pending(allow_rollback=True)
        )

    def test_corrupt_phase_fails_closed(self):
        journal._replace_private(
            str(self.tx / "phase.json"),
            b"invalid"
        )

        self.assertTrue(
            self.pending(allow_rollback=True)
        )

    def test_ordinary_worker_cannot_use_rollback_config(self):
        self.assertEqual(
            fence.run_serialized(
                self.operation,
                parent=self.fence_parent,
                txn_parent=str(self.parent)
            ),
            "BLOCKED_NORMALIZATION_PENDING"
        )

        self.operation.assert_not_called()


class StartupRetryTests(unittest.TestCase):

    def setUp(self):
        path = (
            Path(__file__).resolve().parents[1]
            / "service.cloud.masqelec/service.py"
        )

        tree = ast.parse(path.read_text())

        node = next(
            n for n in tree.body
            if isinstance(n, ast.FunctionDef)
            and n.name == "_retry_storage_startup"
        )

        self.monitor = Mock()
        self.monitor.abortRequested.return_value = False

        from lib import storage_retry
        self.storage_retry = storage_retry
        self.now = 0
        self.scheduler = storage_retry.Retry(clock=lambda: self.now, jitter=lambda *args: 1)
        self.phase = Mock(return_value=storage_retry.Result("COMPLETE"))
        self.staged = {"fixture": b"data"}
        self.prepare = Mock(return_value=(storage_retry.Result("FETCHED"), self.staged))
        self.serializer = Mock(side_effect=self.execute_operation)
        self.ns = {
            "_storage_startup": self.scheduler,
            "_phase1_cloud_storage_blocking": self.phase,
            "_serialized_storage_worker": self.serializer,
            "prepare_cloud_storage": self.prepare,
            "storage_retry": storage_retry,
            "quiesce": Mock(),
            "storage_observation": Mock(),
        }

        isolated = ast.Module(
            body=[node],
            type_ignores=[]
        )

        exec(
            compile(
                isolated,
                "startup-retry-test",
                "exec"
            ),
            self.ns
        )

    @staticmethod
    def execute_operation(operation):
        operation()
        return "EXECUTED"

    def retry(self):
        with patch.object(self.storage_retry, "link_available", return_value=True):
            return self.ns["_retry_storage_startup"](self.monitor)

    def test_busy_then_success(self):
        self.serializer.side_effect = (
            lambda operation: "DEFERRED_WRITER_BUSY"
        )

        self.assertEqual(
            self.retry(),
            "DEFERRED_WRITER_BUSY"
        )

        self.assertTrue(
            self.scheduler.pending
        )

        self.phase.assert_not_called()

        self.serializer.side_effect = (
            self.execute_operation
        )

        self.assertEqual(self.retry(), "WAIT_RETRY")
        self.now += 10
        self.assertEqual(self.retry(), "COMPLETE")
        self.phase.assert_called_once_with(self.monitor, self.staged)

        self.assertFalse(
            self.scheduler.pending
        )

        self.assertEqual(
            self.retry(), "ALREADY_EXECUTED"
        )

        self.phase.assert_called_once()

    def test_pending_recovery_is_retried(self):
        self.serializer.side_effect = (
            lambda operation: "BLOCKED_STORAGE_RECOVERY"
        )

        self.assertEqual(
            self.retry(),
            "BLOCKED_STORAGE_RECOVERY"
        )

        self.assertTrue(
            self.scheduler.pending
        )

        self.phase.assert_not_called()

    def test_abort_does_not_enter_fence(self):
        self.monitor.abortRequested.return_value = True

        self.assertEqual(
            self.retry(), "ABORTED"
        )

        self.serializer.assert_not_called()
        self.phase.assert_not_called()

    def test_failure_retains_pending_flag(self):
        self.phase.return_value = self.storage_retry.Result("STORAGE_APPLY_FAILED")
        self.assertEqual(self.retry(), "STORAGE_APPLY_FAILED")

        self.assertTrue(
            self.scheduler.pending
        )


if __name__ == "__main__":
    unittest.main()
