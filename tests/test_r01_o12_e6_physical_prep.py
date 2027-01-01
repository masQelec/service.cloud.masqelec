"""E6-B/F offline safety and retention; no physical operation or transport."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from lib import gaming_port_calibration_capture as cap
from lib import gaming_port_calibration as c
from lib import gaming_runtime_evidence_export as ex
from lib import gaming_runtime_observations as obs
from test_gm_r09_e6_a4 import vector
from test_gm_r07_port_evidence_release import KEY
import gaming_manager_port_calibration as mgr


class Capture(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.root.chmod(0o700)

    def test_artifacts_exact_replay_tamper_and_quota(self):
        a=cap.Capture()
        self.assertTrue(a.append("trace\n",100,200))
        self.assertTrue(a.append("second\n",200,300))
        records=[json.loads(line) for line in a.trace.splitlines()]
        self.assertEqual(records[0]["trace"],"trace\n")
        p,_=vector()
        _,parent=ex.verify(p,KEY)
        items=a.items([],parent["report"])
        with patch.object(cap.shutil,"disk_usage",return_value=type("D",(),{"free":10**11})()):
            refs=cap.retain(self.root,items)
            self.assertEqual(refs,cap.retain(self.root,items))
            for ref in refs:
                path=self.root/cap.ROOT/ref["sha256"]
                self.assertEqual(path.stat().st_mode & 0o777,0o600)
                self.assertTrue(mgr.verify_artifact(ref,path.read_bytes()))
            with patch.object(cap,"MAX_TOTAL",1):
                with self.assertRaisesRegex(ValueError,"QUOTA"):
                    cap.retain(self.root,[("OTHER","RAW",b"new")])
            (self.root/cap.ROOT/refs[0]["sha256"]).write_bytes(b"corrupted")
            with self.assertRaisesRegex(ValueError,"CORRUPT"):
                cap.retain(self.root,items)

    def test_raw_capture_limit(self):
        a=cap.Capture()
        with patch.object(cap,"MAX_SESSION",1):
            self.assertFalse(a.append("trace",0,1))
        self.assertTrue(a.limited)
        self.assertEqual(a.trace,b"")

    def test_partial_artifact_recovery(self):
        raw=b"original"; sha=c.w.sha(raw)
        folder=self.root/cap.ROOT; folder.mkdir(mode=0o700)
        ex._write_new(folder/(".pending-"+sha),raw[:3])
        with patch.object(cap.shutil,"disk_usage",return_value=type("D",(),{"free":10**11})()):
            cap.retain(self.root,[("OTHER","RAW",raw)])
        self.assertEqual((folder/sha).read_bytes(),raw)
        self.assertFalse((folder/(".pending-"+sha)).exists())

    def test_correlation_is_not_hit_or_useful_read(self):
        report=dict(events=[dict(kind="scheduler_read",result="OK",source="PRELOAD",returned_bytes=100)],
          observations=dict(samples=[dict(vfs_sample_ns=10,vfs=dict(ranges=[[0,10],[20,10]]))],
                foreground_context_reads=[dict(t_ns=20,offset_bytes=5,length_bytes=20)]))
        result=cap.correlate(report)
        self.assertEqual(result["loop_rows"][0]["prior_vfs_overlap_bytes"],10)
        self.assertEqual(result["scheduler_verified_bytes"],{"PRELOAD":100})
        for k in ("logical_read_bytes","rclone_remote_bytes","cache_hit_count","cache_miss_count"):
            self.assertIsNone(result[k])

    def test_safety_stop_is_aborted_sidecar_only(self):
        p,raw=vector()
        seed=ex.decode(raw,c.w.MAX_BYTES)["body"]
        b=c.from_report(p,KEY,seed["scenario"],0,seed["resources"])
        class Recorder:
            origin=0
        now=[0]; health=iter([dict(memory_used_bytes=10,memory_available_bytes=10**9,temperature_mc=40000,io_pressure_ppm=None),
                              dict(memory_used_bytes=20,memory_available_bytes=10**9,temperature_mc=85000,io_pressure_ppm=None)])
        session=c.Session(Recorder(),seed["scenario"],seed["resources"],"eth0",
               clock=lambda:now[0],cpu=lambda:(100,50),net=lambda _:(0,0),health=lambda:next(health))
        session.tick(force=True); now[0]=1000000000; session.tick(force=True); session.tick(force=True)
        session.enrich(b)
        self.assertEqual(b["outcome"]["abort_reason"],"THERMAL_PRESSURE")
        self.assertEqual(b["quality"]["capture_state"],"ABORTED")
        self.assertFalse(mgr.evaluate(b)["eligible"])
        c.make(p,b,KEY)

    def test_unknown_health_no_fake_zero(self):
        self.assertIsNone(cap.abort_reason({}))
        self.assertEqual(cap.abort_reason(dict(memory_available_bytes=0)),"MEMORY_PRESSURE")


if __name__=="__main__":
    unittest.main()
