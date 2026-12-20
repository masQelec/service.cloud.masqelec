"""A media recovery fault must not cause Kodi boot dependency failure."""
import contextlib
import importlib.util
import io
import tempfile
from pathlib import Path
import unittest
from unittest import mock
script = Path(__file__).resolve().parents[1] / 'service.cloud.masqelec/tools/rclone_two_mount_early_boot_run.py'
spec = importlib.util.spec_from_file_location('early_boot_run', script)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)

class RunnerTests(unittest.TestCase):

    def setUp(self):
        from lib import rclone_two_mount_rollout as rollout
        from lib import rclone_two_mount_boot_guard as guard

        # Existing recovery tests must represent an actual
        # interrupted migration, not an empty device.
        patches = (
            (
                "migration_state",
                mock.patch.object(
                    runner.early, "interrupted_state",
                    return_value="INTERRUPTED"
                )
            ),
            (
                "layout",
                mock.patch.object(
                    rollout, "mode",
                    return_value="unsafe"
                )
            ),
            (
                "client_pending",
                mock.patch.object(
                    guard, "client_recovery_pending",
                    return_value=False
                )
            )
        )

        for name, patcher in patches:
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)

        from lib import rclone_two_mount_writer_fence as fence

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        self.fence_parent = str(
            Path(temp.name) / "writer-fence"
        )

        from lib import quiesce
        from lib import rclone_two_mount_normalization_guards as normalizer

        # Exercise the real admission and writer locks, but never use
        # the host's /run or /storage state in this isolated test.
        operation = quiesce.operation
        admission_root = Path(temp.name) / "quiesce"

        for patcher in (
            mock.patch.object(
                quiesce, "operation",
                side_effect=lambda *args, **kwargs: operation(admission_root, **kwargs)
            ),
            mock.patch.object(guard, "legacy_recovery_pending", return_value=False),
            mock.patch.object(normalizer, "run_scheduled", return_value="NO_PENDING"),
            mock.patch.object(
                fence, "FENCE_PARENT",
                self.fence_parent
            ),
            mock.patch.object(
                fence, "normalization_pending",
                return_value=False
            ),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)


    def set_client_pending(self):
        self.migration_state.return_value = "ACTIVE_NO_RECOVERY"
        self.layout.return_value = "active"
        self.client_pending.return_value = True


    def _disable_real_flags(self):
        return [mock.patch.object(runner.constants, name, False) for name in ('RCLONE_TWO_MOUNT_FEATURE_ALLOWED', 'RCLONE_TWO_MOUNT_AUTO_RECOVERY_ENABLED', 'RCLONE_TWO_MOUNT_CLIENT_RECOVERY_ENABLED', 'RCLONE_TWO_MOUNT_FIRST_RUN_ENABLED')]

    def test_failure_does_not_fail_kodi_boot(self):
        with mock.patch.object(runner.early, 'execute', return_value='MANUAL_RECOVERY_REQUIRED'), mock.patch.object(runner.constants, 'RCLONE_TWO_MOUNT_CLIENT_RECOVERY_ENABLED', False):
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(runner.main(['--recover']), 0)
        self.assertIn('MANUAL_RECOVERY_REQUIRED', output.getvalue())

    def test_unexpected_failure_does_not_print_secret_or_stop_kodi(self):
        with mock.patch.object(runner.early, 'execute', side_effect=RuntimeError('secret-token')), mock.patch.object(runner.constants, 'RCLONE_TWO_MOUNT_CLIENT_RECOVERY_ENABLED', False):
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(runner.main(['--recover']), 0)
        self.assertIn('MANUAL_RECOVERY_REQUIRED', output.getvalue())
        self.assertNotIn('secret-token', output.getvalue())

    def test_success_does_not_fail_kodi_boot(self):
        with mock.patch.object(runner.early, 'execute', return_value='ROLLED_BACK'):
            self.assertEqual(runner.main(['--recover']), 0)

    def test_unknown_result_never_prints_untrusted_content(self):
        with mock.patch.object(runner.early, 'execute', return_value='refresh_token=SECRET'), mock.patch.object(runner.constants, 'RCLONE_TWO_MOUNT_CLIENT_RECOVERY_ENABLED', False):
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(runner.main(['--recover']), 0)
        self.assertNotIn('SECRET', output.getvalue())
        self.assertIn('MANUAL_RECOVERY_REQUIRED', output.getvalue())

    def test_invalid_mode_never_attempts_recovery(self):
        with mock.patch.object(runner.early, 'execute', side_effect=AssertionError('no call')):
            self.assertEqual(runner.main(['--apply']), 0)

    def test_enabled_client_recovery_uses_headless_role_and_client_path(self):
        self.set_client_pending()
        from lib import rclone_two_mount_client_early_boot as client
        with mock.patch.object(runner.constants, 'RCLONE_TWO_MOUNT_CLIENT_RECOVERY_ENABLED', True), mock.patch.object(client, '_get_role', return_value='CLIENT') as identity, mock.patch.object(client, 'execute', return_value='NO_PENDING') as recover, mock.patch.object(runner.early, 'execute', side_effect=AssertionError('Must not use MASTER cutover recovery')), contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(runner.main(['--recover']), 0)
        identity.assert_called()
        recover.assert_called_once_with(authorized=True)
        self.assertIn('MASQELEC_EARLY_BOOT=NO_PENDING', output.getvalue())

    def test_verified_client_rollback_is_reported_as_success(self):
        self.set_client_pending()
        from lib import rclone_two_mount_client_early_boot as client
        with mock.patch.object(runner.constants, 'RCLONE_TWO_MOUNT_CLIENT_RECOVERY_ENABLED', True), mock.patch.object(client, '_get_role', return_value='CLIENT'), mock.patch.object(client, 'execute', return_value='ROLLED_BACK_VERIFIED'), contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(runner.main(['--recover']), 0)
        self.assertIn('MASQELEC_EARLY_BOOT=ROLLED_BACK_VERIFIED', output.getvalue())

    def test_unknown_role_never_invokes_any_real_recovery(self):
        self.set_client_pending()
        from lib import rclone_two_mount_client_early_boot as client
        with mock.patch.object(runner.constants, 'RCLONE_TWO_MOUNT_CLIENT_RECOVERY_ENABLED', True), mock.patch.object(client, '_get_role', return_value='UNKNOWN'), mock.patch.object(client, 'execute', side_effect=AssertionError('No CLIENT recovery')) as recovery, mock.patch.object(runner.early, 'execute', side_effect=AssertionError('No MASTER recovery')) as legacy, contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(runner.main(['--recover']), 0)
        recovery.assert_not_called()
        legacy.assert_not_called()
        self.assertIn('MASQELEC_EARLY_BOOT=BLOCKED_ROLE_UNAVAILABLE', output.getvalue())

    def test_real_master_without_override_retains_master_rollback(self):
        from lib import rclone_two_mount_client_early_boot as client
        with mock.patch.object(runner.constants, 'RCLONE_TWO_MOUNT_CLIENT_RECOVERY_ENABLED', True), mock.patch.object(runner.constants, 'RCLONE_TWO_MOUNT_DEV_CLIENT_OAUTH_ON_MASTER', False), mock.patch.object(client, '_get_role', return_value='MASTER'), mock.patch.object(client, 'execute', side_effect=AssertionError('No CLIENT override')), mock.patch.object(runner.early, 'execute', return_value='NO_PENDING') as legacy:
            self.assertEqual(runner.main(['--recover']), 0)
        legacy.assert_called_once()

    def test_empty_legacy_boot_does_not_invoke_recovery(self):
        from lib import rclone_two_mount_client_early_boot as client

        self.migration_state.return_value = "NO_PENDING"
        self.layout.return_value = "legacy"

        with mock.patch.object(
            runner.constants,
            "RCLONE_TWO_MOUNT_CLIENT_RECOVERY_ENABLED",
            True
        ), mock.patch.object(
            runner.early, "execute"
        ) as legacy, mock.patch.object(
            client, "execute"
        ) as recovery, mock.patch.object(
            client, "_get_role"
        ) as identity, contextlib.redirect_stdout(
            io.StringIO()
        ) as output:

            self.assertEqual(runner.main(["--recover"]), 0)

        self.assertIn(
            "MASQELEC_EARLY_BOOT=NO_PENDING",
            output.getvalue()
        )
        legacy.assert_not_called()
        recovery.assert_not_called()
        identity.assert_not_called()

    def test_interrupted_migration_has_priority_for_client(self):
        from lib import rclone_two_mount_client_early_boot as client

        with mock.patch.object(
            runner.constants,
            "RCLONE_TWO_MOUNT_CLIENT_RECOVERY_ENABLED",
            True
        ), mock.patch.object(
            runner.early, "execute",
            return_value="ROLLED_BACK"
        ) as legacy, mock.patch.object(
            client, "execute"
        ) as recovery, contextlib.redirect_stdout(
            io.StringIO()
        ) as output:

            self.assertEqual(runner.main(["--recover"]), 0)

        self.assertIn(
            "MASQELEC_EARLY_BOOT=ROLLED_BACK",
            output.getvalue()
        )
        legacy.assert_called_once()
        recovery.assert_not_called()

    def test_overlapping_recovery_transactions_fail_closed(self):
        from lib import rclone_two_mount_client_early_boot as client

        self.client_pending.return_value = True

        with mock.patch.object(
            runner.early, "execute"
        ) as legacy, mock.patch.object(
            client, "execute"
        ) as recovery, contextlib.redirect_stdout(
            io.StringIO()
        ) as output:

            self.assertEqual(runner.main(["--recover"]), 0)

        self.assertIn(
            "MASQELEC_EARLY_BOOT=BLOCKED_INCONSISTENT_STATE",
            output.getvalue()
        )
        legacy.assert_not_called()
        recovery.assert_not_called()


    def test_early_boot_holds_common_fence(self):
        from lib import rclone_two_mount_writer_fence as fence

        def recover(**options):
            with self.assertRaises(BlockingIOError):
                with fence.hold(self.fence_parent):
                    self.fail("Early boot without common fence")

            return "ROLLED_BACK"

        with mock.patch.object(
            runner.early, "execute",
            side_effect=recover
        ):
            self.assertEqual(
                runner.dispatch_recovery(),
                "ROLLED_BACK"
            )

    def test_early_boot_busy_is_nonfatal(self):
        from lib import rclone_two_mount_writer_fence as fence

        with fence.hold(self.fence_parent):
            with mock.patch.object(
                runner.early, "execute"
            ) as recover, contextlib.redirect_stdout(
                io.StringIO()
            ) as output:

                self.assertEqual(
                    runner.main(["--recover"]), 0
                )

            recover.assert_not_called()

        self.assertIn(
            "MASQELEC_EARLY_BOOT=BLOCKED_WRITER_BUSY",
            output.getvalue()
        )

    def test_early_boot_blocks_normalization(self):
        from lib import rclone_two_mount_writer_fence as fence

        fence.normalization_pending.return_value = True

        with mock.patch.object(
            runner.early, "execute"
        ) as recover:

            self.assertEqual(
                runner.dispatch_recovery(),
                "BLOCKED_INCONSISTENT_STATE"
            )

        recover.assert_not_called()


if __name__ == '__main__':
    unittest.main()
