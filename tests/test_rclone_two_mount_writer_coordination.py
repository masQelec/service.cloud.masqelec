import ast
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from lib import rclone_two_mount_writer_fence as fence
from lib import rclone_two_mount_boot_guard as guard
from lib import rclone_two_mount_rollout as rollout
from lib import rclone_two_mount_normalization_runtime as runtime


class CoordinationTests(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.root = Path(temporary.name)

        self.parent = str(
            self.root / "writer-fence"
        )

        self.transactions = self.root / "transactions"
        self.transactions.mkdir(mode=0o700)

        self.tx = (
            self.transactions / rollout.CANDIDATE_ID
        )

        self.operation = Mock()

        first = patch.object(
            guard,
            "client_recovery_pending",
            return_value=False
        )

        second = patch.object(
            guard,
            "recovery_required",
            return_value=False
        )

        self.client_pending = first.start()
        self.recovery_required = second.start()

        self.addCleanup(first.stop)
        self.addCleanup(second.stop)

    def run_worker(self, **options):
        return fence.run_serialized(
            self.operation,
            parent=self.parent,
            txn_parent=str(self.transactions),
            feature_allowed=True,
            **options
        )

    def test_worker_holds_fence_during_operation(self):

        def operation():
            with self.assertRaises(BlockingIOError):
                with fence.hold(self.parent):
                    self.fail("Fence not held")

        self.operation.side_effect = operation

        self.assertEqual(
            self.run_worker(), "EXECUTED"
        )

        self.operation.assert_called_once()

    def test_busy_worker_does_not_execute(self):
        with fence.hold(self.parent):

            self.assertEqual(
                self.run_worker(),
                "DEFERRED_WRITER_BUSY"
            )

        self.operation.assert_not_called()

    def test_worker_releases_fence(self):
        self.assertEqual(
            self.run_worker(), "EXECUTED"
        )

        with fence.hold(self.parent) as lease:
            self.assertTrue(lease.owned())

    def test_worker_exception_propagates_and_releases(self):
        self.operation.side_effect = RuntimeError(
            "synthetic"
        )

        with self.assertRaises(RuntimeError):
            self.run_worker()

        with fence.hold(self.parent) as lease:
            self.assertTrue(lease.owned())

    def test_guard_runs_under_fence(self):

        def check(**options):
            with self.assertRaises(BlockingIOError):
                with fence.hold(self.parent):
                    self.fail("Guard outside fence")

            return False

        self.recovery_required.side_effect = check

        self.assertEqual(
            self.run_worker(), "EXECUTED"
        )

    def test_ordinary_worker_blocks_pending_recovery(self):
        self.recovery_required.return_value = True

        self.assertEqual(
            self.run_worker(),
            "BLOCKED_STORAGE_RECOVERY"
        )

        self.operation.assert_not_called()

    def test_migration_worker_can_enter_recovery(self):
        self.recovery_required.return_value = True

        self.assertEqual(
            self.run_worker(recovery=True),
            "EXECUTED"
        )

        self.operation.assert_called_once()

    def test_migration_blocks_client_recovery(self):
        self.client_pending.return_value = True

        self.assertEqual(
            self.run_worker(recovery=True),
            "BLOCKED_CLIENT_RECOVERY"
        )

        self.operation.assert_not_called()

    def test_normalization_marker_blocks_all_workers(self):
        self.tx.mkdir(mode=0o700)

        (self.tx / "normalization.json").touch()

        for recovery in (False, True):
            with self.subTest(recovery=recovery):

                self.assertEqual(
                    self.run_worker(recovery=recovery),
                    "BLOCKED_NORMALIZATION_PENDING"
                )

        self.operation.assert_not_called()

    def test_archive_receipt_blocks_all_workers(self):
        (
            self.transactions / guard.ARCHIVE_PENDING
        ).touch()

        for recovery in (False, True):

            self.assertEqual(
                self.run_worker(recovery=recovery),
                "BLOCKED_NORMALIZATION_PENDING"
            )

        self.operation.assert_not_called()

    def test_private_recovery_config_blocks_worker(self):
        self.tx.mkdir(mode=0o700)

        (
            self.tx /
            "canonical-recovery-candidate.conf"
        ).touch()

        self.assertEqual(
            self.run_worker(),
            "BLOCKED_NORMALIZATION_PENDING"
        )

        self.operation.assert_not_called()

    def test_normalization_uses_actual_lease(self):

        def verify(*args, **options):
            self.assertTrue(
                options["fence_owned"]()
            )

            with self.assertRaises(BlockingIOError):
                with fence.hold(self.parent):
                    self.fail("Missing real lease")

            return "READY_TO_ARCHIVE"

        with patch.object(
            runtime, "execute",
            side_effect=verify
        ) as execute:

            self.assertEqual(
                runtime.execute_fenced(
                    "synthetic-parent",
                    "synthetic-config",
                    "synthetic-units",
                    "synthetic-state",
                    authorized=True,
                    fence_parent=self.parent
                ),
                "READY_TO_ARCHIVE"
            )

        lease_callback = (
            execute.call_args.kwargs["fence_owned"]
        )

        self.assertFalse(lease_callback())

    def test_normalization_denies_external_lease_override(self):
        with patch.object(runtime, "execute") as execute:

            self.assertEqual(
                runtime.execute_fenced(
                    "synthetic-parent",
                    "synthetic-config",
                    "synthetic-units",
                    "synthetic-state",
                    authorized=True,
                    fence_parent=self.parent,
                    fence_owned=lambda: True
                ),
                "BLOCKED_EXTERNAL_FENCE_OVERRIDE"
            )

        execute.assert_not_called()

    def test_normalization_busy_never_calls_runtime(self):
        with fence.hold(self.parent):

            with patch.object(
                runtime, "execute"
            ) as execute:

                self.assertEqual(
                    runtime.execute_fenced(
                        "synthetic-parent",
                        "synthetic-config",
                        "synthetic-units",
                        "synthetic-state",
                        authorized=True,
                        fence_parent=self.parent
                    ),
                    "DEFERRED_WRITER_BUSY"
                )

            execute.assert_not_called()

    def test_periodic_workers_use_serialized_entry(self):
        path = (
            Path(__file__).resolve().parents[1]
            / "service.cloud.masqelec/service.py"
        )

        tree = ast.parse(path.read_text())

        names = {
            "periodic_rclone_v2_cutover",
            "periodic_rclone_v2_oauth",
            "periodic_rclone_token_tick",
        }

        seen = set()

        for node in ast.walk(tree):

            if not isinstance(node, ast.Call):
                continue

            if (
                not isinstance(node.func, ast.Name)
                or node.func.id != "StoppableWorker"
                or len(node.args) < 2
                or not isinstance(
                    node.args[0], ast.Constant
                )
                or node.args[0].value not in names
            ):
                continue

            seen.add(node.args[0].value)

            callback = node.args[1]

            self.assertIsInstance(
                callback, ast.Lambda
            )

            self.assertIsInstance(
                callback.body, ast.Call
            )

            self.assertEqual(
                callback.body.func.id,
                "_serialized_storage_worker"
            )

        self.assertEqual(seen, names)


if __name__ == "__main__":
    unittest.main()
