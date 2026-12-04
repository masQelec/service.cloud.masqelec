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
        from lib import rclone_two_mount_client_early_boot as client
        with mock.patch.object(runner.constants, 'RCLONE_TWO_MOUNT_CLIENT_RECOVERY_ENABLED', True), mock.patch.object(client, '_get_role', return_value='CLIENT') as identity, mock.patch.object(client, 'execute', return_value='NO_PENDING') as recover, mock.patch.object(runner.early, 'execute', side_effect=AssertionError('Must not use MASTER cutover recovery')), contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(runner.main(['--recover']), 0)
        identity.assert_called()
        recover.assert_called_once_with(authorized=True)
        self.assertIn('MASQELEC_EARLY_BOOT=NO_PENDING', output.getvalue())

    def test_verified_client_rollback_is_reported_as_success(self):
        from lib import rclone_two_mount_client_early_boot as client
        with mock.patch.object(runner.constants, 'RCLONE_TWO_MOUNT_CLIENT_RECOVERY_ENABLED', True), mock.patch.object(client, '_get_role', return_value='CLIENT'), mock.patch.object(client, 'execute', return_value='ROLLED_BACK_VERIFIED'), contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(runner.main(['--recover']), 0)
        self.assertIn('MASQELEC_EARLY_BOOT=ROLLED_BACK_VERIFIED', output.getvalue())

    def test_unknown_role_never_invokes_any_real_recovery(self):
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
if __name__ == '__main__':
    unittest.main()
