"""Cloud A3 ZIP fixture tests, entirely isolated from Ubuntu state."""
from contextlib import closing
import copy
import hashlib
import hmac
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from lib import gaming_runtime_evidence_export as ex
from lib import gaming_runtime_evidence_delivery as delivery
import gaming_manager_port_evidence as pe
import gaming_manager_port_calibration as cal
import gaming_manager_evidence_receive as recv
from test_gm_r07_port_evidence_release import Setup, KEY, NG, NE

FIXTURE_PIN="0d0e912cf2eb5bc42c5e0139fdf9122c1723fed7f6ba22f26317ea00a8ff556c"
SECRET=bytes(range(32))


def archive():
    return zipfile.ZipFile(os.environ["GM_E6_FIXTURES"])


def vector(name="COMPLETE_NG"):
    with archive() as z:
        return tuple(z.read("fixtures/"+name+"."+k+".json") for k in ("parent","extension"))


def encode(body):
    return ex.canonical(dict(body=body,mac=cal.mac(cal.DOMAIN,body,SECRET)))


class Vectors(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder=Path(temp.name)
        self.keys=pe.credentials_map([KEY])
        self.pins=[]
        for name in ("COMPLETE_NG","COMPLETE_NE"):
            _,body=ex.verify(vector(name)[0],KEY)
            self.pins.append(dict(producer_id=KEY["producer_id"],identity=pe.binding(body["report"])))

    def put(self, raw):
        return cal.import_sidecar(self.folder,raw,self.keys,self.pins,receiver_id="lab")

    def snapshot(self):
        with closing(sqlite3.connect(self.folder/pe.DB)) as db:
            return tuple(db.iterdump())

    def seed(self,p):
        return pe.import_report(self.folder,p,self.keys,self.pins)

    def test_exact_cloud_vectors(self):
        with archive() as z:
            self.assertIsNone(z.testzip())
            manifest=z.read("fixture_manifest.json")
            self.assertEqual(cal.sha(manifest),FIXTURE_PIN)
            for line in z.read("SHA256SUMS").decode().splitlines():
                digest,name=line.split("  ")
                self.assertEqual(cal.sha(z.read(name)),digest)
            legacy=z.read("fixtures/LEGACY_O12_O13.json")
            ack=recv.receive(legacy,self.folder,self.keys,self.pins,"lab")
            delivery.verify_receipt(ack,legacy,KEY,"lab")
            for case in json.loads(manifest)["cases"]:
                with self.subTest(case=case["case"]):
                    p,raw=vector(case["case"])
                    self.assertEqual(cal.sha(p),case["parent_sha256"])
                    self.assertEqual(cal.sha(raw),case["extension_sha256"])
                    self.assertEqual(len(raw),case["extension_bytes"])
                    self.seed(p)
                    before=self.snapshot()
                    if case["expected"]=="REJECT":
                        with self.assertRaises(ValueError): self.put(raw)
                        self.assertEqual(before,self.snapshot())
                    else:
                        receipt=self.put(raw)
                        self.assertEqual(self.put(raw),receipt)
                        self.assertEqual(json.loads(receipt)["body"]["schema"],"port-calibration-receipt/1")
                        a=json.loads(receipt)
                        self.assertEqual(a["mac"],hmac.new(SECRET,b"masqelec-port-calibration-receipt-v1\0"+ex.canonical(a["body"]),hashlib.sha256).hexdigest())
                        self.assertEqual(cal.verify_ack(receipt,"lab",raw,p,self.keys,self.pins),a["body"])
                        with self.assertRaises(ValueError): cal.verify_ack(receipt,"other",raw,p,self.keys,self.pins)
                        self.assertFalse(cal.evaluate(json.loads(raw)["body"])["eligible"])
                        if case["expected"]=="EXACT_DUPLICATE": self.assertEqual(before,self.snapshot())
            with pe.ledger(self.folder) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM calibration_sidecars").fetchone()[0],7)
            self.assertEqual(recv.receive(legacy,self.folder,self.keys,self.pins,"lab"),ack)

    def test_missing_parent_bad_pin_and_conflict(self):
        p,raw=vector()
        with self.assertRaises(ValueError): self.put(raw)
        self.assertFalse((self.folder/pe.DB).exists())
        self.seed(p)
        with self.assertRaises(ValueError): cal.import_sidecar(self.folder,raw,self.keys,[],receiver_id="lab")
        self.put(raw); before=self.snapshot()
        b=json.loads(raw)["body"]; b["scenario"]["replicate"]=2
        with self.assertRaisesRegex(ValueError,"CONFLICT"): self.put(encode(b))
        with self.assertRaises(ValueError): cal.import_sidecar(self.folder,raw,self.keys,self.pins,receiver_id="other")
        self.assertEqual(before,self.snapshot())

    def test_semantic_negatives(self):
        p,raw=vector(); self.seed(p)
        base=json.loads(raw)["body"]; before=self.snapshot()
        mutations=[
            lambda b:b.update(extra=1),lambda b:b["scenario"].update(replicate=True),
            lambda b:b["clock"].update(duration_ns=1.0),lambda b:b["clock"].update(duration_ns=1),
            lambda b:b["metrics"][0].update(value=None),lambda b:b["metrics"][0].update(source="LOOP"),
            lambda b:b["metrics"][0].update(classification="ESTIMATED"),
            lambda b:b["metrics"].append(copy.deepcopy(b["metrics"][0])),
            lambda b:b["windows"]["series"][0]["cells"].__setitem__(0,[0,0]),
            lambda b:b["windows"]["series"][0].update(first_index=9),
            lambda b:b["windows"]["block_demand"]["rows"].append([0,0,1]),
            lambda b:b["windows"]["block_demand"]["rows"].__setitem__(0,[0,99,1]),
            lambda b:b["quality"].update(trace_lost_events=1),
            lambda b:b["outcome"].update(validated=True),
            lambda b:b["scenario"].update(cache_basis=None),
            lambda b:b["resources"].update(cpu_cores=0),
            lambda b:b["artifacts"][0].update(size_bytes=134217729),
            lambda b:b["identity"].update(parent_envelope_sha256="0"*64)]
        for mutate in mutations:
            b=copy.deepcopy(base); mutate(b)
            with self.subTest(mutation=mutate),self.assertRaises(ValueError): self.put(encode(b))
        for bad in (raw+b" ",raw.replace(b'"schema":',b'"schema":"x","schema":',1)):
            with self.assertRaises(ValueError): self.put(bad)
        self.assertEqual(before,self.snapshot())

    def test_artifact_pending_and_integrity(self):
        _,raw=vector(); body=json.loads(raw)["body"]; ref=body["artifacts"][0]
        self.assertEqual(cal.evaluate(body)["artifacts"][0]["availability"],"PENDING")
        with archive() as z: artifact=z.read("fixtures/raw_fixture.bin")
        self.assertTrue(cal.verify_artifact(ref,artifact))
        for bad in (artifact+b"x",b"x"*len(artifact)):
            with self.assertRaises(ValueError): cal.verify_artifact(ref,bad)

    def test_quota_crash_and_retry(self):
        p,raw=vector(); self.seed(p); before=self.snapshot()
        with patch.object(pe,"MAX_RECORDS",0),self.assertRaisesRegex(ValueError,"QUOTA"): self.put(raw)
        self.assertEqual(before,self.snapshot())
        ack=self.put(raw); before=self.snapshot()
        code="""import os,sys
from pathlib import Path
import gaming_manager_port_evidence as pe
with pe.ledger(Path(sys.argv[1])) as db:
    db.execute("DELETE FROM calibration_sidecars")
    os._exit(73)
"""
        self.assertEqual(subprocess.run([sys.executable,"-c",code,str(self.folder)]).returncode,73)
        self.assertEqual(self.put(raw),ack); self.assertEqual(before,self.snapshot())
        self.assertEqual(len(cal.verified_sidecars(self.folder,self.keys,self.pins,receiver_id="lab")),1)

    def test_tampered_stored_ack(self):
        p,raw=vector(); self.seed(p); self.put(raw)
        with pe.ledger(self.folder) as db: db.execute("UPDATE calibration_sidecars SET ack=?",(b"{}",))
        with self.assertRaises(ValueError): cal.verified_sidecars(self.folder,self.keys,self.pins,receiver_id="lab")
        with self.assertRaises(ValueError): self.put(raw)


class Optimizer(Setup):
    def side(self,target,cache,mode,i, *, overhead=0, budget=10**10):
        r=self.report(target=target,reservation=f"{cache}-{mode}-{i}-{target}")
        r["duration_ns"]=1000000000
        _,p=ex.make(r,KEY); self.import_raw(p)
        parent=json.loads(p)["body"]
        b=json.loads(vector()[1])["body"]
        b["identity"]=dict(producer_id=KEY["producer_id"],key_id=KEY["key_id"],
            parent_evidence_id=parent["evidence_id"],parent_report_sha256=parent["report_sha256"],
            parent_envelope_sha256=cal.sha(p),target=target)
        b["scenario"].update(cache_state=cache,cache_basis=cache,mode=mode,replicate=i)
        b["resources"].update(memory_budget_bytes=10**9,cache_budget_bytes=budget,minimum_free_bytes=4*1024**3)
        metrics=dict(logical_read_bytes=4096,rclone_remote_bytes=5000000,remote_read_bps=5000000,cpu_mpercent=10000+overhead,
            startup_latency_us=100000,memory_used_bytes=100000,temperature_mc=40000,io_pressure_ppm=0,
            multimedia_stall_count=0,tvheadend_error_count=0,save_integrity_failures=0)
        b["metrics"]=[dict(id=k,source=cal.METRICS[k][0],scope=cal.METRICS[k][1],
            classification="OBSERVED",value=v,coverage_ns=10**9,confidence_ppm=1000000,method=None)
            for k,v in sorted(metrics.items())]
        b["windows"]["block_demand"]["rows"]=[[0,6,4096]]
        cal.import_sidecar(self.folder,encode(b),self.keys,self.pins,receiver_id="lab")

    def review(self):
        return cal.optimize(self.folder,self.port,self.base,self.context,self.keys,self.pins,receiver_id="lab")

    def test_deterministic_ng_only_draft(self):
        self.side(NG,"COLD","INSTRUMENTED",1)
        self.assertEqual(self.review()["changed_targets"],[])
        for cache in ("COLD","WARM"):
            for mode in ("BASELINE","INSTRUMENTED"):
                for i in range(1,4):
                    if (cache,mode,i)!=("COLD","INSTRUMENTED",1): self.side(NG,cache,mode,i)
        a=self.review(); self.assertEqual(a,self.review())
        self.assertEqual(a["changed_targets"],[NG])
        self.assertEqual(a["targets"][NE]["state"],"CONSERVATIVE_FALLBACK")
        self.assertEqual(a["descriptor_draft"]["profiles"][NE],self.base["profiles"][NE])
        self.assertEqual(a["descriptor_draft"]["image"],self.base["image"])
        self.assertEqual(a["descriptor_draft"]["profile_revision"],self.base["profile_revision"]+1)
        self.assertFalse(a["validated"]); self.assertFalse(a["eligible_for_signing"])

    def test_ne_independent_and_overhead_hold(self):
        for cache in ("COLD","WARM"):
            for mode in ("BASELINE","INSTRUMENTED"):
                for i in range(1,4):
                    self.side(NE,cache,mode,i)
                    self.side(NG,cache,mode,i,overhead=3001 if mode=="INSTRUMENTED" else 0)
        a=self.review()
        self.assertEqual(a["changed_targets"],[NE])
        self.assertEqual(a["targets"][NG]["state"],"CONSERVATIVE_FALLBACK")
        self.assertEqual(a["descriptor_draft"]["profiles"][NG],self.base["profiles"][NG])

    def test_inadequate_storage_recommends_local(self):
        for cache in ("COLD","WARM"):
            for mode in ("BASELINE","INSTRUMENTED"):
                for i in range(1,4): self.side(NG,cache,mode,i,budget=1)
        a=self.review()
        self.assertEqual(a["changed_targets"],[])
        self.assertEqual(a["targets"][NG]["recommendation"],"LOCAL_OR_USB")
        self.assertEqual(a["targets"][NG]["storage"]["status"],"INSUFFICIENT")
