import unittest
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch
from lib import backend_catalog, gaming_editorial, gaming_mixed, gaming_navigation, quiesce, storage_retry

class BackendCatalogTests(unittest.TestCase):
    def test_role_and_workers_without_legacy_refresh(self):
        worker = backend_catalog.CatalogMaintenance(Path("/profile"), lambda: False, log=Mock())
        schedule = Mock()
        with patch.object(quiesce, "closed", return_value=False), \
             patch.object(gaming_editorial, "role", return_value="MASTER"), \
             patch.object(storage_retry, "link_available", return_value=True), \
             patch.object(gaming_mixed, "refresh") as mixed, \
             patch.object(gaming_navigation, "tick") as nav:
            worker.tick(schedule, offline=False)
            mixed.assert_not_called()
            self.assertEqual(nav.call_args.args[:4], (schedule,"MASTER",Path("/profile"),True))

    def test_pin_reconcile_throttled_but_pending_recovered(self):
        with tempfile.TemporaryDirectory() as root:
            profile = Path(root)
            directory = profile / gaming_navigation.DIRECTORY
            directory.mkdir()
            worker = backend_catalog.CatalogMaintenance(profile, lambda: False)
            store = Mock()
            store.directory = directory
            pins = store.media_pins.return_value
            pins.reconcile.return_value = 0
            with patch.object(gaming_navigation, "Store", return_value=store), \
                 patch.object(backend_catalog.time, "monotonic", return_value=100) as clock:
                worker.recover_media_pins()
                worker.recover_media_pins()
                self.assertEqual(pins.reconcile.call_count, 1)
                (directory / "view-pending.json").touch()
                worker.recover_media_pins()
                store.recover_activation.assert_called_once()
                self.assertEqual(pins.reconcile.call_count, 1)
                clock.return_value = 161
                worker.recover_media_pins()
                self.assertEqual(pins.reconcile.call_count, 2)

    def test_skip_offline_gaming_unknown_role(self):
        worker = backend_catalog.CatalogMaintenance(Path("/profile"), lambda: False, log=Mock())
        with patch.object(quiesce, "closed", return_value=True), patch.object(gaming_mixed, "refresh") as mixed:
            worker.tick(Mock(), offline=True)
            worker.tick(Mock(), offline=False)
            mixed.assert_not_called()
        with patch.object(quiesce, "closed", return_value=False), \
             patch.object(gaming_editorial, "role", return_value="UNKNOWN"), \
             patch.object(gaming_mixed, "refresh") as mixed:
            worker.tick(Mock(), offline=False)
            mixed.assert_not_called()

if __name__ == "__main__":
    unittest.main()
