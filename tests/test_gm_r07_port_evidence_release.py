"""P5/P6/P7 synthetic HMAC only; no signing or real catalogue writes."""
import copy
import json
import os
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from lib import gaming_runtime_evidence_export as ex
from lib import gaming_squashfs_manifest as sq
from lib import gaming_squashfs_verity as dv
from lib import native_port_manifest as native
import gaming_manager_port_evidence as pe
import gaming_manager_port_release as pr
import gaming_manager_port_profiler as pf
from test_gm_r07_port_profiler import synthetic

KEY={"producer_id":"fixture-master","key_id":"fixture-key-v1","key_hex":bytes(range(32)).hex()}
NG="Amlogic-ng.arm"
NE="Amlogic-ne.aarch64"
RAW=(Path(__file__).parent/"fixtures/gaming_runtime_evidence_export_v1.json").read_bytes()


class Setup(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder=Path(temp.name)
        self.keys=pe.credentials_map([KEY])
        self.port,report,mapping=synthetic()
        draft=pf.generate(self.port,report,mapping)
        self.base=draft["descriptor_draft"]
        self.base["profiles"]={t:copy.deepcopy(draft["experiments"][t]["profile"]) for t in (NG,NE)}
        self.context={"generation":"a"*64,"manifest_digest":"b"*64,"descriptor_sha256":"c"*64,
                      "game_id":"gc-"+"a"*32,"catalog_parent":"1"*40}
        self.bindings=pr.identities(self.port,self.base,self.context)
        self.pins=[{"producer_id":KEY["producer_id"],"identity":i} for i in self.bindings.values()]

    def report(self, target=NG, blocks=(6,3), reservation="run1"):
        r=copy.deepcopy(json.loads(RAW)["body"]["report"])
        r.update(producer="R01-O12-B2",duration_ns=100)
        r["identity"]=dict(self.bindings[target],boot="boot",reservation=reservation)
        cfg=self.base["profiles"][target]
        r["configuration"].update(strategy=cfg["strategy"],preload_bytes=cfg["preload_bytes"],
            signed_background_bytes_s=cfg["background_bytes_s"],effective_background_cap_bytes_s=cfg["background_bytes_s"],
            adaptive=cfg["adaptive"])
        r["observations"]={"reference_link_bps":100000000,"samples":[],
            "foreground_context_reads":[{"t_ns":60+i,"offset_bytes":b*sq.BLOCK,"length_bytes":4096,
                "first_block":b,"last_block":b} for i,b in enumerate(blocks)],
            "trace_windows":[{"start_ns":60,"end_ns":90,"reads":len(blocks)}],
            "discarded_trace_windows":0,"trace_unavailable":False,"trace_cleanup_failed":False,
            "sample_limit_reached":False,"vfs_range_limit_reached":False}
        return r

    def import_raw(self,raw):
        return pe.import_report(self.folder,raw,self.keys,self.pins)

    def put(self,report):
        return self.import_raw(ex.make(report,KEY)[1])

    def prepare(self):
        return pr.prepare(self.folder,self.port,self.base,self.context,self.keys,self.pins)


class P5(Setup):
    def test_shared_fixture(self):
        _,body=ex.verify(RAW,KEY)
        pins=[{"producer_id":KEY["producer_id"],"identity":pe.binding(body["report"])}]
        self.assertEqual(pe.import_report(self.folder,RAW,self.keys,pins)["status"],"IMPORTED")
        self.assertEqual(pe.import_report(self.folder,RAW,self.keys,pins)["status"],"EXISTS")

    def test_persistence_idempotence_and_conflict(self):
        r=self.report()
        one=self.put(r)
        self.assertEqual(self.put(r)["status"],"EXISTS")
        r["duration_ns"]+=1
        with self.assertRaisesRegex(ValueError,"ID_CONFLICT"): self.put(r)
        with pe.ledger(self.folder) as db:
            records=list(pe.verified_reports(db,self.keys,self.pins))
            self.assertEqual(len(records),1)
            self.assertEqual(records[0]["evidence_id"],one["evidence_id"])
        self.assertEqual((self.folder/pe.DB).stat().st_mode & 0o777,0o600)

    def test_wrong_identity_mac_geometry_and_unknown_key(self):
        for field in ("generation","descriptor_sha256","game_id","manifest_digest","image_sha256","port_digest",
                      "resource_revision","verity_root_hash","profile_revision","engine","port_id","variant"):
            with self.subTest(field=field):
                r=self.report()
                value=r["identity"][field]
                r["identity"][field]=dict(value,sha256="9"*64) if isinstance(value,dict) else (
                    value+1 if isinstance(value,int) else ("gc-"+"9"*32 if field=="game_id" else "9"*64 if len(value)==64 else "wrong"))
                with self.assertRaises(ValueError): self.put(r)
        _,raw=ex.make(self.report(),KEY)
        env=json.loads(raw);env["mac"]="0"*64
        with self.assertRaises(ValueError): self.import_raw(ex.canonical(env))
        wrong=dict(KEY,key_id="unknown")
        with self.assertRaisesRegex(ValueError,"UNKNOWN_PRODUCER"): self.import_raw(ex.make(self.report(),wrong)[1])
        r=self.report();r["observations"]["foreground_context_reads"][0]["last_block"]=7
        with self.assertRaises(ValueError):self.put(r)

    def test_duplicate_across_producers(self):
        r=self.report()
        self.put(r)
        k=dict(KEY,producer_id="other",key_id="other",key_hex=bytes(range(1,33)).hex())
        keys=pe.credentials_map([KEY,k])
        pins=self.pins+[{"producer_id":"other","identity":self.bindings[NG]}]
        with self.assertRaisesRegex(ValueError,"DUPLICATE_REPORT"):
            pe.import_report(self.folder,ex.make(r,k)[1],keys,pins)

    def test_rollback_and_corruption(self):
        _,raw=ex.make(self.report(),KEY)
        with self.assertRaises(RuntimeError):
            with pe.ledger(self.folder) as db:
                db.execute("INSERT INTO evidence VALUES (?,?,?)",("x","y",raw))
                raise RuntimeError("interrupted")
        self.assertEqual(self.import_raw(raw)["status"],"IMPORTED")
        with pe.ledger(self.folder) as db:
            db.execute("UPDATE evidence SET raw=?",(b"{}",))
        with self.assertRaises((ValueError,KeyError)):self.prepare()

    def test_process_death_rolls_back(self):
        # A committed record survives a killed transaction on the same ledger.
        self.put(self.report())
        code="""import os,sys
from pathlib import Path
import gaming_manager_port_evidence as pe
with pe.ledger(Path(sys.argv[1])) as db:
    db.execute("DELETE FROM evidence")
    os._exit(73)
"""
        result=subprocess.run([sys.executable,"-c",code,str(self.folder)],check=False)
        self.assertEqual(result.returncode,73)
        self.assertEqual(self.put(self.report())["status"],"EXISTS")
        with pe.ledger(self.folder) as db:
            self.assertEqual(len(list(pe.verified_reports(db,self.keys,self.pins))),1)

    def test_symlink_and_quota(self):
        other=self.folder/"other";other.touch(mode=0o600)
        (self.folder/pe.DB).symlink_to(other)
        with self.assertRaises(ValueError):self.put(self.report())
        (self.folder/pe.DB).unlink()
        with patch.object(pe,"MAX_RECORDS",0):
            with self.assertRaisesRegex(ValueError,"QUOTA"):self.put(self.report())


class P6(Setup):
    def test_target_isolation_and_repeatable_optimization(self):
        self.put(self.report())
        self.put(self.report(blocks=(3,6),reservation="run2"))
        self.put(self.report(NE,(1,6),"run3"))
        a=self.prepare()
        self.assertEqual(a,self.prepare())
        candidate=a["descriptor_draft"]
        self.assertEqual(a["changed_targets"],[NE,NG])
        self.assertEqual(candidate["profiles"][NG]["background_priority_blocks"],[3,6,4,5])
        self.assertEqual(candidate["profiles"][NE]["background_priority_blocks"],[1,6,4,5])
        self.assertEqual(candidate["profile_revision"],self.base["profile_revision"]+1)
        for t in (NG,NE):
            self.assertEqual(dv.plan(candidate["image"]["bytes"],candidate["profiles"][t])[0],
                             dv.plan(self.base["image"]["bytes"],self.base["profiles"][t])[0])
            self.assertFalse(candidate["profiles"][t]["validated"])

    def test_no_evidence_or_low_quality_does_not_change_profile(self):
        self.assertEqual(self.prepare()["descriptor_draft"],self.base)
        r=self.report();r["dropped_events"]=1
        self.put(r)
        r=self.report(reservation="run2");r["configuration"]["preload_bytes"]=4096
        self.put(r)
        a=self.prepare()
        self.assertEqual(a["descriptor_draft"],self.base)
        self.assertEqual(len(a["targets"][NG]["diagnostic_only"]),2)

    def test_full_never_promoted(self):
        self.base["profiles"][NG]=pf.full(self.base["image"]["bytes"])
        self.bindings=pr.identities(self.port,self.base,self.context)
        self.put(self.report())
        self.assertEqual(self.prepare()["descriptor_draft"],self.base)

    def test_other_image_evidence_cannot_optimize_new_context(self):
        self.put(self.report())
        self.context["descriptor_sha256"]="9"*64
        self.assertEqual(self.prepare()["descriptor_draft"],self.base)


class P7(Setup):
    def test_verified_catalog_and_descriptor_fences(self):
        import gaming_ubuntu_stage as stage
        from lib import gaming_native_catalog as nc, gaming_catalog as c, gaming_native_navigation as nn
        raw=b"synthetic descriptor bytes";native_raw=b"synthetic native bytes"
        path=self.folder/"descriptor";path.write_bytes(raw);path.chmod(0o600)
        self.context.update(descriptor_sha256=native.sha(raw),manifest_digest=native.sha(native_raw))
        manifest={"library":"synthetic","generation":self.context["generation"]}
        gid=nn.game_id(manifest["library"],self.port["port_id"],self.port["variant"])
        self.context["game_id"]=gid
        index={"games":{gid:{"format":"native","resource_revision":self.port["revision"]}}}
        with patch.object(stage,"GitBaseline"), patch.object(stage,"validate_baseline",return_value=(manifest,index,{})), \
                patch.object(nc,"object_path",return_value="native"),patch.object(c,"fetch",return_value=native_raw), \
                patch.object(nc,"authenticate",return_value={"port":self.port}), \
                patch.object(sq,"authenticate",return_value=self.base) as verify:
            self.assertEqual(pr.verified_base(self.folder,self.context,path,b"public"),(self.port,self.base))
            verify.assert_called_once_with(raw,self.port,b"public")
            for key in ("generation","manifest_digest","descriptor_sha256","game_id"):
                bad=dict(self.context,**{key:"f"*64})
                with self.assertRaises(ValueError):pr.verified_base(self.folder,bad,path,b"public")

    def test_unsigned_incremental_and_preservation(self):
        self.put(self.report())
        a=self.prepare()
        self.assertEqual(a["changed_targets"],[NG])
        for k in ("image","verity","port_digest","schema"):
            self.assertEqual(a["descriptor_draft"][k],self.base[k])
        self.assertEqual(a["descriptor_draft"]["profiles"][NE],self.base["profiles"][NE])
        self.assertEqual(a["signature_message_sha256"],native.sha(sq.message(a["descriptor_draft"])))
        self.assertEqual(a["incremental"]["status"],"HOLD")
        self.assertEqual(a["incremental"]["expected_parent"],self.context["catalog_parent"])
        for flag in ("validated","eligible_for_signing","signed","published"):
            self.assertFalse(a[flag])
        for flag in ("image_upload","verity_upload","catalog_write"):
            self.assertFalse(a["incremental"][flag])
        self.assertEqual(self.prepare(),a)
        with pe.ledger(self.folder) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM drafts").fetchone()[0],1)
            db.execute("UPDATE drafts SET raw=? WHERE id=?",(b"{}",a["draft_id"]))
        with self.assertRaisesRegex(ValueError,"DRAFT_CORRUPT"):self.prepare()


if __name__=="__main__":
    unittest.main()
