from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from lib import quiesce
from lib import rclone_two_mount_writer_fence as writer

OWNER = "a" * 32
OTHER = "b" * 32


class QuiesceTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "gate"

    def test_active_task_timeout_and_fencing(self):
        with quiesce.service(self.root), quiesce.operation(self.root):
            self.assertEqual(quiesce.wait_ready(OWNER, 0, self.root), "TIMEOUT")
            self.assertEqual(quiesce.status(OWNER, self.root), "DRAINING")
            denied = threading.Event()

            def competing_work():
                with self.assertRaises(BlockingIOError):
                    with quiesce.operation(self.root):
                        self.fail("admitted while paused")
                denied.set()

            worker = threading.Thread(target=competing_work)
            worker.start()
            worker.join(2)
            self.assertTrue(denied.is_set())
            with quiesce.operation(self.root):
                pass  # Nested writer of an already admitted operation.
            with self.assertRaises(PermissionError):
                quiesce.release(OTHER, self.root)
            with self.assertRaises(BlockingIOError):
                quiesce.request(OTHER, self.root)
        self.assertEqual(quiesce.status(OWNER, self.root), "READY")

    def test_restart_and_independent_recovery(self):
        with quiesce.service(self.root):
            self.assertEqual(quiesce.wait_ready(OWNER, 1, self.root), "READY")
        with quiesce.service(self.root):
            with self.assertRaises(BlockingIOError):
                with quiesce.operation(self.root):
                    self.fail("admission after Kodi restart")
            command = (
                "from pathlib import Path; from lib.quiesce import release; "
                "import sys; assert release(sys.argv[1], Path(sys.argv[2]))"
            )
            subprocess.run([sys.executable, "-c", command, OWNER, str(self.root)],
                           check=True, timeout=5)
            self.assertEqual(quiesce.status(OWNER, self.root), "NOT_OWNER")
            with quiesce.operation(self.root):
                pass

    def test_shutdown_cancels_wait_without_consuming_new_work(self):
        with quiesce.service(self.root):
            quiesce.request(OWNER, self.root)
            stop = threading.Event()
            pending = threading.Event()
            invoked = []
            original = quiesce.operation

            def operation(**kwargs):
                pending.set()
                return original(self.root, **kwargs)

            with patch.object(quiesce, "operation", operation):
                worker = threading.Thread(target=quiesce.run, args=(lambda: invoked.append(1), stop.is_set))
                worker.start()
                self.assertTrue(pending.wait(2))
                self.assertEqual(quiesce.status(OWNER, self.root), "READY")
                stop.set()
                worker.join(2)
                self.assertFalse(worker.is_alive())
                self.assertEqual(invoked, [])
                stop.clear()
                next_worker = threading.Thread(target=quiesce.run, args=(lambda: invoked.append(1), stop.is_set))
                next_worker.start()
                self.assertTrue(quiesce.release(OWNER, self.root))
                next_worker.join(2)
                self.assertEqual(invoked, [1])

    def test_cross_process_active_lock_released_on_process_loss(self):
        command = (
            "from pathlib import Path; from lib.quiesce import operation; import sys; "
            "from time import sleep\n"
            "with operation(Path(sys.argv[1])):\n print('ACTIVE', flush=True); sleep(60)"
        )
        with quiesce.service(self.root), subprocess.Popen(
            [sys.executable, "-c", command, str(self.root)], stdout=subprocess.PIPE,
            text=True,
        ) as child:
            try:
                self.assertEqual(child.stdout.readline().strip(), "ACTIVE")
                self.assertEqual(quiesce.wait_ready(OWNER, 0, self.root), "TIMEOUT")
            finally:
                child.kill()
                child.wait(3)
            self.assertEqual(quiesce.status(OWNER, self.root), "READY")

    def test_timed_out_child_keeps_active_lease_until_it_finishes(self):
        completed = threading.Event()
        child = threading.Thread(target=lambda: completed.wait(3))
        with quiesce.service(self.root):
            with quiesce.operation(self.root):
                quiesce.start_child(child, self.root)
            try:
                self.assertEqual(quiesce.wait_ready(OWNER, 0, self.root), "TIMEOUT")
            finally:
                completed.set()
                child.join(2)
            self.assertFalse(child.is_alive())
            self.assertEqual(quiesce.status(OWNER, self.root), "READY")

    def test_refuses_unpatched_service_and_fences_manual_writer(self):
        with self.assertRaises(RuntimeError):
            quiesce.request(OWNER, self.root)
        original = quiesce.operation
        fence = self.root.parent / "writer"
        with quiesce.service(self.root), patch.object(writer, "FENCE_PARENT", str(fence)), \
                patch.object(quiesce, "operation", lambda: original(self.root)):
            quiesce.request(OWNER, self.root)
            with self.assertRaises(BlockingIOError):
                with writer.hold():
                    self.fail("manual writer admitted during pause")
            quiesce.release(OWNER, self.root)
            with writer.hold() as lease:
                self.assertTrue(lease.owned())


if __name__ == "__main__":
    unittest.main()
