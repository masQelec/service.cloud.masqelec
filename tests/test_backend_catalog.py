import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from lib import backend_catalog, gaming_editorial, gaming_mixed, gaming_navigation, quiesce, storage_retry

class BackendCatalogTests(unittest.TestCase):
    def test_role_and_existing_workers(self):
        worker = backend_catalog.CatalogMaintenance(Path("/profile"), lambda: False, log=Mock())
        schedule = Mock()
        with patch.object(quiesce, "closed", return_value=False), \
             patch.object(gaming_editorial, "role", return_value="MASTER"), \
             patch.object(storage_retry, "link_available", return_value=True), \
             patch.object(gaming_mixed, "refresh") as mixed, \
             patch.object(gaming_navigation, "tick") as nav:
            worker.tick(schedule, offline=False)
            mixed.assert_called_once()
            self.assertEqual(mixed.call_args.kwargs["role"], "MASTER")
            self.assertEqual(nav.call_args.args[:4], (schedule,"MASTER",Path("/profile"),True))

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
