"""No privileged I/O, no actual device, no production data."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from lib import gaming_runtime_evidence as ev
from lib import gaming_squashfs_volume as volumes
from lib import gaming_squashfs_adaptive as adaptive
from lib import quiesce as q
from test_gaming_squashfs_predictive import config


class Evidence(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.state = dict(boot="boot", reservation="reservation", generation="a"*64,
                          squashfs_digest="b"*64, game="gc-"+"a"*32,
                          native={"manifest_digest":"a"*64})
        self.body = dict(port_digest="c"*64, profile_revision=3,
                         image=dict(sha256="d"*64, bytes=2*ev.BLOCK+4096),
                         verity=dict(root_hash="e"*64),
                         profiles={"Amlogic-ng.arm": config(priority_blocks=[1]),
                                   "Amlogic-ne.aarch64": config()})
        self.port = dict(port_id="synthetic", revision="f"*64, variant="v1",
                         engine=dict(name="engine", abi="aarch64",
                                     adapter="engine-1", sha256="1"*64))
        self.now = 0

    def clock(self):
        self.now += 10
        return self.now

    def recorder(self, **kw):
        return ev.Recorder(self.state, self.body, self.port, "Amlogic-ng.arm",
                           warm=False, clock=self.clock, **kw)

    def test_opt_in_and_pin(self):
        owner = SimpleNamespace(root=self.root)
        def start():
            return ev.start(owner, self.state, self.body, self.port, "Amlogic-ng.arm", False)
        self.assertIsNone(start())
        q.write_state(self.root, ev.ENABLE, dict(boot="other", descriptor_sha256="b"*64))
        self.assertIsNone(start())
        q.write_state(self.root, ev.ENABLE, dict(boot="boot", descriptor_sha256="b"*64))
        self.assertIsInstance(start(), ev.Recorder)
        (self.root/ev.ENABLE).chmod(0o644)
        self.assertIsNone(start())

    def test_unsafe_root_disables_and_no_output(self):
        self.root.chmod(0o755)
        self.assertIsNone(ev.start(SimpleNamespace(root=self.root), self.state, self.body,
                                   self.port, "Amlogic-ng.arm", False))
        self.assertFalse((self.root/ev.REPORT).exists())

    def test_exact_bytes_and_order_initial_background(self):
        recorder = self.recorder()
        calls = []
        def read(off, length):
            calls.append((off, length))
            return bytes(length)
        leased = SimpleNamespace(read=read, guard=lambda: None)
        cfg = self.body["profiles"]["Amlogic-ng.arm"]
        size = self.body["image"]["bytes"]
        done, remaining = volumes.preload(leased, size, cfg, telemetry=recorder)
        self.assertEqual(done, 2*ev.BLOCK)
        self.assertEqual(remaining, (2,))
        more, complete = adaptive.background(size, remaining,
            recorder.reader(read, "BACKGROUND"), cap=4*ev.BLOCK,
            observe=lambda: dict(media_idle=True, foreground_busy=False,
                                 cpu=0, iowait=0, adaptive=False),
            clock=lambda: self.clock()/10, sleep=lambda _: None)
        self.assertEqual((more, complete), (4096, True))
        events = recorder.report["events"]
        self.assertEqual(calls, [(ev.BLOCK, ev.BLOCK), (0, ev.BLOCK), (2*ev.BLOCK, 4096)])
        self.assertEqual([x["source"] for x in events], ["INITIAL", "INITIAL", "BACKGROUND"])
        self.assertEqual([x["offset_bytes"] for x in events], [a for a,b in calls])
        self.assertEqual([x["returned_bytes"] for x in events], [b for a,b in calls])
        self.assertTrue(all(x["duration_ns"]>0 for x in events))
        self.assertEqual([x["seq"] for x in events], [0,1,2])

    def test_exception_and_short_read_not_hidden(self):
        rec = self.recorder()
        def bad(*_):
            raise OSError("secret-path")
        with self.assertRaisesRegex(OSError, "secret-path"):
            rec.reader(bad, "BACKGROUND")(0,4096)
        self.assertEqual(rec.reader(lambda *_: b"x", "INITIAL")(0,4096), b"x")
        self.assertEqual([e["result"] for e in rec.report["events"]], ["FAILED","FAILED"])
        self.assertNotIn("secret-path", json.dumps(rec.report))

    def test_bounded_and_changes(self):
        rec = self.recorder(limit=2)
        rec.change("phase", phase="READY")
        rec.change("phase", phase="READY")
        rec.change("phase", phase="RUNNING")
        rec.event("phase", phase="STOPPED")
        self.assertEqual(len(rec.report["events"]), 2)
        self.assertEqual(rec.report["dropped_events"], 1)

    def test_private_snapshot_and_unknown_measurements(self):
        rec = self.recorder()
        self.assertTrue(rec.finish(self.root, "STOPPED"))
        path = self.root/ev.REPORT
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        report = json.loads(path.read_bytes())
        self.assertEqual(report["schema"], ev.SCHEMA)
        self.assertFalse(report["validated"])
        self.assertEqual(report["status"], "PARTIAL")
        self.assertEqual(report["identity"]["target"], "Amlogic-ng.arm")
        self.assertEqual(report["identity"]["image_sha256"], "d"*64)
        self.assertTrue(all(v is None for v in report["measurements"].values()))
        self.assertFalse(report["coverage"]["foreground_reads"])
        self.assertEqual(report["configuration"]["reference_link_bps"], 100000000)

    def test_ne_identity_separate(self):
        rec = ev.Recorder(self.state, self.body, self.port, "Amlogic-ne.aarch64",
                          warm=True, clock=self.clock)
        self.assertEqual(rec.report["identity"]["target"], "Amlogic-ne.aarch64")
        self.assertTrue(rec.report["initial_full_vfs_hint"])
        self.assertFalse(rec.report["coverage"]["cache_hits_misses"])

    def test_observer_failure_does_not_change_read_or_gameplay(self):
        rec = self.recorder()
        with patch.object(rec, "clock", side_effect=RuntimeError("clock")):
            self.assertEqual(rec.reader(lambda *_: b"data", "INITIAL")(0,4), b"data")
        self.assertTrue(rec.failed)
        with patch.object(ev, "_replace_private", side_effect=OSError("disk")):
            self.assertFalse(rec.finish(self.root, "STOPPED"))
        self.assertFalse((self.root/ev.REPORT).exists())

    def test_snapshot_does_not_follow_existing_report_symlink(self):
        other = self.root/"untouched"
        other.write_text("unchanged")
        (self.root/ev.REPORT).symlink_to(other)
        self.assertTrue(self.recorder().finish(self.root, "STOPPED"))
        self.assertEqual(other.read_text(), "unchanged")
        self.assertFalse((self.root/ev.REPORT).is_symlink())


if __name__ == "__main__":
    unittest.main()
