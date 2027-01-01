"""Cloud producer -> actual Manager API, no device/network/live ledger."""
import copy
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from lib import gaming_port_calibration as cloud
from lib import gaming_port_calibration_delivery as sender
from lib import gaming_runtime_evidence_export as ex
from lib import gaming_runtime_evidence_delivery as d
import gaming_manager_port_calibration as cal
import gaming_manager_port_evidence as pe
import gaming_manager_evidence_receive as recv
from test_gm_r09_e6_a4 import vector
from test_gm_r07_port_evidence_release import KEY
import test_r01_o12_d_interop as interop
import test_gm_r07_port_evidence_release as fixture

class Producer(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.store=self.root/"store"; self.store.mkdir(mode=0o700)
        self.profile=self.root/"profile"; self.profile.mkdir(mode=0o700)
        self.keys=pe.credentials_map([KEY])
        self.receiver="lab"
        self.pins=[]
        for target in ("COMPLETE_NG","COMPLETE_NE"):
            _,body=ex.verify(vector(target)[0],KEY)
            self.pins.append(dict(producer_id=KEY["producer_id"],identity=pe.binding(body["report"])))
    def test_exact_fixtures_cloud_make_manager_ack(self):
        for name in ("COMPLETE_NG","COMPLETE_NE","PARTIAL_CAPTURE","ABORTED_CAPTURE",
                     "UNKNOWN_METRICS","COUNTER_RESET","TRACE_EVENT_LOSS"):
            p,raw=vector(name)
            body=ex.decode(raw,cloud.w.MAX_BYTES)["body"]
            eid,produced=cloud.make(p,body,KEY)
            self.assertEqual(raw,produced)
            legacy=recv.receive(p,self.store,self.keys,self.pins,self.receiver)
            d.verify_receipt(legacy,p,KEY,self.receiver)
            ack=recv.receive_calibration(produced,self.store,self.keys,self.pins,self.receiver)
            self.assertEqual(ack,recv.receive_calibration(produced,self.store,self.keys,self.pins,self.receiver))
            self.assertEqual(cloud.verify_receipt(ack,produced,p,KEY,self.receiver)["extension_id"],eid)
            with self.assertRaises(ValueError): cloud.verify_receipt(legacy,produced,p,KEY,self.receiver)
        with pe.ledger(self.store) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM calibration_sidecars").fetchone()[0],7)
    def test_durable_no_overwrite_recovery(self):
        p,raw=vector(); body=ex.decode(raw,cloud.w.MAX_BYTES)["body"]
        with patch.object(cloud.shutil,"disk_usage",return_value=type("D",(),{"free":10**11})()):
            eid,result=cloud.persist(self.profile,raw,p,KEY); self.assertEqual(result,"EXPORTED")
            self.assertEqual(cloud.persist(self.profile,raw,p,KEY),(eid,"EXISTS"))
            b=copy.deepcopy(body); b["scenario"]["replicate"]=2
            with self.assertRaisesRegex(ValueError,"CONFLICT"): cloud.persist(self.profile,cloud.make(p,b,KEY)[1],p,KEY)
            root=self.profile/cloud.OUTBOX
            parent=body["identity"]["parent_evidence_id"]
            path=root/("calibration-"+parent+".json"); pending=root/(".pending-"+parent+".json")
            path.unlink(); ex._write_new(pending,raw[:50])
            self.assertEqual(cloud.persist(self.profile,raw,p,KEY),(eid,"EXPORTED"))
            self.assertEqual(path.read_bytes(),raw); self.assertFalse(pending.exists())
    def test_partial_never_invents_logical_or_remote(self):
        p,raw=vector(); body=ex.decode(raw,cloud.w.MAX_BYTES)["body"]
        b=cloud.from_report(p,KEY,body["scenario"],100,body["resources"])
        values={v["id"]:v for v in b["metrics"]}
        for k in ("logical_read_bytes","rclone_remote_bytes","cache_hit_count","useful_read_bps"):
            self.assertIsNone(values[k]["value"])
        self.assertEqual(b["quality"]["capture_state"],"PARTIAL")
        self.assertFalse(cal.evaluate(b)["eligible"])
        _,produced=cloud.make(p,b,KEY)
        recv.receive(p,self.store,self.keys,self.pins,self.receiver)
        ack=recv.receive_calibration(produced,self.store,self.keys,self.pins,self.receiver)
        self.assertTrue(cloud.verify_receipt(ack,produced,p,KEY,self.receiver))
    def test_opt_in_single_use_and_committed_parent(self):
        from types import SimpleNamespace
        from lib import quiesce as q
        p,raw=vector(); _,parent=ex.verify(p,KEY)
        report=parent["report"]; ident=report["identity"]
        seed=ex.decode(raw,cloud.w.MAX_BYTES)["body"]; sc=copy.deepcopy(seed["scenario"]); sc["mode"]="BASELINE"
        key=dict(KEY,key_hex=bytes(range(1,33)).hex())
        owner=SimpleNamespace(root=self.root,profile=self.profile)
        state=dict(boot=ident["boot"],reservation=ident["reservation"],squashfs_digest=ident["descriptor_sha256"])
        rec=SimpleNamespace(report=report,origin=0,clock=lambda:report["duration_ns"])
        self.assertIsNone(cloud.start(owner,state,rec,None))
        q.write_state(self.profile,ex.KEY,key)
        q.write_state(self.root,ex.ENABLE,dict(boot=state["boot"],descriptor_sha256=state["squashfs_digest"],key_id=key["key_id"]))
        gate=dict(boot=state["boot"],descriptor_sha256=state["squashfs_digest"],nonce="a"*64,scenario=sc,resources=seed["resources"],interface="fixture0")
        ex._write_new(self.root/cloud.ENABLE,ex.canonical(gate))
        session=cloud.start(owner,state,rec,None)
        self.assertIsNotNone(session)
        self.assertIsNone(cloud.start(owner,state,rec,None))
        self.assertIsNone(cloud.finish(owner,state,session))
        with patch.object(cloud.shutil,"disk_usage",return_value=type("D",(),{"free":10**11})()):
            ex.Outbox(self.profile,key).put(report)
            self.assertEqual(cloud.finish(owner,state,session)[1],"EXPORTED")
    def test_device_samples_and_counter_reset(self):
        p,raw=vector(); seed=ex.decode(raw,cloud.w.MAX_BYTES)["body"]
        b=cloud.from_report(p,KEY,seed["scenario"],0,seed["resources"])
        class Recorder:
            origin=0
        now=[0]; cpu=iter([(100,50),(200,100)])
        net=iter([(10,20),(9,50)])
        session=cloud.Session(Recorder(),seed["scenario"],seed["resources"],"eth0",
               clock=lambda:now[0],cpu=lambda:next(cpu),net=lambda _:next(net),
               health=lambda:dict(memory_available_bytes=1024**3,temperature_mc=40000))
        session.tick(force=True); now[0]=1000000000; session.tick(force=True)
        session.enrich(b)
        m={r["id"]:r["value"] for r in b["metrics"]}
        self.assertEqual(m["cpu_mpercent"],50000)
        self.assertIsNone(m["interface_rx_bytes"])
        self.assertEqual(b["quality"]["counter_resets"],1)
        self.assertIn("COUNTER_RESET",b["quality"]["flags"])
        cloud.make(p,b,KEY)
    def test_one_shot_ack_persistence_and_no_resend(self):
        p,raw=vector()
        row=dict(host="192.168.1.114",source="192.168.1.102",interface="eth0",receiver_id="lab",
                 user="ubuntu",port=22,identity_file="/fixture/key",known_hosts="/fixture/known")
        ex._write_new(self.profile/sender.GATE,ex.canonical(row))
        recv.receive(p,self.store,self.keys,self.pins,self.receiver)
        def exchange(args,data,allowed):
            self.assertTrue(allowed())
            self.assertEqual(args[-1],sender.COMMAND)
            self.assertEqual(data,raw)
            return recv.receive_calibration(data,self.store,self.keys,self.pins,self.receiver)
        with patch.object(sender,"preflight",return_value=(row,KEY,p,raw)),patch.object(sender,"route",return_value=True):
            self.assertEqual(sender.deliver(self.profile,exchange=exchange),"DELIVERED")
            self.assertEqual(sender.deliver(self.profile,exchange=lambda *a,**k:self.fail("resend")),"EXISTS")
    def test_gate_absent_no_network(self):
        with patch.object(sender,"route") as route:
            with self.assertRaises(FileNotFoundError): sender.preflight(self.profile)
            route.assert_not_called()
    def test_receiver_default_off(self):
        from unittest.mock import patch
        with patch.dict(os.environ,{"SSH_ORIGINAL_COMMAND":recv.CALIBRATION_COMMAND}),patch("sys.argv",["recv","--store",str(self.store),"--credentials","/missing","--pins","/missing","--receiver-id","lab"]):
            self.assertEqual(recv.main(),1)
        self.assertFalse((self.store/pe.DB).exists())

class ActualRecorder(fixture.Setup):
    capture=interop.Interop.capture
    def test_collector_to_producer_and_manager(self):
        p=self.capture("e6_cloud",target="Amlogic-ng.arm")
        _,parent=ex.verify(p,KEY)
        # Test fixture clock is deliberately synthetic.
        sc=dict(scenario_id="test",replicate=1,mode="INSTRUMENTED",cache_state="UNKNOWN",cache_basis=None,
                workload_sha256="1"*64,coexistence_sha256="2"*64,reference_link_bps=100000000)
        res=dict(cpu_cores=4,memory_budget_bytes=None,cache_budget_bytes=None,minimum_free_bytes=None)
        body=cloud.from_report(p,KEY,sc,10**10,res)
        self.assertEqual(body["windows"]["block_demand"]["source"],"LOOP")
        values={r["id"]:r["value"] for r in body["metrics"]}
        self.assertGreater(values["loop_read_bytes"],0)
        self.assertIsNone(values["rclone_remote_bytes"])
        self.assertFalse(cal.evaluate(body)["eligible"])
        _,raw=cloud.make(p,body,KEY)
        recv.receive(p,self.folder,self.keys,self.pins,"lab")
        ack=recv.receive_calibration(raw,self.folder,self.keys,self.pins,"lab")
        self.assertTrue(cloud.verify_receipt(ack,raw,p,KEY,"lab"))
