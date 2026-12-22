import tempfile
import unittest

from pathlib import Path
from types import SimpleNamespace
from concurrent.futures import Future

from lib import backend_owner
from lib import backend_reload
from lib import gaming_ipc
from lib import quiesce


class ReloadTests(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        base = Path(temp.name)

        self.root = base / "runtime"
        self.root.mkdir(mode=0o700)

        self.path = base / "scheduler"
        self.path.mkdir(mode=0o700)

        quiesce.write_state(
            self.path,
            backend_owner.SELECTOR,
            {"version": 1, "owner": "daemon"},
        )

        self.worker = SimpleNamespace(
            root=self.root,
            path=self.path,
            boot="test-boot",
            stopping=False,
            ipc=gaming_ipc.Dispatcher({}, "2.3.43"),
            catalog_job=None,
            slot_job=None,
        )

    def test_idle_backend(self):
        with backend_reload.admission(self.worker) as ready:
            self.assertTrue(ready)
            self.assertTrue(self.worker.ipc.reload_closed)

            with self.assertRaises(BlockingIOError):
                with quiesce._lock(
                    "admission",
                    backend_owner.EXCLUSIVE,
                    self.root,
                ):
                    pass

        self.assertFalse(self.worker.ipc.reload_closed)

    def test_gaming_blocks_reload(self):
        quiesce.write_state(
            self.root,
            "session-v1",
            {"mode": "GAMING", "boot_id": "test-boot"},
        )

        with backend_reload.admission(self.worker) as ready:
            self.assertFalse(ready)

    def test_draining_blocks_reload(self):
        quiesce.write_state(
            self.root,
            "session-v1",
            {"mode": "DRAINING", "boot_id": "test-boot"},
        )

        with backend_reload.admission(self.worker) as ready:
            self.assertFalse(ready)

    def test_catalog_job_blocks_reload(self):
        self.worker.catalog_job = Future()

        with backend_reload.admission(self.worker) as ready:
            self.assertFalse(ready)

    def test_slot_job_blocks_reload(self):
        self.worker.slot_job = Future()

        with backend_reload.admission(self.worker) as ready:
            self.assertFalse(ready)

    def test_completed_job_allows_reload(self):
        self.worker.catalog_job = Future()
        self.worker.catalog_job.set_result(None)

        with backend_reload.admission(self.worker) as ready:
            self.assertTrue(ready)

    def test_active_ipc_blocks_reload(self):
        self.assertTrue(self.worker.ipc.enter_request())

        try:
            with backend_reload.admission(self.worker) as ready:
                self.assertFalse(ready)
        finally:
            self.worker.ipc.leave_request()

    def test_active_cloud_work_blocks_reload(self):
        with quiesce.operation(self.root):
            with backend_reload.admission(self.worker) as ready:
                self.assertFalse(ready)

        self.assertFalse(self.worker.ipc.reload_closed)

    def test_activation_blocks_reload(self):
        with quiesce._lock(
            "backend-activation",
            backend_owner.EXCLUSIVE,
            self.root,
        ):
            with backend_reload.admission(self.worker) as ready:
                self.assertFalse(ready)

        self.assertFalse(self.worker.ipc.reload_closed)

    def test_wrong_owner_blocks_reload(self):
        quiesce.write_state(
            self.path,
            backend_owner.SELECTOR,
            {"version": 1, "owner": "addon"},
        )

        with backend_reload.admission(self.worker) as ready:
            self.assertFalse(ready)

        self.assertFalse(self.worker.ipc.reload_closed)

    def test_exception_restores_admission(self):
        with self.assertRaises(RuntimeError):
            with backend_reload.admission(self.worker) as ready:
                self.assertTrue(ready)
                raise RuntimeError("Simulated failure")

        self.assertFalse(self.worker.ipc.reload_closed)


if __name__ == "__main__":
    unittest.main()
