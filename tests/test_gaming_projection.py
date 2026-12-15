"""LAB FUSE regression for the bytes exposed to a path-based consumer."""
import importlib.util
import os
import sys
import unittest

from lib import backend_owner
from lib.gaming_range_backend import DaemonRangeAdapter
from lib.gaming_ranges import MIN_CHUNK, VERSION
import test_gaming_range


@unittest.skipUnless(importlib.util.find_spec("pyfuse3") and os.path.exists("/dev/fuse"), "LAB FUSE tools")
class ProjectionTests(unittest.TestCase):
    def test_pinned_inode_random_read_write_denial_and_in_place_tamper(self):
        import trio
        from lib.gaming_projection import Projection, ProjectionIOError, run_projected

        Fixture = test_gaming_range.RangeCatalogTests
        fixture = Fixture("test_signed_random_read_and_no_provider_catalog_access")
        Fixture.setUpClass()
        self.addCleanup(Fixture.doClassCleanups)
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        identity = fixture.publish_selection()
        projection = fixture.home / "view"
        projection.mkdir(mode=0o700)
        with backend_owner.daemon(fixture.policy, fixture.root) as owner:
            adapter = DaemonRangeAdapter(fixture.sessions, owner=owner, boot="boot")
            adapter.prepare(VERSION, fixture.client, **identity, system="nes", game_id="a")
            # Replace the published path after admission. The pinned descriptor
            # must still supply the signed inode, even to a later POSIX open.
            original = fixture.path.with_name("old")
            fixture.path.rename(original)
            fixture.path.write_bytes(b"X" * original.stat().st_size)
            view = Projection(adapter, identity)
            code = """
import errno, os, sys
with open(sys.argv[1], 'rb') as stream:
    assert os.pread(stream.fileno(), 4, int(sys.argv[2])-2) == b'AABB'
    assert os.pread(stream.fileno(), 3, 2*int(sys.argv[2])) == b'END'
try:
    os.open(sys.argv[1], os.O_WRONLY)
except OSError as exc:
    assert exc.errno in (errno.EROFS, errno.EACCES)
else:
    raise AssertionError('projection allowed a write')
"""
            args = [sys.executable, "-c", code, str(projection / view.entrypoint), str(MIN_CHUNK)]
            result = trio.run(lambda: run_projected(view, projection, args, timeout=10))
            self.assertEqual(result.returncode, 0, result.stderr)
            # Modification of the same inode is a different case. No
            # previously verified user-space or kernel page may be replayed.
            with original.open("r+b") as output:
                output.seek(MIN_CHUNK - 2)
                output.write(b"XX")
            view = Projection(adapter, identity)
            with self.assertRaises(ProjectionIOError):
                trio.run(lambda: run_projected(view, projection, args, timeout=10))
            self.assertEqual(view.served, 0)
            self.assertFalse(projection.is_mount())
            self.assertTrue(adapter.release(VERSION, **identity, consumer_exited=True))
