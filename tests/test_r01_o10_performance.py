"""R01-O10: bounded warm-path optimizations, not physical throughput tests."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from lib import gaming, gaming_mixed as mixed, gaming_native_attach as attach
from lib import gaming_squashfs_runtime as sr, gaming_squashfs_verity as dv
from lib import gaming_squashfs_manifest as sq, gaming_squashfs_adaptive as adaptive


class Batches(unittest.TestCase):
    def test_priority_order_last_range_and_guards(self):
        size = 4*sq.BLOCK+4096
        calls, progress = [], []
        guard = Mock()
        def read(off, count):
            calls.append((off, count))
            return bytes(count)
        self.assertEqual(dv.prefetch(size, (2,3,0,1,4), read, guard=guard,
                                     progress=progress.append, batch_blocks=2),
                         (size, True))
        self.assertEqual(calls, [(2*sq.BLOCK, 2*sq.BLOCK),
                                 (0, 2*sq.BLOCK), (4*sq.BLOCK, 4096)])
        self.assertEqual(guard.call_count, 6)
        self.assertEqual(progress, [2*sq.BLOCK,4*sq.BLOCK,size])

    def test_cancel_corrupt_and_duplicate(self):
        read = Mock(side_effect=lambda o,n: bytes(n))
        self.assertEqual(dv.prefetch(3*sq.BLOCK, (0,1,2), read, batch_blocks=2,
                         cancelled=lambda: read.call_count > 0), (2*sq.BLOCK, False))
        for indices, batch, rate in [((0,0),2,0), ((0,1),3,0), ((0,1),2,1)]:
            with self.assertRaises(ValueError):
                dv.prefetch(2*sq.BLOCK, indices, read, batch_blocks=batch, rate=rate)
        with self.assertRaisesRegex(ValueError, "SHORT_READ"):
            dv.prefetch(2*sq.BLOCK, (0,1), lambda *_: b"", batch_blocks=2)
        with self.assertRaises(RuntimeError):
            dv.prefetch(2*sq.BLOCK, (0,1), read, batch_blocks=2,
                        guard=Mock(side_effect=[None, RuntimeError("revoked")]))


class CacheHint(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.cache = Path(self.temp.name)
        self.relative = Path("ports/game/image.squashfs")
        self.data = self.cache/"vfs"/"crypt"/self.relative
        self.meta = self.cache/"vfsMeta"/"crypt"/self.relative
        self.data.parent.mkdir(parents=True)
        self.meta.parent.mkdir(parents=True)
        self.data.write_bytes(b"x"*4096)
        self.row = dict(Size=4096, Dirty=False, Rs=[dict(Pos=0, Size=4096)],
                        Fingerprint="4096,1970-01-01 00:00:00 +0000 UTC")

    def hint(self, **kw):
        self.meta.write_text(json.dumps(dict(self.row, **kw)))
        return sr.full_vfs_hint(self.cache, "crypt", self.relative, 4096, 0)

    def test_only_exact_clean_full_range(self):
        self.assertTrue(self.hint())
        for kw in (dict(Dirty=True), dict(Rs=None), dict(Rs=[dict(Pos=0, Size=2048)]),
                   dict(Size=2048), dict(Fingerprint="different")):
            self.assertFalse(self.hint(**kw))
        self.assertTrue(self.hint())
        self.assertFalse(sr.full_vfs_hint(self.cache, "crypt", self.relative, 4096, 1))
        self.assertFalse(sr.full_vfs_hint(self.cache, "crypt", "../image", 4096, 0))

    def test_symlink_sparse_and_malformed_not_trusted(self):
        self.assertTrue(self.hint())
        target = self.meta.with_suffix(".old")
        self.meta.rename(target)
        self.meta.symlink_to(target)
        self.assertFalse(sr.full_vfs_hint(self.cache, "crypt", self.relative, 4096, 0))
        self.meta.unlink()
        self.meta.write_text("invalid")
        self.assertFalse(sr.full_vfs_hint(self.cache, "crypt", self.relative, 4096, 0))
        self.data.unlink()
        with self.data.open("wb") as stream:
            stream.truncate(4096)
        self.assertFalse(self.hint())


class ActiveUnit(unittest.TestCase):
    def test_full_snapshot_required(self):
        row = dict(MainPID="123", InvocationID="a"*32, ControlGroup=mixed.GROUP,
                   LoadState="loaded", ActiveState="active", Job="")
        def run(**kw):
            result = dict(row, **kw)
            return Mock(stdout="\n".join(f"{k}={v}" for k,v in result.items()))
        with patch.object(attach.subprocess, "run", return_value=run()):
            self.assertEqual(attach.systemd_pid(), (123, "a"*32))
        for kw in (dict(ActiveState="deactivating"),dict(Job="42"),dict(LoadState="not-found"),
                   dict(InvocationID="0"*32), dict(ControlGroup="/wrong")):
            with patch.object(attach.subprocess, "run", return_value=run(**kw)):
                with self.assertRaises(mixed.Denied):
                    attach.systemd_pid()


class Pacing(unittest.TestCase):
    def test_pacing_keeps_full_guard_on_both_read_boundaries(self):
        now = [0.]
        full, pace = Mock(), Mock()
        def sleep(n):
            now[0] += n
        self.assertEqual(adaptive.background(4096, (0,), lambda o,n: bytes(n),
                         cap=4096, guard=full, pacing_guard=pace,
                         observe=lambda: dict(media_idle=True, foreground_busy=False,
                                              cpu=10, iowait=0),
                         clock=lambda: now[0], sleep=sleep), (4096, True))
        self.assertEqual(full.call_count, 2)
        self.assertEqual(pace.call_count, 4)
        self.assertEqual(now[0], 1)


class VerityStatus(unittest.TestCase):
    def test_exact_status_or_fail_closed(self):
        from lib import gaming_squashfs_volume as volume
        name = "masqelec-j4-"+"a"*32
        with patch.object(volume.subprocess, "run", return_value=Mock(stdout="0 8 verity V\n")):
            volume.verify_status(name, 4096)
        for status in ("0 8 verity C", "0 16 verity V", "0 8 linear", ""):
            with patch.object(volume.subprocess, "run", return_value=Mock(stdout=status)):
                with self.assertRaises(ValueError):
                    volume.verify_status(name, 4096)
