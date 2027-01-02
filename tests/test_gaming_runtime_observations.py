"""B2 tests use synthetic tracefs/ss/VFS evidence, never actual devices."""
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import shutil
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from lib import gaming_runtime_observations as o
from lib import quiesce as q
import test_gaming_runtime_evidence as fixtures


class Observations(unittest.TestCase):
    def trace(self, body, n=1, written=1):
        return f"# entries-in-buffer/entries-written: {n}/{written}\n"+body
    def line(self, pid=42, device="7,3", offset=8191, length=2, ts="10.000001"):
        return f"game-{pid} [001] .... {ts}: block_bio_queue: {device} R {offset} + {length} [game]\n"

    def test_trace_crosses_block_and_final_range(self):
        raw = self.trace(self.line()+self.line(offset=16384,length=8,ts="10.000002"),2,2)
        reads=o.trace_reads(raw,"7:3",42,2*o.BLOCK+4096,10**10,11*10**9)
        self.assertEqual([(x["first_block"],x["last_block"]) for x in reads],[(0,1),(2,2)])
        self.assertEqual(reads[0]["offset_bytes"],8191*512)
        self.assertEqual(reads[1]["length_bytes"],4096)

    def test_reject_trace_loss_wrong_device_pid_time_geometry(self):
        bad=[self.trace(self.line(),1,2),self.trace(self.line(pid=99)),
             self.trace(self.line(device="7,4")),self.trace(self.line(ts="9.0")),
             self.trace(self.line(offset=16384,length=9)),self.trace(self.line(),2,2),
             self.trace("unparsed event\n")]
        for raw in bad:
            with self.subTest(raw=raw),self.assertRaises(ValueError):
                o.trace_reads(raw,"7:3",42,2*o.BLOCK+4096,10**10,11*10**9)

    def test_empty_trace_is_not_probe_failure(self):
        self.assertEqual(o.trace_reads(self.trace("",0,0),"7:3",42,o.BLOCK,0,10**10),[])

    def test_tcp_counters_only_owned_and_same_cookie(self):
        raw=('ESTAB 0 0 redacted redacted users:(("rclone",pid=12,fd=5)) ino:111 sk:ab\n'
             '    cubic bytes_sent:60 bytes_received:100\n'
             'ESTAB 0 0 redacted redacted users:(("rclone",pid=12,fd=6),("other",pid=13,fd=6)) ino:222 sk:cd\n'
             '    cubic bytes_sent:1 bytes_received:8\n'
             'ESTAB 0 0 redacted redacted users:(("rclone",pid=12,fd=7)) ino:333 sk:ef\n'
             '    cubic bytes_sent:10 bytes_received:12\n')
        p=o.parse_ss(raw,12,{111,222})
        self.assertEqual(p,{(111,"ab"):(100,60)})
        self.assertEqual(o.tcp_delta(p,{(111,"ab"):(120,65),(333,"ef"):(9,9)}),
            {"received_bytes":20,"sent_bytes":5,"matched_sockets":1,"unmatched_sockets":1})
        self.assertIsNone(o.tcp_delta(p,{(111,"xy"):(120,65)}))
        self.assertIsNone(o.tcp_delta(p,{(111,"ab"):(99,65)}))
        self.assertIsNone(o.tcp_delta(None,p))

    def test_vfs_ranges_and_partial_final_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); data=root/"vfs"/"crypt"/"image"; meta=root/"vfsMeta"/"crypt"/"image"
            data.parent.mkdir(parents=True); meta.parent.mkdir(parents=True)
            size=2*o.BLOCK+4096
            with data.open("wb") as f:f.truncate(size)
            row={"Size":size,"Dirty":False,"Fingerprint":str(size)+",1970-01-01 00:00:00 +0000 UTC",
                 "Rs":[{"Pos":0,"Size":o.BLOCK},{"Pos":2*o.BLOCK,"Size":4096}]}
            meta.write_text(json.dumps(row))
            def capture():return o.cache_ranges(root,"crypt","image",size,0)
            self.assertEqual(capture(),{"ranges":[[0,o.BLOCK],[2*o.BLOCK,4096]],
                 "covered_bytes":o.BLOCK+4096,"full_block_runs":[[0,1],[2,3]]})
            row["Rs"].append({"Pos":0,"Size":1});meta.write_text(json.dumps(row))
            self.assertIsNone(capture())
            row["Rs"].pop();row["Dirty"]=True;meta.write_text(json.dumps(row))
            self.assertIsNone(capture())
            self.assertIsNone(o.cache_ranges(root,"crypt","../image",size,0))

    def test_marker_bound_and_configurable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);state={"boot":"b","squashfs_digest":"d"}
            self.assertIsNone(o.marker(root,state))
            q.write_state(root,o.ENABLE,{"boot":"b","descriptor_sha256":"d"})
            self.assertEqual(o.marker(root,state),100000000)
            q.write_state(root,o.ENABLE,{"boot":"b","descriptor_sha256":"d","reference_link_bps":100000000})
            self.assertEqual(o.marker(root,state),100000000)
            q.write_state(root,o.ENABLE,{"boot":"b","descriptor_sha256":"d","reference_link_bps":45000000})
            self.assertEqual(o.marker(root,state),45000000)
            self.assertIsNone(o.marker(root,dict(state,boot="other")))

    def test_collector_brackets_identity_and_keeps_unknown_fields(self):
        t=fixtures.Evidence();t.setUp();self.addCleanup(t.doCleanups)
        rec=t.recorder()
        now=[10**10];identity=["7:3",42,"start","invocation"]
        class Window:
            def __init__(self,*args,**kw):self.start=now[0];self.end=None
            def take(self):
                self.end=now[0]
                return [{"mono_ns":self.start+100,"offset_bytes":0,"length_bytes":512,"first_block":0,"last_block":0}]
            def close(self):pass
        with patch.object(o,"TraceWindow",Window):
            c=o.Collector(rec,100000000,lambda:None,lambda:{(1,"a"):(now[0],0)},
                          lambda:tuple(identity),clock=lambda:now[0])
            c.tick(True,force=True)
            now[0]+=o.INTERVAL_NS
            c.tick(True)
            self.assertEqual(len(c.result["foreground_context_reads"]),1)
            self.assertEqual(len(c.result["trace_windows"]),1)
            self.assertEqual(c.result["samples"][1]["tcp_delta"]["received_bytes"],o.INTERVAL_NS)
            identity[2]="reused"
            now[0]+=o.INTERVAL_NS
            c.tick(True)
            self.assertEqual(c.result["discarded_trace_windows"],1)
            c.close()
            self.assertIsNone(c.window)
            self.assertFalse(rec.report["coverage"]["foreground_reads"])
            self.assertIsNone(rec.report["measurements"]["remote_transfer_bytes"])
            self.assertFalse(rec.report["validated"])

    def test_tail_requires_exit_proof_and_never_accepts_lost_data(self):
        for proven in (True, False):
            with self.subTest(proven=proven):
                t=fixtures.Evidence();t.setUp();self.addCleanup(t.doCleanups)
                rec=t.recorder()
                identity=[("7:3",42,"s","i")]; now=[10**10]
                with patch.object(o,"TraceWindow") as window:
                    c=o.Collector(rec,100000000,lambda:None,lambda:None,
                        lambda:identity[0],clock=lambda:now[0],tail_proof=lambda _:proven)
                    c.tick(True,force=True)
                    identity[0]=None; now[0]+=o.INTERVAL_NS
                    c.tick(True)
                    self.assertEqual(c.result["discarded_trace_windows"],1)
                    self.assertEqual(c.result.get("unverified_tail_windows",0),int(proven))
                    self.assertEqual(c.failure_reason,None if proven else "IDENTITY_MISMATCH")
                    window.return_value.take.assert_not_called()
                    self.assertEqual(c.result["foreground_context_reads"],[])
    def test_real_overflow_not_reclassified_as_exit(self):
        t=fixtures.Evidence();t.setUp();self.addCleanup(t.doCleanups)
        rec=t.recorder(); now=[10**10]
        with patch.object(o,"TraceWindow") as window:
            c=o.Collector(rec,100000000,lambda:None,lambda:None,
                lambda:("7:3",42,"s","i"),clock=lambda:now[0],tail_proof=lambda _:True)
            c.tick(True,force=True)
            window.return_value.take.side_effect=ValueError("TRACE_OVERFLOW")
            now[0]+=o.INTERVAL_NS
            c.tick(True)
            self.assertEqual(c.failure_reason,"TRACE_OVERFLOW")
            self.assertEqual(c.result.get("unverified_tail_windows",0),0)
        with self.assertRaisesRegex(ValueError,"TRACE_OVERFLOW"):
            o.trace_reads(self.trace(self.line(),1,2),"7:3",42,2*o.BLOCK,10**10,11*10**9)

    def test_collector_proof_failure_and_sample_limit(self):
        t=fixtures.Evidence();t.setUp();self.addCleanup(t.doCleanups)
        rec=t.recorder()
        def bad():raise OSError("unavailable")
        c=o.Collector(rec,100000000,bad,bad,bad)
        with patch.object(o,"MAX_SAMPLES",1),patch.object(o,"TraceWindow") as trace:
            c.tick(True,force=True);c.tick(True,force=True)
            self.assertTrue(c.result["sample_limit_reached"])
            self.assertIsNone(c.result["samples"][0]["vfs"])
            self.assertIsNone(c.result["samples"][0]["tcp_delta"])
            trace.assert_not_called()

    def test_trace_instance_writes_only_own_controls(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/"instances").mkdir()
            (root/"tracing_on").write_text("1")
            original_mkdir, original_write, original_rmdir=Path.mkdir,Path.write_text,Path.rmdir
            writes=[]
            def mkdir(path,*a,**kw):
                original_mkdir(path,*a,**kw)
                if path.name.startswith("mqe-o12-"):
                    (path/"events/block/block_bio_queue").mkdir(parents=True)
                    original_write(path/"events/enable","0")
            def write(path,value,*a,**kw):
                writes.append(path)
                if path.name=="trace_clock":
                    value="[mono]"
                return original_write(path,value,*a,**kw)
            def rmdir(path):
                if path.name.startswith("mqe-o12-"):
                    shutil.rmtree(path)
                else:
                    original_rmdir(path)
            now=[10**10]
            with patch.object(Path,"mkdir",mkdir),patch.object(Path,"write_text",write),patch.object(Path,"rmdir",rmdir):
                w=o.TraceWindow("7:3",42,2*o.BLOCK,roots=(root,),clock=lambda:now[0])
                owned=w.path
                self.assertEqual((owned/"events/block/block_bio_queue/filter").read_text(),
                                 "dev == 7340035 && common_pid == 42")
                original_write(owned/"trace",self.trace(self.line()))
                now[0]+=10**9
                self.assertEqual(len(w.take()),1)
                w.close()
                self.assertFalse(owned.exists())
                self.assertTrue(all(owned in p.parents for p in writes))
            self.assertEqual((root/"tracing_on").read_text(),"1")

    def test_trace_setup_failure_does_not_raise_to_runtime(self):
        t=fixtures.Evidence();t.setUp();self.addCleanup(t.doCleanups)
        c=o.Collector(t.recorder(),100000000,lambda:None,lambda:None,lambda:("7:3",42,"s","i"))
        with patch.object(o,"TraceWindow",side_effect=o.TraceCleanupError("cleanup")):
            c.tick(True,force=True)
        self.assertTrue(c.result["trace_unavailable"])
        self.assertTrue(c.result["trace_cleanup_failed"])


if __name__=="__main__":unittest.main()
