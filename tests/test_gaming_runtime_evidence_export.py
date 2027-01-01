"""C: synthetic credentials and fixtures; no physical devices or networking."""
import copy
import hashlib
import hmac
import json
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from lib import gaming_runtime_evidence as ev, gaming_runtime_evidence_export as ex
from lib import gaming_runtime_observations as obs, quiesce as q
import test_gaming_runtime_evidence as fixtures


class Export(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.Evidence()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root = self.fixture.root
        self.profile = self.root/"profile"
        self.profile.mkdir(mode=0o700)
        self.owner = SimpleNamespace(root=self.root,profile=self.profile)
        self.key = {"producer_id":"fixture-master","key_id":"fixture-key-v1",
                    "key_hex":bytes(range(32)).hex()}  # public test vector, never a real key
        self.rec = self.fixture.recorder()
        self.rec.event("phase",phase="PRELOADING")
        self.rec.reader(lambda a,n:bytes(n),"INITIAL")(0,4096)
        self.rec.event("phase",phase="READY")
        self.assertTrue(self.rec.finish(self.root,"STOPPED"))
        self.report = copy.deepcopy(self.rec.report)

    def provision(self):
        q.write_state(self.profile,ex.KEY,self.key)
        q.write_state(self.root,ex.ENABLE,{"boot":self.fixture.state["boot"],
                        "descriptor_sha256":self.fixture.state["squashfs_digest"],
                        "key_id":self.key["key_id"]})

    def test_shared_fixture_and_schema(self):
        raw=(Path(__file__).parent/"fixtures/gaming_runtime_evidence_export_v1.json").read_bytes()
        eid,body=ex.verify(raw,self.key)
        self.assertEqual(body["report"]["hardware"]["model"],"synthetic")
        self.assertEqual(ex.make(body["report"],self.key),(eid,raw))

    def test_status_failure_does_not_relabel_committed_export(self):
        self.provision()
        with patch.object(q,"write_state",side_effect=OSError("status unavailable")):
            self.assertEqual(ex.export_if_enabled(self.owner,self.fixture.state,self.report),"EXPORTED")
        self.assertEqual(ex.export_if_enabled(self.owner,self.fixture.state,self.report),"EXISTS")

    def test_roundtrip_deterministic_and_no_key_in_export(self):
        eid, raw = ex.make(self.report,self.key)
        self.assertEqual((eid,raw),ex.make(self.report,self.key))
        got,body = ex.verify(raw,self.key)
        self.assertEqual(got,eid)
        self.assertEqual(body["report"],self.report)
        self.assertEqual(body["report_sha256"],hashlib.sha256(ex.canonical(self.report)).hexdigest())
        self.assertFalse(body["quality"]["validated"])
        self.assertFalse(body["quality"]["validation_eligible"])
        self.assertNotIn(self.key["key_hex"].encode(),raw)

    def test_wrong_key_tamper_and_recomputed_mac_cannot_change_quality(self):
        _,raw=ex.make(self.report,self.key)
        wrong=dict(self.key,key_hex=bytes(range(1,33)).hex())
        with self.assertRaises(ValueError):ex.verify(raw,wrong)
        envelope=json.loads(raw);envelope["body"]["report"]["outcome"]="RUNTIME_FAULT"
        with self.assertRaises(ValueError):ex.verify(ex.canonical(envelope),self.key)
        envelope=json.loads(raw);envelope["body"]["quality"]["validated"]=True
        envelope["mac"]=hmac.new(bytes.fromhex(self.key["key_hex"]),
                     ex.DOMAIN+ex.canonical(envelope["body"]),hashlib.sha256).hexdigest()
        with self.assertRaises(ValueError):ex.verify(ex.canonical(envelope),self.key)

    def test_reject_false_coverage_and_schema_extra(self):
        for mutate in (lambda r:r.update(validated=True),
                       lambda r:r["coverage"].update(remote_transfer_bytes=True),
                       lambda r:r.update(secret="should-not-export"),
                       lambda r:r["events"][1].update(offset_bytes=r["identity"]["image_bytes"]),
                       lambda r:r["events"][1].update(seq=4)):
            with self.subTest(mutate=mutate):
                report=copy.deepcopy(self.report);mutate(report)
                with self.assertRaises(ValueError):ex.make(report,self.key)

    def test_b2_nested_fixture_and_geometry(self):
        rec=self.fixture.recorder()
        collector=obs.Collector(rec,45000000,lambda:{"ranges":[[0,4096]],"covered_bytes":4096,
                                "full_block_runs":[]},lambda:None,lambda:None,clock=rec.clock)
        collector.tick(force=True)
        self.assertTrue(rec.finish(self.root,"STOPPED"))
        eid,raw=ex.make(rec.report,self.key)
        self.assertEqual(ex.verify(raw,self.key)[0],eid)
        self.assertEqual(ex.verify(raw,self.key)[1]["quality"]["reference_link_bps"],45000000)
        rec.report["observations"]["samples"][0]["vfs"]["covered_bytes"]=4097
        with self.assertRaises(ValueError):ex.make(rec.report,self.key)

    def test_installed_schema_same_as_manager(self):
        here=Path(__file__).resolve().parents[1]
        self.assertEqual((here/"gaming-runtime-evidence-1.schema.json").read_bytes(),
                         Path(ex.__file__).with_name("gaming_runtime_evidence_schema.json").read_bytes())

    def test_export_opt_in_and_pin(self):
        self.assertEqual(ex.export_if_enabled(self.owner,self.fixture.state,self.report),"DISABLED")
        self.assertFalse((self.profile/ex.OUTBOX).exists())
        self.provision()
        self.assertEqual(ex.export_if_enabled(self.owner,self.fixture.state,self.report),"EXPORTED")
        self.assertEqual(ex.export_if_enabled(self.owner,self.fixture.state,self.report),"EXISTS")
        files=list((self.profile/ex.OUTBOX).glob("evidence-*.json"))
        self.assertEqual(len(files),1)
        self.assertEqual(files[0].stat().st_mode & 0o777,0o600)
        self.assertEqual(ex.verify(files[0].read_bytes(),self.key)[1]["report"],self.report)
        q.write_state(self.root,ex.ENABLE,{"boot":"other","descriptor_sha256":self.fixture.state["squashfs_digest"],
                                         "key_id":self.key["key_id"]})
        self.assertEqual(ex.export_if_enabled(self.owner,self.fixture.state,self.report),"BLOCKED")

    def test_key_missing_wrong_permissions_or_symlink(self):
        self.provision()
        key=self.profile/ex.KEY
        key.chmod(0o644)
        self.assertEqual(ex.export_if_enabled(self.owner,self.fixture.state,self.report),"BLOCKED")
        key.unlink();key.symlink_to(self.root/ev.REPORT)
        self.assertEqual(ex.export_if_enabled(self.owner,self.fixture.state,self.report),"BLOCKED")
        key.unlink()
        self.assertEqual(ex.export_if_enabled(self.owner,self.fixture.state,self.report),"BLOCKED")
        self.assertFalse((self.profile/ex.OUTBOX).exists())

    def test_idempotent_conflict_on_changed_report_same_session(self):
        out=ex.Outbox(self.profile,self.key);eid,result=out.put(self.report)
        self.assertEqual(result,"EXPORTED")
        other=copy.deepcopy(self.report);other["outcome"]="RUNTIME_FAULT"
        self.assertEqual(ex.make(other,self.key)[0],eid)
        with self.assertRaisesRegex(ValueError,"SESSION_CONFLICT"):out.put(other)
        self.assertEqual(ex.verify((out.root/("evidence-"+eid+".json")).read_bytes(),self.key)[1]["report"],self.report)

    def test_recover_complete_pending_and_duplicate_hardlink(self):
        out=ex.Outbox(self.profile,self.key);eid,raw=ex.make(self.report,self.key)
        pending=out.root/(".pending-"+eid+".json")
        ex._write_new(pending,raw)
        self.assertEqual(out.recover(),{"recovered":1,"blocked":0})
        final=out.root/("evidence-"+eid+".json")
        self.assertEqual(final.read_bytes(),raw)
        os.link(final,pending)
        self.assertEqual(out.recover(),{"recovered":1,"blocked":0})
        self.assertFalse(pending.exists())
        self.assertEqual(out.put(self.report),(eid,"EXISTS"))

    def test_recover_truncated_exact_prefix_on_retry(self):
        out=ex.Outbox(self.profile,self.key);eid,raw=ex.make(self.report,self.key)
        pending=out.root/(".pending-"+eid+".json")
        ex._write_new(pending,raw[:123])
        self.assertEqual(out.recover(),{"recovered":0,"blocked":1})
        self.assertTrue(pending.exists())
        self.assertEqual(out.put(self.report),(eid,"EXPORTED"))
        self.assertFalse(pending.exists())

    def test_corrupt_pending_preserved_and_no_publication(self):
        out=ex.Outbox(self.profile,self.key);eid,_=ex.make(self.report,self.key)
        pending=out.root/(".pending-"+eid+".json")
        ex._write_new(pending,b"corrupt")
        self.assertEqual(out.recover(),{"recovered":0,"blocked":1})
        with self.assertRaisesRegex(ValueError,"PENDING_CONFLICT"):out.put(self.report)
        self.assertEqual(pending.read_bytes(),b"corrupt")
        self.assertFalse((out.root/("evidence-"+eid+".json")).exists())

    def test_interruption_after_staging_recovers(self):
        out=ex.Outbox(self.profile,self.key);eid,raw=ex.make(self.report,self.key)
        with patch.object(out,"publish",side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):out.put(self.report)
        self.assertFalse((out.root/("evidence-"+eid+".json")).exists())
        self.assertEqual(out.recover(),{"recovered":1,"blocked":0})
        self.assertEqual((out.root/("evidence-"+eid+".json")).read_bytes(),raw)

    def test_quota_no_eviction_and_unsafe_outbox(self):
        out=ex.Outbox(self.profile,self.key)
        with patch.object(ex,"MAX_TOTAL",1):
            with self.assertRaisesRegex(ValueError,"OUTBOX_FULL"):out.put(self.report)
        self.assertEqual(list(out.root.glob("evidence-*")),[])
        out.put(self.report)
        changed=copy.deepcopy(self.report);changed["identity"]["reservation"]="different"
        with patch.object(ex,"MAX_REPORTS",1):
            with self.assertRaisesRegex(ValueError,"OUTBOX_FULL"):out.put(changed)
        self.assertEqual(len(list(out.root.glob("evidence-*"))),1)
        out.root.chmod(0o755)
        with self.assertRaises(ValueError):ex.Outbox(self.profile,self.key)

    def test_retry_latest_requires_boot_reservation_and_pilot(self):
        self.provision()
        ident=self.report["identity"]
        q.write_state(self.root,"native-squashfs-pilot-v1",
            {k:ident[k] for k in ("boot","generation","manifest_digest","descriptor_sha256")})
        with self.assertRaises(ValueError):ex.retry_latest(self.owner,ident["boot"],"wrong")
        self.assertEqual(ex.retry_latest(self.owner,ident["boot"],ident["reservation"]),"EXPORTED")
        self.assertEqual(ex.retry_latest(self.owner,ident["boot"],ident["reservation"]),"EXISTS")

    def test_retry_scoped_pilot(self):
        self.provision()
        from lib import gaming_port_calibration_platform as platform
        ident=self.report["identity"]
        pin={k:ident[k] for k in ("boot",*platform.PIN_FIELDS)}
        q.write_state(self.root,"native-squashfs-pilot-v1",
                      dict(pin,schema=platform.PIN_SCHEMA,target=platform.TARGETS["NE"]))
        with self.assertRaisesRegex(ValueError,"SQUASHFS_TARGET"):
            ex.retry_latest(self.owner,ident["boot"],ident["reservation"])
        q.write_state(self.root,"native-squashfs-pilot-v1",
                      dict(pin,schema=platform.PIN_SCHEMA,target=ident["target"]))
        self.assertEqual(ex.retry_latest(self.owner,ident["boot"],ident["reservation"]),"EXPORTED")

    def test_lock_contention_and_no_gameplay_error(self):
        self.provision()
        out=ex.Outbox(self.profile,self.key)
        with out.lock():
            self.assertEqual(ex.export_if_enabled(self.owner,self.fixture.state,self.report),"BLOCKED")
        self.assertEqual(ex.export_if_enabled(self.owner,self.fixture.state,self.report),"EXPORTED")

    def test_duplicate_keys_noncanonical_and_wrong_target(self):
        _,raw=ex.make(self.report,self.key)
        with self.assertRaises(ValueError):ex.verify(raw+b"\n",self.key)
        with self.assertRaises(ValueError):ex.decode(b'{"x":1,"x":1}',100)
        changed=copy.deepcopy(self.report);changed["identity"]["target"]="wrong"
        with self.assertRaises(ValueError):ex.make(changed,self.key)


if __name__=="__main__":unittest.main()
