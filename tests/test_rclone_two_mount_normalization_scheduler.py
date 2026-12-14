import ast
import unittest

from pathlib import Path
from unittest.mock import Mock, patch

from lib import constants
from lib import rclone_two_mount_normalization_guards as guards
from lib import rclone_two_mount_writer_fence as fence

import test_rclone_two_mount_early_boot_run as boot_tests

FLAG = "RCLONE_TWO_MOUNT_NORMALIZATION_AUTO_ENABLED"

runner = boot_tests.runner


class SchedulerTests(unittest.TestCase):

    def test_release_default_disabled(self):
        self.assertIs(getattr(constants, FLAG), False)

    def test_disabled_entry_has_no_io(self):

        with patch.object(constants, FLAG, False), \
             patch.object(guards, "run_live") as live:

            self.assertEqual(
                guards.run_scheduled(headless=True),
                "DISABLED"
            )

        live.assert_not_called()

    def test_enabled_entry_routes_to_runtime(self):

        rpc = Mock()
        condition = Mock()

        with patch.object(constants, FLAG, True), \
             patch.object(
                 guards, "run_live",
                 return_value="NORMALIZATION_ARCHIVED"
             ) as live:

            self.assertEqual(
                guards.run_scheduled(
                    rpc_call=rpc,
                    condition=condition
                ),
                "NORMALIZATION_ARCHIVED"
            )

        live.assert_called_once_with(
            authorized=True,
            headless=False,
            rpc_call=rpc,
            condition=condition
        )

    def test_scheduler_exception_sanitized(self):

        with patch.object(constants, FLAG, True), \
             patch.object(
                 guards, "run_live",
                 side_effect=RuntimeError("synthetic-secret")
             ):

            self.assertEqual(
                guards.run_scheduled(),
                "NORMALIZATION_RECOVERY_REQUIRED"
            )

    def test_boot_normalization_has_priority(self):

        with patch.object(
            guards, "run_scheduled",
            return_value="NORMALIZATION_ARCHIVED"
        ) as normalize, patch.object(
            fence, "hold"
        ) as hold:

            self.assertEqual(
                runner.dispatch_recovery(),
                "NORMALIZATION_ARCHIVED"
            )

        normalize.assert_called_once_with(headless=True)
        hold.assert_not_called()

    def test_boot_deferred_normalization_no_migration(self):

        with patch.object(
            guards, "run_scheduled",
            return_value="DEFERRED_ACTIVITY"
        ), patch.object(
            runner, "_dispatch_recovery_locked"
        ) as migrate:

            self.assertEqual(
                runner.dispatch_recovery(),
                "BLOCKED_NORMALIZATION_DEFERRED"
            )

        migrate.assert_not_called()

    def test_boot_failed_normalization_no_migration(self):

        with patch.object(
            guards, "run_scheduled",
            return_value="NORMALIZATION_RECOVERY_REQUIRED"
        ), patch.object(
            runner, "_dispatch_recovery_locked"
        ) as migrate:

            self.assertEqual(
                runner.dispatch_recovery(),
                "BLOCKED_NORMALIZATION_PENDING"
            )

        migrate.assert_not_called()

    def test_boot_no_pending_preserves_migration(self):

        lease = Mock()
        lease.owned.return_value = True

        context = Mock()
        context.__enter__ = Mock(return_value=lease)
        context.__exit__ = Mock(return_value=False)

        for result in ("NO_PENDING", "DISABLED"):

            with patch.object(
                guards, "run_scheduled",
                return_value=result
            ), patch.object(
                fence, "hold",
                return_value=context
            ), patch.object(
                fence, "normalization_pending",
                return_value=False
            ), patch.object(
                runner, "_dispatch_recovery_locked",
                return_value="ROLLED_BACK"
            ) as migrate:

                self.assertEqual(
                    runner.dispatch_recovery(),
                    "ROLLED_BACK"
                )

            migrate.assert_called_once()

    def test_periodic_worker_registered(self):

        path = (
            Path(__file__).resolve().parents[1]
            / "service.cloud.masqelec/service.py"
        )

        tree = ast.parse(path.read_text())

        matches = [
            node for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "StoppableWorker"
            and len(node.args) >= 2
            and isinstance(node.args[0], ast.Constant)
            and node.args[0].value
                == "periodic_rclone_normalization"
        ]

        self.assertEqual(len(matches), 1)

        self.assertEqual(
            matches[0].args[1].id,
            "_rclone_normalization_worker"
        )

    def test_startup_normalization_precedes_storage(self):

        path = (
            Path(__file__).resolve().parents[1]
            / "service.cloud.masqelec/service.py"
        )

        source = path.read_text()

        self.assertLess(
            source.index(
                "quiesce.run(_rclone_normalization_worker, monitor.abortRequested)"
            ),
            source.index(
                "        storage_worker = StoppableWorker("
            )
        )


if __name__ == "__main__":
    unittest.main()
