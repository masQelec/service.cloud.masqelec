import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from lib import rclone_two_mount_writer_fence as fence


class WriterFenceTests(unittest.TestCase):

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)

        self.parent = str(
            Path(temp.name) / "writer-fence"
        )

    def test_lease_only_owned_inside_context(self):
        with fence.hold(self.parent) as lease:
            self.assertTrue(lease.owned())

        self.assertFalse(lease.owned())

    def test_reentrant_acquisition_is_rejected(self):
        with fence.hold(self.parent):
            with self.assertRaises(BlockingIOError):
                with fence.hold(self.parent):
                    self.fail("Duplicate ownership")

    def test_other_thread_cannot_acquire(self):
        result = []

        def attempt():
            try:
                with fence.hold(self.parent):
                    result.append("acquired")
            except BlockingIOError:
                result.append("blocked")

        with fence.hold(self.parent):
            worker = threading.Thread(target=attempt)
            worker.start()
            worker.join(timeout=5)

            self.assertFalse(worker.is_alive())
            self.assertEqual(result, ["blocked"])

    def test_lease_cannot_transfer_to_another_thread(self):
        result = []

        with fence.hold(self.parent) as lease:
            worker = threading.Thread(
                target=lambda: result.append(
                    lease.owned()
                )
            )

            worker.start()
            worker.join(timeout=5)

            self.assertFalse(worker.is_alive())
            self.assertEqual(result, [False])
            self.assertTrue(lease.owned())

    def test_other_process_cannot_acquire(self):
        script = """
import sys
from lib import rclone_two_mount_writer_fence as fence

try:
    with fence.hold(sys.argv[1]):
        sys.exit(1)
except BlockingIOError:
    sys.exit(17)
"""

        with fence.hold(self.parent):
            result = subprocess.run(
                [sys.executable, "-c", script,
                 self.parent],
                capture_output=True,
                timeout=10,
            )

            self.assertEqual(
                result.returncode, 17
            )

    def test_process_exit_releases_lock(self):
        script = """
import os
import sys
from lib import rclone_two_mount_writer_fence as fence

with fence.hold(sys.argv[1]):
    os._exit(23)
"""

        result = subprocess.run(
            [sys.executable, "-c", script,
             self.parent],
            capture_output=True,
            timeout=10,
        )

        self.assertEqual(result.returncode, 23)

        with fence.hold(self.parent) as lease:
            self.assertTrue(lease.owned())

    def test_exception_releases_lock(self):
        with self.assertRaises(RuntimeError):
            with fence.hold(self.parent):
                raise RuntimeError("synthetic")

        with fence.hold(self.parent) as lease:
            self.assertTrue(lease.owned())

    def test_private_permissions(self):
        with fence.hold(self.parent):
            root = Path(self.parent)

            self.assertEqual(
                root.stat().st_mode & 0o777,
                0o700
            )

            self.assertEqual(
                (root / ".lock").stat().st_mode
                & 0o777,
                0o600
            )

    def test_symlink_lock_rejected(self):
        root = Path(self.parent)
        root.mkdir(mode=0o700)

        foreign = root.parent / "foreign"
        foreign.write_bytes(b"synthetic")

        (root / ".lock").symlink_to(foreign)

        with self.assertRaises(OSError):
            with fence.hold(self.parent):
                self.fail("Unsafe lock accepted")

        self.assertEqual(
            foreign.read_bytes(), b"synthetic"
        )

    def test_insecure_lock_rejected(self):
        root = Path(self.parent)
        root.mkdir(mode=0o700)

        path = root / ".lock"
        path.touch()
        path.chmod(0o666)

        with self.assertRaises(ValueError):
            with fence.hold(self.parent):
                self.fail("Unsafe permissions accepted")


if __name__ == "__main__":
    unittest.main()
