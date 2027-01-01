"""Actual recorder/collector -> authenticated disk outbox -> Manager ledger/draft.
Only kernel observations and the test catalog trust root are synthetic.
"""
import copy
from pathlib import Path
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from lib import gaming_runtime_evidence as ev, gaming_runtime_observations as obs
from lib import gaming_runtime_evidence_export as ex, quiesce as q
from lib import gaming_squashfs_manifest as sq, gaming_squashfs_verity as dv
from lib import native_port_manifest as native
from lib import gaming_navigation as nav, gaming_native_navigation as nn, gaming_native_catalog as nc
from lib import gaming_catalog as c
import gaming_manager_port_evidence as pe
import gaming_manager_port_release as pr
import test_gm_r07_port_evidence_release as fixture


class Interop(fixture.Setup):
    def capture(self, reservation, *, target=fixture.NG, reference=100000000,
                loss=False, warm=False, b2=True, corrupt_tail=False, stop_via_tick=False):
        root=self.folder/"cloud"
        profile=self.folder/"profile"
        for path in (root,profile):
            path.mkdir(mode=0o700,exist_ok=True)
        owner=SimpleNamespace(root=root,profile=profile)
        state={"boot":"boot","reservation":reservation,"generation":self.context["generation"],
               "squashfs_digest":self.context["descriptor_sha256"],"game":self.context["game_id"],
               "native":{"manifest_digest":self.context["manifest_digest"]}}
        pin={"boot":state["boot"],"descriptor_sha256":state["squashfs_digest"]}
        q.write_state(root,ev.ENABLE,pin)
        q.write_state(root,obs.ENABLE,dict(pin,reference_link_bps=reference))
        q.write_state(root,ex.ENABLE,dict(pin,key_id=fixture.KEY["key_id"]))
        q.write_state(profile,ex.KEY,fixture.KEY)
        now=[10**10]
        clock=lambda:now[0]
        with patch.object(ev,"Recorder",wraps=lambda *a,**kw: original(*a,clock=clock,**kw)):
            rec=ev.start(owner,state,self.base,self.port,target,warm)
        self.assertIsNotNone(rec)
        rec.event("phase",phase="PRELOADING")
        rec.reader(lambda off,n:bytes(n),"INITIAL")(0,4096)
        rec.event("phase",phase="READY")
        if b2:
            class Window:
                def __init__(self,device,pid,size,clock):
                    self.start=clock()
                    self.end=None
                    self.device,self.pid,self.size=device,pid,size
                def take(self):
                    self.end=clock()
                    # Real B2 parser, with synthetic kernel trace fixture.
                    ts=self.start//10**9
                    lines="".join(f"game-42 [001] .... {ts}.000001: block_bio_queue: 7,3 R {b*8192} + 8 [game]\n"
                                  for b in (6,3))
                    raw=f"# entries-in-buffer/entries-written: 2/{3 if loss and self.start>10**10 else 2}\n"+lines
                    return obs.trace_reads(raw,self.device,self.pid,self.size,self.start,self.end)
                def close(self): pass
            total=[0]
            def tcp():
                total[0]+=4096
                return {(1,"a"):(total[0],100)}
            with patch.object(obs,"TraceWindow",Window):
                coll=obs.Collector(rec,obs.marker(root,state),
                    lambda:{"ranges":[[0,4096]],"covered_bytes":4096,"full_block_runs":[]},
                    tcp,lambda:("7:3",42,"start","invocation"),clock=clock)
                coll.tick(running=True,force=True)
                now[0]+=obs.INTERVAL_NS
                coll.tick(running=True)
                if loss:
                    now[0]+=obs.INTERVAL_NS
                    coll.tick(running=True)
                # A normal stop does not attest or consume the trailing window.
                if stop_via_tick:
                    coll.tick(running=False,force=True)
                coll.close()
                coll.close()
            if corrupt_tail:
                rec.report["observations"]["unverified_tail_windows"]+=1
        self.assertTrue(rec.finish(root,"STOPPED"))
        if corrupt_tail:
            self.assertEqual(ex.export_if_enabled(owner,state,rec.report),"BLOCKED")
            return None
        self.assertEqual(ex.export_if_enabled(owner,state,rec.report),"EXPORTED")
        self.assertEqual(ex.export_if_enabled(owner,state,rec.report),"EXISTS")
        status=q.read_state(root,ex.STATUS)
        self.assertEqual(status["reservation"],reservation)
        raw=(profile/ex.OUTBOX/("evidence-"+status["evidence_id"]+".json")).read_bytes()
        # Copy only the committed canonical envelope, not the volatile report.
        inbox=self.folder/(reservation+".json")
        inbox.write_bytes(raw)
        inbox.chmod(0o600)
        return ex.private_read(inbox,ex.MAX_BYTES)

    def test_normal_tail_and_idempotent_optimization(self):
        raw=self.capture("good",reference=45000000)
        imported=self.import_raw(raw)
        self.assertEqual(imported["quality"]["flags"],pr.QUALITY_FLAGS+["UNVERIFIED_TRACE_TAIL"])
        self.assertEqual(imported["quality"]["reference_link_bps"],45000000)
        self.assertEqual(imported["quality"]["tcp_samples"],1)
        self.assertEqual(self.import_raw(raw)["status"],"EXISTS")
        _,env=ex.verify(raw,fixture.KEY)
        r=env["report"]
        self.assertEqual(r["configuration"]["reference_link_bps"],100000000)
        self.assertEqual(r["observations"]["discarded_trace_windows"],1)
        self.assertEqual(r["observations"]["unverified_tail_windows"],1)
        self.assertEqual([x["first_block"] for x in r["observations"]["foreground_context_reads"]],[6,3])
        self.assertFalse(any(r["coverage"][k] for k in ("foreground_reads","cache_hits_misses","remote_transfer_bytes","foreground_waits")))
        a=self.prepare()
        self.assertEqual(a,self.prepare())
        self.assertEqual(a["changed_targets"],[fixture.NG])
        candidate=a["descriptor_draft"]
        self.assertEqual(candidate["profiles"][fixture.NG]["background_priority_blocks"],[6,3,4,5])
        self.assertEqual(candidate["profiles"][fixture.NE],self.base["profiles"][fixture.NE])
        self.assertEqual(candidate["profile_revision"],self.base["profile_revision"]+1)
        for k in ("image","verity","port_digest","schema"):
            self.assertEqual(candidate[k],self.base[k])
        old,new=(dv.plan(body["image"]["bytes"],body["profiles"][fixture.NG]) for body in (self.base,candidate))
        self.assertEqual(old[0],new[0])
        self.assertEqual(set(old[1]),set(new[1]))
        self.assertFalse(any(a[k] for k in ("validated","eligible_for_signing","signed","published")))
        self.assertEqual(a["incremental"]["status"],"HOLD")

    def test_actual_loss_and_legacy_b_are_diagnostic(self):
        raw=self.capture("loss",loss=True)
        receipt=self.import_raw(raw)
        self.assertIn("DISCARDED_TRACE_WINDOWS",receipt["quality"]["flags"])
        self.assertIn("UNVERIFIED_TRACE_TAIL",receipt["quality"]["flags"])
        self.import_raw(self.capture("legacy",b2=False))
        self.assertEqual(self.prepare()["descriptor_draft"],self.base)
        self.assertIsNone(self.capture("bad-tail",corrupt_tail=True))
        # Historical B2 reports lacking the optional field never reinterpret lost data.
        _,body=ex.verify(raw,fixture.KEY)
        report=copy.deepcopy(body["report"])
        report["identity"]["reservation"]="old-b2"
        del report["observations"]["unverified_tail_windows"]
        receipt=self.put(report)
        self.assertIn("DISCARDED_TRACE_WINDOWS",receipt["quality"]["flags"])
        self.assertEqual(self.prepare()["descriptor_draft"],self.base)

    def test_wrong_pin_and_target_separation(self):
        raw=self.capture("ne",target=fixture.NE,warm=True,stop_via_tick=True)
        with self.assertRaisesRegex(ValueError,"UNTRUSTED_BINDING"):
            pe.import_report(self.folder,raw,self.keys,
                             [p for p in self.pins if p["identity"]["target"]==fixture.NG])
        self.import_raw(raw)
        result=self.prepare()
        self.assertEqual(result["changed_targets"],[fixture.NE])
        self.assertEqual(result["descriptor_draft"]["profiles"][fixture.NG],self.base["profiles"][fixture.NG])

    def test_real_signed_fixture_catalog_and_descriptor_readback(self):
        # Ephemeral test key only. Replace the production pin and the Galaxy-only
        # registry gate in this test process; real canonical/signature verification
        # and Git object readback remain in use. No real catalog or remote.
        repo=self.folder/"dist"
        repo.mkdir()
        def git(*args):
            return subprocess.check_output(["git","-C",str(repo),*args])
        git("init","-q")
        git("config","user.email","test@localhost")
        git("config","user.name","Test")
        keys=self.folder/"test-keys"
        keys.mkdir(mode=0o700)
        key=keys/"navigation-signing.pem"
        subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",str(key)],check=True)
        key.chmod(0o600)
        public=subprocess.check_output(["openssl","pkey","-in",str(key),"-pubout"])
        with patch.object(native,"KEY_SHA",native.sha(public)), patch.object(nav.r48,"KEY_SHA256",c.digest(public)), patch.object(native,"validate",native.validate_structure):
            gid=nn.game_id(nav.LIBRARY,self.port["port_id"],self.port["variant"])
            index={"schema":nav.VERSION,"library":nav.LIBRARY,"games":{gid:nn.row(self.port)}}
            payload=c.encode(index)
            m={"schema":nav.VERSION,"library":nav.LIBRARY,"revision":1,"bytes":len(payload),"generation":c.digest(payload)}
            resolver=nav.resolver_object(m,{})
            binding=nav.sign_binding(m,resolver,keys,public_key=public)
            native_raw=nc.sign(m,self.port,key,public)
            descriptor=sq.sign(self.base,self.port,key,public)
            for path,data in ((nav.MANIFEST,c.encode(m)),(nav.object_path(m),payload),
                              (nav.resolver_path(m),c.encode(resolver)),(nav.binding_path(m),c.encode(binding)),
                              (nc.object_path(m),native_raw)):
                file=repo/path
                file.parent.mkdir(parents=True,exist_ok=True)
                file.write_bytes(data)
            git("add",".")
            git("commit","-qm","isolated synthetic baseline")
            parent=git("rev-parse","HEAD").decode().strip()
            source=self.folder/"descriptor.json"
            source.write_bytes(descriptor)
            source.chmod(0o600)
            self.context={"catalog_parent":parent,"generation":m["generation"],"game_id":gid,
                          "manifest_digest":native.sha(native_raw),"descriptor_sha256":native.sha(descriptor)}
            port,base=pr.verified_base(repo,self.context,source,public)
            self.assertEqual((port,base),(self.port,self.base))
            self.pins=[{"producer_id":fixture.KEY["producer_id"],"identity":i}
                       for i in pr.identities(port,base,self.context).values()]
            self.import_raw(self.capture("signed-fixture"))
            result=self.prepare()
            self.assertEqual(result["changed_targets"],[fixture.NG])
            self.assertEqual(result["incremental"]["expected_parent"],parent)
            self.assertEqual(git("rev-parse","HEAD").decode().strip(),parent)
            self.assertEqual(git("status","--porcelain"),b"")
            self.assertEqual(source.read_bytes(),descriptor)
            self.assertFalse(result["eligible_for_signing"])
            for name in ("descriptor_sha256","generation","manifest_digest"):
                with self.assertRaises(ValueError):
                    pr.verified_base(repo,dict(self.context,**{name:"0"*64}),source,public)
            damaged=bytearray(descriptor)
            damaged[-10]=ord("A") if damaged[-10]!=ord("A") else ord("B")
            source.write_bytes(damaged)
            with self.assertRaises((ValueError,RuntimeError)):
                pr.verified_base(repo,dict(self.context,descriptor_sha256=native.sha(damaged)),source,public)


original=ev.Recorder

if __name__=="__main__":
    unittest.main()
