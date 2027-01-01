"""R08 boundaries: no production keys, image rebuild, mount or real catalogue writes."""
import base64
import copy
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

from lib import native_port_manifest as native
from lib import gaming_runtime_evidence_export as ex
from lib import gaming_squashfs_manifest as sq
from lib import gaming_catalog as c
import gaming_manager_port_tasks as tasks
import gaming_manager_port_binding as binding
import gaming_manager_port_profiler as pf
import gaming_manager_port_evidence as pe
from gaming_manager_desktop_model import Jobs, command, json_at
from gaming_manager_queue import PersistentJobs
from test_gm_r07_port_evidence_release import Setup, KEY, NG, NE
from test_gm_r07_port_profiler import synthetic


def put(path,raw):
    path.write_bytes(raw)
    path.chmod(0o600)
    return path


class R08A(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.port,self.report,self.mapping=synthetic()
        self.port_path=put(self.root/"port.json",native.canonical(self.port))
        self.bundle=self.root/"bundle";self.bundle.mkdir()
        put(self.bundle/"report.json",native.canonical(self.report))
        self.request=tasks.profile_request(self.port_path,self.bundle,100000000)

    def test_auto_profile_and_simulation(self):
        draft=pf.generate(self.port,self.report,self.mapping)
        with patch.object(pf,"generate_bundle",return_value=draft) as build:
            r=tasks.execute("port-profile",self.request,self.root)
        build.assert_called_once_with(self.port,self.bundle,reference_link_bps=100000000)
        self.assertEqual(r["result"]["profile"],draft)
        self.assertEqual(len(r["result"]["simulation"]["results"]),10)
        self.assertFalse(any(r[k] for k in ("signed","published","validated","image_rebuilt","catalog_modified")))

    def test_pins_and_bad_request(self):
        for key in ("port_sha256","report_sha256"):
            with self.assertRaises(ValueError):
                tasks.profile(dict(self.request,**{key:"f"*64}))
        for invalid in (dict(self.request,private_key="secret"),dict(self.request,reference_link_bps=True),
                        dict(self.request,port="relative")):
            with self.assertRaises(ValueError):
                tasks.validate_request("port-profile",invalid)

    def test_persistent_queue_snapshot_and_tamper(self):
        state=self.root/"queue"
        gui=PersistentJobs(state)
        jid=gui.submit("port-profile",{"request":self.request})
        job=state/jid
        raw=(job/"port-request.json").read_bytes()
        self.assertEqual(ex.decode(raw,tasks.MAX_REQUEST),self.request)
        self.assertEqual((job/"port-request.json").stat().st_mode & 0o777,0o600)
        cmd=json_at(job,"command.json")
        self.assertEqual(cmd,command("port-profile",{"state":state,"request":job/"port-request.json",
                "request-sha256":native.sha(raw)},job/"result"))
        put(job/"command.json",c.encode(cmd[:-1]+["--authorize-sign",cmd[-1]]))
        worker=Jobs(state,persistent=True)
        try:
            worker.tick()
            self.assertIsNone(worker.child)
            self.assertEqual(worker.pending,[])
        finally:
            worker.close()
        self.assertFalse((job/"result").exists())
        self.assertFalse((state/"active-library.json").exists())

    def test_gui_dispatch_no_sign_or_publish(self):
        from gaming_manager_desktop import App
        app=Mock()
        app.port_gid="gc-test"
        app.choose_path.side_effect=[str(self.port_path),str(self.bundle)]
        app.preferences={"reference_link_bps":100000000}
        with patch("gaming_manager_preferences.port_matches") as bound:
            App.port_profile(app)
        self.assertEqual(bound.call_count,2)
        app.submit.assert_called_once_with("port-profile",{"request":self.request})


class R08B(Setup):
    def test_proposal_and_pointer_fences(self):
        p=binding.proposal(self.port,self.base,self.context)
        self.assertEqual(p["status"],"HOLD_CLOUD_CONTRACT")
        self.assertIsNone(p["required_authenticated_pointer"]["binding_envelope_sha256"])
        self.assertEqual(p["body"]["descriptor_sha256"],self.context["descriptor_sha256"])
        self.assertEqual(p["body"]["profile_revision"],self.base["profile_revision"])
        # Synthetic placeholder signature: mock only the cryptographic boundary,
        # not pointer, structure or message generation. No signing operation.
        env={"body":p["body"],"signature":base64.b64encode(bytes(64)).decode()}
        raw=native.canonical(env)
        with patch.object(native,"public_check"), patch.object(binding,"verify_signature") as verify:
            self.assertEqual(binding.verify_proposed(raw,native.sha(raw),self.port,self.base,self.context,b"pub"),p["body"])
            verify.assert_called_once_with(binding.message(p["body"]),bytes(64),b"pub")
            for altered in ("generation","game_id","manifest_digest","descriptor_sha256"):
                ctx=dict(self.context,**{altered:"gc-"+"8"*32 if altered=="game_id" else "8"*64})
                with self.assertRaises(ValueError):
                    binding.verify_proposed(raw,native.sha(raw),self.port,self.base,ctx,b"pub")
            with self.assertRaises(ValueError):
                binding.verify_proposed(raw,"f"*64,self.port,self.base,self.context,b"pub")
        # A profile revision cannot reuse a previous proposal.
        changed=copy.deepcopy(self.base);changed["profile_revision"]+=1
        self.assertNotEqual(binding.proposal(self.port,changed,self.context)["message_sha256"],p["message_sha256"])


class R08C(Setup):
    def setUp(self):
        super().setUp()
        self.inbox=self.folder/"inbox";self.inbox.mkdir(mode=0o700)
        self.store=self.folder/"store";self.store.mkdir(mode=0o700)

    def handoff(self,r):
        eid,raw=ex.make(r,KEY)
        p=put(self.inbox/("evidence-"+eid+".json"),raw)
        return eid,p

    def cycle(self):
        return tasks.inbox_cycle(self.store,self.inbox,self.keys,self.pins,
                                 self.port,self.base,self.context)

    def test_repeat_and_incremental_ng_ne(self):
        eid,first=self.handoff(self.report())
        r=self.cycle()
        self.assertEqual(r["imported"],[eid])
        self.assertEqual(r["review"]["changed_targets"],[NG])
        again=self.cycle()
        self.assertEqual(again["existing"],[eid])
        self.assertEqual(again["review"],r["review"])
        _,second=self.handoff(self.report(NE,(1,6),"run2"))
        r2=self.cycle()
        self.assertEqual(r2["review"]["changed_targets"],[NE,NG])
        self.assertEqual(r2["review"]["descriptor_draft"]["image"],self.base["image"])
        self.assertTrue(first.exists() and second.exists())
        self.assertFalse(r2["review"]["eligible_for_signing"])

    def test_rejection_retained_and_recovery(self):
        eid,first=self.handoff(self.report())
        bad=put(self.inbox/("evidence-"+"f"*64+".json"),first.read_bytes())
        out=self.cycle()
        self.assertEqual(out["status"],"HOLD_REJECTED_EVIDENCE")
        self.assertIsNone(out["review"])
        self.assertTrue(bad.exists())
        bad.rename(self.folder/"quarantined-by-operator")
        self.assertEqual(self.cycle()["existing"],[eid])
        self.assertTrue(first.exists())

    def test_cloud_o12d_tail_compatible(self):
        r=self.report()
        r["observations"].update(discarded_trace_windows=1,unverified_tail_windows=1)
        self.handoff(r)
        self.assertEqual(self.cycle()["review"]["changed_targets"],[NG])
        lost=self.report(NE,(1,6),"run2")
        lost["observations"].update(discarded_trace_windows=2,unverified_tail_windows=1)
        self.handoff(lost)
        out=self.cycle()
        self.assertEqual(out["review"]["changed_targets"],[NG])
        self.assertEqual(len(out["review"]["targets"][NE]["diagnostic_only"]),1)

    def test_conflicting_session_holds_review(self):
        eid,first=self.handoff(self.report())
        self.assertEqual(self.cycle()["imported"],[eid])
        conflicting=self.report();conflicting["duration_ns"]+=1
        self.handoff(conflicting)
        out=self.cycle()
        self.assertEqual(out["status"],"HOLD_REJECTED_EVIDENCE")
        self.assertIsNone(out["review"])
        self.assertTrue(first.exists())


class R08D(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)

    def test_galaxy_exact_identity(self):
        port={"port_id":native.PORT,"revision":native.REV,"variant":"RMGE01-r0-s1"}
        body={"image":{"sha256":tasks.GALAXY_SHA,"bytes":tasks.GALAXY_BYTES,"blocks":[0]*808},
              "profiles":{NG:{}}}
        ctx={"game_id":tasks.GALAXY_ID}
        tasks.galaxy_identity(port,body,ctx)
        for key,value in (("sha256","f"*64),("bytes",1),("blocks",[])):
            altered=copy.deepcopy(body);altered["image"][key]=value
            with self.assertRaises(ValueError):tasks.galaxy_identity(port,altered,ctx)

    def test_readonly_verification_and_corruption(self):
        data=b"hsqs"+bytes(4092);tree=bytes(8192)
        image=put(self.root/"image",data);hashfile=put(self.root/"tree",tree)
        descriptor={"image":{"bytes":len(data),"sha256":native.sha(data),"blocks":[native.sha(data)]},
                    "verity":{"tree_bytes":len(tree),"tree_sha256":native.sha(tree),
                              "root_hash":"a"*64,"salt":"b"*64,"data_blocks":1}}
        with patch.object(tasks.subprocess,"run") as verify:
            self.assertEqual(tasks.verify_files(image,hashfile,descriptor)["verity_verify"],"PASS")
            args=verify.call_args.args[0]
            self.assertEqual(args[0],"veritysetup")
            self.assertIn("verify",args)
            self.assertEqual(len(verify.call_args.kwargs["pass_fds"]),2)
            self.assertEqual(image.read_bytes(),data)
            self.assertEqual(hashfile.read_bytes(),tree)
            image.write_bytes(b"X"+data[1:])
            with self.assertRaisesRegex(ValueError,"PORT_VERIFY_IMAGE"):
                tasks.verify_files(image,hashfile,descriptor)
            image.write_bytes(data);hashfile.write_bytes(b"X"+tree[1:])
            with self.assertRaisesRegex(ValueError,"PORT_VERIFY_TREE"):
                tasks.verify_files(image,hashfile,descriptor)
            self.assertEqual(verify.call_count,1)

    def test_existing_galaxy_config_requires_external_pin(self):
        import gm_r08_galaxy_config as config
        dist=self.root/"dist";dist.mkdir()
        public=put(self.root/"pub",b"public")
        desc=put(self.root/"signed-descriptor",b"existing")
        image=put(self.root/"image",b"unused")
        tree=put(self.root/"tree",b"unused")
        output=self.root/"review"
        port={"port_id":native.PORT,"revision":native.REV,"variant":"RMGE01-r0-s1"}
        body={"image":{"sha256":tasks.GALAXY_SHA,"bytes":tasks.GALAXY_BYTES,"blocks":[0]*808},
              "profiles":{NG:{}}}
        manifest={"generation":"a"*64}
        index={"games":{tasks.GALAXY_ID:{"format":"native"}}}
        with patch.object(native,"public_check"),patch.object(config,"GitBaseline"), \
             patch.object(config,"validate_baseline",return_value=(manifest,index,{})), \
             patch.object(config.nc,"object_path",return_value="native"),patch.object(config.c,"fetch",return_value=b"native"), \
             patch.object(config.nc,"authenticate",return_value={"port":port}), \
             patch.object(sq,"authenticate",return_value=body):
            with self.assertRaisesRegex(ValueError,"GALAXY_APPROVED_DESCRIPTOR"):
                config.derive(dist,"1"*40,public,desc,"f"*64,image,tree,output)
            self.assertFalse(output.exists())
            path=config.derive(dist,"1"*40,public,desc,native.sha(desc.read_bytes()),image,tree,output)
        req=tasks.pinned_request("port-galaxy-check",ex.decode(path.read_bytes(),tasks.MAX_REQUEST))
        self.assertEqual(req["image"],str(image))
        self.assertEqual((output/"descriptor.json").read_bytes(),desc.read_bytes())
        self.assertEqual((output/"descriptor.json").stat().st_mode & 0o777,0o600)
        self.assertEqual(image.read_bytes(),b"unused")
