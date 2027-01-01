import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock

from lib import gaming_squashfs_adaptive as a, gaming_squashfs_manifest as sq
from lib import quiesce as q, tvheadend_activity as tvh


class Lease(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root/".masqelec-reservation"
        self.record = a.reservation_record("a"*32, "b"*64, 100, 200, 10, "/remote/image")
        self.absent = Mock(return_value=True)

    def lease(self, **kwargs):
        return a.reservation(self.root, self.record, free=lambda: 110,
                             absent=kwargs.get("absent", self.absent))

    def test_durable_and_concurrent_exclusion(self):
        results = []
        def contender():
            try:
                with self.lease():
                    results.append("WRONG")
            except BlockingIOError:
                results.append("BUSY")
        with self.lease():
            self.assertEqual(q.read_state(self.state, a.RECORD), self.record)
            thread = threading.Thread(target=contender)
            thread.start()
            thread.join(2)
            self.assertEqual(results, ["BUSY"])
        self.assertIsNone(q.read_state(self.state, a.RECORD))

    def test_recovery_requires_proof(self):
        with self.assertRaisesRegex(RuntimeError, "RECOVERY_REQUIRED"):
            with self.lease(absent=Mock(side_effect=[True, False])):
                pass
        self.assertEqual(q.read_state(self.state, a.RECORD), self.record)
        with self.assertRaisesRegex(ValueError, "RECOVERY_REQUIRED"):
            with self.lease(absent=lambda _: False):
                self.fail("admitted")
        with self.lease():
            self.assertEqual(q.read_state(self.state, a.RECORD), self.record)
        self.assertIsNone(q.read_state(self.state, a.RECORD))

    def test_exception_clean_release_and_low_space(self):
        with self.assertRaisesRegex(RuntimeError, "fault"):
            with self.lease():
                raise RuntimeError("fault")
        self.assertIsNone(q.read_state(self.state, a.RECORD))
        with self.assertRaisesRegex(ValueError, "USB_REQUIRED"):
            with a.reservation(self.root, self.record, free=lambda: 109, absent=self.absent):
                self.fail("admitted")
        self.assertIsNone(q.read_state(self.state, a.RECORD))
        too_big = a.reservation_record("a"*32, "b"*64, 201, 200, 10, "/remote/image")
        with self.assertRaisesRegex(ValueError, "USB_REQUIRED"):
            with a.reservation(self.root, too_big, free=lambda: 1000, absent=self.absent):
                self.fail("admitted")

    def test_native_cleaner_wait_and_no_direct_eviction(self):
        now = [0]
        sentinel = self.root/"vfs-data"
        sentinel.write_bytes(b"keep")
        check = Mock()
        with a.reservation(self.root, self.record, free=lambda: 109 if now[0] < 2 else 115,
                           absent=self.absent, reclaim_seconds=3, reclaim_guard=check,
                           clock=lambda: now[0], sleep=lambda t: now.__setitem__(0, now[0]+t)):
            self.assertEqual(now[0], 2)
            self.assertEqual(q.read_state(self.state, a.RECORD), self.record)
            self.assertEqual(sentinel.read_bytes(), b"keep")
        self.assertEqual(check.call_count, 3)
        self.assertIsNone(q.read_state(self.state, a.RECORD))

    def test_reclaim_timeout_guard_and_residual(self):
        now = [0]
        def attempt(free, guard=lambda: None, absent=None):
            return a.reservation(self.root, self.record, free=free,
                absent=absent or self.absent, reclaim_seconds=2, reclaim_guard=guard,
                clock=lambda: now[0], sleep=lambda t: now.__setitem__(0, now[0]+t))
        with self.assertRaisesRegex(ValueError, "USB_REQUIRED"):
            with attempt(lambda: 109):
                self.fail("admitted")
        self.assertEqual(now[0], 2)
        with self.assertRaisesRegex(ValueError, "MEDIA_BUSY"):
            with attempt(lambda: 109, Mock(side_effect=ValueError("MEDIA_BUSY"))):
                self.fail("admitted")
        with self.assertRaisesRegex(ValueError, "SQUASHFS_CANCELLED"):
            with attempt(lambda: 109, Mock(side_effect=ValueError("SQUASHFS_CANCELLED"))):
                self.fail("admitted")
        with self.assertRaisesRegex(ValueError, "RECOVERY_REQUIRED"):
            with attempt(lambda: 115, absent=Mock(side_effect=[True, False])):
                self.fail("admitted")
        with self.assertRaisesRegex(ValueError, "USB_REQUIRED"):
            with attempt(Mock(side_effect=[115,109])):
                self.fail("admitted")
        self.assertIsNone(q.read_state(self.state, a.RECORD))

    def test_over_budget_does_not_wait(self):
        record = a.reservation_record("a"*32, "b"*64, 201, 200, 10, "/remote/image")
        free, sleep = Mock(), Mock()
        with self.assertRaisesRegex(ValueError, "USB_REQUIRED"):
            with a.reservation(self.root, record, free=free, absent=self.absent,
                               reclaim_seconds=12, sleep=sleep):
                self.fail("admitted")
        free.assert_not_called()
        sleep.assert_not_called()

    def test_untracked_residual_rejected(self):
        with self.assertRaisesRegex(ValueError, "RECOVERY_REQUIRED"):
            with self.lease(absent=lambda _: False):
                self.fail("admitted")
        self.assertIsNone(q.read_state(self.state, a.RECORD))

    def test_corrupt_state_not_retired(self):
        self.state.mkdir(mode=0o700)
        q.write_state(self.state, a.RECORD, dict(self.record, work="/other"))
        with self.assertRaisesRegex(ValueError, "RESERVATION"):
            with self.lease():
                self.fail("admitted")
        self.absent.assert_not_called()


class Scheduler(unittest.TestCase):
    def setUp(self):
        self.now = 0.
        self.states = []
        self.reads = []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def read(self, offset, count):
        self.reads.append((offset, count, self.now))
        return bytes(count)

    def run_bg(self, observe, **kwargs):
        return a.background(2*sq.BLOCK, (0,1), self.read, cap=4*sq.MIB,
            observe=observe, clock=self.clock, sleep=self.sleep,
            on_state=lambda rate, reason: self.states.append((rate, reason)), **kwargs)

    def test_pause_resume_foreground_and_media(self):
        def observe():
            return dict(media_idle=self.now >= 2, foreground_busy=self.now < 3,
                        cpu=10, iowait=0)
        self.assertEqual(self.run_bg(observe), (2*sq.BLOCK, True))
        self.assertGreaterEqual(self.reads[0][2], 3)
        self.assertEqual([x[1] for x in self.states], ["MEDIA", "FOREGROUND", "RUNNING"])

    def test_throttle_and_pause_unknown(self):
        self.assertEqual(self.run_bg(lambda: dict(media_idle=True, foreground_busy=False,
                                                 cpu=80, iowait=0)), (2*sq.BLOCK, True))
        self.assertEqual(self.now, 8)
        self.assertEqual(self.states[0], (sq.MIB, "THROTTLED"))
        self.reads.clear()
        self.assertEqual(self.run_bg(lambda: dict(media_idle=None, foreground_busy=False,
                                                 cpu=0, iowait=0), max_pause=1), (0, False))
        self.assertEqual(self.reads, [])

    def test_cancel_during_pause_and_read_failure(self):
        self.assertEqual(self.run_bg(lambda: dict(media_idle=False, foreground_busy=False,
                                                 cpu=0, iowait=0),
                                     cancelled=lambda: self.now >= .5), (0, False))
        self.assertEqual(self.reads, [])
        with self.assertRaisesRegex(ValueError, "SHORT_READ"):
            a.background(sq.BLOCK, (0,), lambda *_: b"", cap=1,
                         observe=lambda: dict(media_idle=True, foreground_busy=False, cpu=0,iowait=0))

    def test_real_thread_foreground_signal(self):
        foreground = threading.Event()
        foreground.set()
        tried = threading.Event()
        reads = []
        def observe():
            tried.set()
            return dict(media_idle=True, foreground_busy=foreground.is_set(), cpu=0,iowait=0)
        def run():
            a.background(4096, (0,), lambda off,n: reads.append(n) or bytes(n),
                         cap=64*sq.MIB, observe=observe)
        t = threading.Thread(target=run)
        t.start()
        self.assertTrue(tried.wait(2))
        self.assertEqual(reads, [])
        foreground.clear()
        t.join(2)
        self.assertFalse(t.is_alive())
        self.assertEqual(reads, [4096])

    def test_existing_media_decisions_and_hard_gate(self):
        idle = lambda: tvh.ActivityDecision(tvh.IDLE)
        active = lambda: tvh.ActivityDecision(tvh.DEFERRED_RECORDING)
        self.assertTrue(a.activity_allowed(idle, idle))
        self.assertFalse(a.activity_allowed(idle, active))
        self.assertFalse(a.activity_allowed(idle, Mock(side_effect=OSError)))
        self.assertEqual(a.rate_for(4,media_idle=False,foreground_busy=False,
                                    cpu=0,iowait=0,adaptive=False), (0,"MEDIA"))
        self.assertEqual(a.rate_for(4,media_idle=True,foreground_busy=False,
                                    cpu=91,iowait=0,adaptive=False), (0,"PRESSURE"))

    def test_cpu_delta(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"stat"
            path.write_text("cpu 10 0 10 80 0 0 0 0\n")
            cpu = a.CpuPressure(path, clock=self.clock)
            self.assertEqual(cpu.sample(), (None,None))
            self.now = 1
            path.write_text("cpu 20 0 20 150 10 0 0 0\n")
            self.assertEqual(cpu.sample(), (20,10))
