import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

from lib import gaming, gaming_mixed as mixed, gaming_squashfs_adaptive as adaptive


class ActiveProof(unittest.TestCase):
    def unit(self, state="active", pid="123"):
        data = dict(LoadState="loaded", ActiveState=state, MainPID=pid,
                    ControlGroup=mixed.GROUP, Job="", InvocationID="a"*32)
        return Mock(returncode=0, stdout="\n".join(f"{k}={v}" for k,v in data.items()))

    def test_running_no_global_scan(self):
        with patch.object(mixed.subprocess, "run", return_value=self.unit()), \
             patch.object(gaming, "pid_in_group", return_value=True) as member, \
             patch.object(gaming, "_processes") as scan:
            self.assertEqual(mixed.game_unit(), ("RUNNING", "a"*32))
            self.assertEqual(member.call_count, 2)
            scan.assert_not_called()

    def test_running_changed_membership_rejected(self):
        with patch.object(mixed.subprocess, "run", return_value=self.unit()), \
             patch.object(gaming, "pid_in_group", side_effect=[True, False]):
            with self.assertRaises(mixed.Denied):
                mixed.game_unit()

    def test_exit_scans_and_rejects_residual(self):
        with patch.object(mixed.subprocess, "run", return_value=self.unit("inactive", "0")), \
             patch.object(gaming, "_processes", return_value={mixed.GROUP: [(123, "game")]}):
            with self.assertRaises(mixed.Denied):
                mixed.game_unit()

    def test_cgroup_v1_v2_subgroup_and_wrong_group(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = Path(tmp)
            (proc/"123").mkdir()
            path = proc/"123"/"cgroup"
            for data in ("1:name=systemd:/game\n", "0::/game/sub\n"):
                path.write_text(data)
                self.assertTrue(gaming.pid_in_group(123, "/game", proc))
            for data in ("0::/game-other\n", "1:cpu:/game\n", "bad\n"):
                path.write_text(data)
                self.assertFalse(gaming.pid_in_group(123, "/game", proc))


class Pressure(unittest.TestCase):
    def test_earlier_adaptive_throttle(self):
        kw = dict(media_idle=True, foreground_busy=False, iowait=0)
        self.assertEqual(adaptive.rate_for(4*1024**2, cpu=70, **kw), (1024**2, "THROTTLED"))
        self.assertEqual(adaptive.rate_for(4*1024**2, cpu=87, **kw), (0, "PRESSURE"))
        self.assertEqual(adaptive.rate_for(4*1024**2, cpu=87, adaptive=False, **kw), (4*1024**2, "RUNNING"))


class TraceCandidate(unittest.TestCase):
    def test_only_selected_device_and_reads(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("trace_profile", Path(__file__).resolve().parents[1]/"tools/gaming_squashfs_trace_profile.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        rows = [
            "task block_bio_queue: 253,0 R 8191 + 2 [game]",
            "task block_bio_queue: 253,0 R 0 + 8 [game]",
            "task block_bio_queue: 253,1 R 16384 + 8 [other]",
            "task block_bio_queue: 253,0 W 16384 + 8 [other]",
        ]
        result = module.candidate(rows, "253,0", 3*module.BLOCK)
        self.assertEqual(result["priority_blocks"], [0, 1])
        self.assertEqual(result["priority_bytes"], 2*module.BLOCK)
        self.assertFalse(result["validated"])
        with self.assertRaises(ValueError):
            module.candidate(rows, "253,0", 4096)
