import os
import subprocess
import sys
import unittest
from unittest.mock import patch
from test_catalog_bootstrap import CatalogRecoveryTests, catalog


class FinalCatalogTests(CatalogRecoveryTests):
    def test_pending_manifest_blocks_remote_rollback(self):
        with patch.object(catalog, '_write_local_version', side_effect=OSError('synthetic interruption')):
            self.assertFalse(self.sync())
        self.assertEqual(catalog._bootstrap_target(), self.remote)
        self.remote = self.remote.replace('2026-12-13', '2026-12-12')
        self.assertFalse(self.sync())
        self.assertTrue(catalog._bootstrap_pending())
        self.assertFalse(self.version.exists())

    def test_same_time_different_hash_blocks(self):
        with patch.object(catalog, '_write_local_version', side_effect=OSError('synthetic interruption')):
            self.assertFalse(self.sync())
        original = self.remote
        self.remote = ('0' * 64) + self.remote[64:]
        count = self.downloads
        self.assertFalse(self.sync())
        self.assertEqual(self.downloads, count)
        self.assertEqual(catalog._bootstrap_target(), original)

    def test_verified_newer_generation_can_resume(self):
        with patch.object(catalog, '_write_local_version', side_effect=OSError('synthetic interruption')):
            self.assertFalse(self.sync())
        self.remote = self.remote.replace('2026-12-13', '2026-12-14')
        self.sync()
        self.assert_complete()

    def test_normal_sync_has_durable_marker(self):
        self.assertTrue(self.sync())
        self.remote = self.remote.replace('2026-12-13', '2026-12-14')
        with patch.object(catalog, '_write_local_version', side_effect=OSError('synthetic interruption')):
            self.assertFalse(self.sync(bootstrap=False))
        self.assertEqual(catalog._bootstrap_target(), self.remote)
        self.sync(bootstrap=False)
        self.assert_complete()

    def test_cross_process_lock_and_stable_inode(self):
        self.assertTrue(catalog.acquire_lock())
        try:
            inode = os.stat(catalog.LOCK_PATH).st_ino
            script = 'import os,fcntl,sys; f=os.open(sys.argv[1],os.O_RDWR); fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)'
            other = subprocess.run([sys.executable, '-c', script, catalog.LOCK_PATH], capture_output=True, timeout=5)
            self.assertNotEqual(other.returncode, 0)
            self.assertFalse(catalog.acquire_lock())
        finally:
            catalog.release_lock()
        self.assertTrue(catalog.acquire_lock())
        try:
            self.assertEqual(os.stat(catalog.LOCK_PATH).st_ino, inode)
        finally:
            catalog.release_lock()


if __name__ == '__main__':
    names = [name for name in FinalCatalogTests.__dict__ if name.startswith('test_')]
    result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(FinalCatalogTests(name) for name in names))
    raise SystemExit(0 if result.wasSuccessful() else 1)
