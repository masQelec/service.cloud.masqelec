"""Offline adapter tests: no real systemd, rclone, network or credentials."""
import importlib
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from lib import rclone_two_mount_writer_fence as fence
from lib import rclone_two_mount_boot_guard as guard
from lib import rclone_legacy_recovery_transaction as tx
from test_rclone_mount_isolation import wrapped_conf, sample_units
from test_legacy_transaction import Backend, PLAN

# Device identity is a runtime input, not a dependency of these lab tests.
import lib
with patch.dict(sys.modules, {'lib.device_utils': SimpleNamespace(get_device_role=lambda: 'CLIENT')}):
    with patch.object(lib, 'device_utils', sys.modules['lib.device_utils'], create=True):
        adapter = importlib.import_module('lib.rclone_legacy_recovery_adapter')


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.before = wrapped_conf('crypt')
        self.after = self.before.replace(b'refresh-users_library_1', b'synthetic-new-refresh')
        self.units = sample_units()

    def test_one_drive_only_change(self):
        self.assertNotEqual(self.before, self.after)
        self.assertTrue(adapter.pair_valid(self.before, self.after))

    def test_google_change_denied(self):
        modified = self.after.replace(b'refresh-updater', b'changed-google')
        self.assertFalse(adapter.pair_valid(self.before, modified))

    def test_drive_identity_change_denied(self):
        modified = self.after.replace(b'users_library_1-id', b'changed-identity')
        self.assertFalse(adapter.pair_valid(self.before, modified))

    def test_bundle_bound_to_config_and_units(self):
        digest = adapter.bundle_digest(self.before, self.after, self.units)
        changed = dict(self.units)
        changed[next(iter(changed))] += b'\n# modified\n'
        self.assertNotEqual(digest, adapter.bundle_digest(self.before, self.after, changed))
        self.assertNotEqual(digest, adapter.bundle_digest(self.before, self.before, self.units))

    def test_release_default_denies_worker(self):
        with patch.object(adapter, 'release_allowed', return_value=False), patch.object(tx, 'execute') as execute:
            self.assertEqual(adapter.tick(idle=lambda: True), 'DISABLED')
            execute.assert_not_called()

    def test_active_v2_excluded(self):
        with patch.object(adapter, 'release_allowed', return_value=True), patch.object(adapter.rollout, 'mode', return_value='active'), patch.object(tx, 'execute') as execute:
            self.assertEqual(adapter.tick(idle=lambda: True), 'NOT_LEGACY')
            execute.assert_not_called()

    def test_no_direct_mutation_without_writer_lease(self):
        ops = adapter.LegacyOperations(idle=lambda: True)
        with patch.object(ops.controller, '_control') as mutate:
            self.assertFalse(ops.stop())
            self.assertFalse(ops.start_missing())
            self.assertFalse(ops.install(Path('/nonexistent'), PLAN))
            mutate.assert_not_called()

    def test_pending_bypasses_cooldown_without_new_plan(self):
        with patch.object(adapter, 'release_allowed', return_value=True), patch.object(adapter.rollout, 'mode', return_value='legacy'), patch.object(guard, 'legacy_recovery_pending', return_value=True), patch.object(adapter, 'LAST_ATTEMPT', 0), patch.object(tx, 'execute', return_value='DEFERRED_MOUNT_HEALTH') as execute:
            self.assertEqual(adapter.tick(idle=lambda: True), 'DEFERRED_MOUNT_HEALTH')
            self.assertIsNone(execute.call_args.kwargs['prepare_plan'])

    def test_plan_factory_runs_under_common_writer_lease(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            ops = Backend()
            lease = []
            ops.bind_lease = lease.append
            def build():
                self.assertTrue(lease[-1].owned())
                with self.assertRaises(BlockingIOError):
                    with fence.hold(str(root/'writer')):
                        pass
                return PLAN
            self.assertEqual(tx.execute(root/'legacy', ops, authorized=True, prepare_plan=build, fence_parent=str(root/'writer')), 'RECOVERY_COMPLETED')
            self.assertFalse(lease[-1].owned())

    def test_pending_transaction_never_rebuilds_plan(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            ops = Backend()
            ops.media_available = False
            options = dict(authorized=True, fence_parent=str(root/'writer'))
            self.assertEqual(tx.execute(root/'legacy', ops, plan=PLAN, **options), 'DEFERRED_MEDIA_VERIFICATION')
            ops.media_available = True
            factory = Mock(side_effect=AssertionError('unexpected new plan'))
            self.assertEqual(tx.execute(root/'legacy', ops, prepare_plan=factory, **options), 'RECOVERY_COMPLETED')
            factory.assert_not_called()
            self.assertEqual(ops.install_calls, 1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
