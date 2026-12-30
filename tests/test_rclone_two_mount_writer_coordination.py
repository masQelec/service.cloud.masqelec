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

        def named_call(node, name):
            return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == name

        workers = {
            node.args[0].value: node.args[1]
            for node in ast.walk(tree)
            if named_call(node, "StoppableWorker") and len(node.args) >= 2
            and isinstance(node.args[0], ast.Constant)
        }
        self.assertNotIn("periodic_rclone_v2_cutover", workers)
        self.assertEqual(workers["periodic_rclone_runtime"].id, "storage_maintenance_tick")
        maintenance, = [node for node in ast.walk(tree)
                        if isinstance(node, ast.FunctionDef) and node.name == "storage_maintenance_tick"]

        # The merged worker retains the recovery fence for cutover and
        # invokes the runtime worker only after that serialized operation.
        cutover, = [node for node in ast.walk(maintenance)
                    if named_call(node, "_serialized_storage_worker")
                    and node.args and isinstance(node.args[0], ast.Name)
                    and node.args[0].id == "_rclone_v2_autostart_worker"]
        self.assertTrue(any(kw.arg == "recovery" and isinstance(kw.value, ast.Constant)
                            and kw.value.value is True for kw in cutover.keywords))
        runtime, = [node for node in ast.walk(maintenance) if named_call(node, "_rclone_runtime_worker")]
        self.assertLess(cutover.lineno, runtime.lineno)

        oauth = workers["periodic_rclone_v2_oauth"]
        self.assertIsInstance(oauth, ast.Lambda)
        self.assertTrue(named_call(oauth.body, "_serialized_storage_worker"))
        self.assertEqual(oauth.body.args[0].id, "_rclone_v2_oauth_worker")

        optional, = [node.value for node in ast.walk(tree) if isinstance(node, ast.Assign)
                     and any(isinstance(target, ast.Name) and target.id == "optional" for target in node.targets)]
        tokens, = [value for key, value in zip(optional.keys, optional.values)
                   if isinstance(key, ast.Constant) and key.value == "token_sync"]
        self.assertEqual(tokens.elts[0].value, "periodic_rclone_token_tick")
        self.assertIsInstance(tokens.elts[1], ast.Lambda)
        self.assertTrue(named_call(tokens.elts[1].body, "_serialized_storage_worker"))
        self.assertEqual(ast.unparse(tokens.elts[1].body.args[0]), "rclone_token_sync.tick")


if __name__ == "__main__":
    unittest.main()
