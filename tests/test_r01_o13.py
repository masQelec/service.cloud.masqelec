"""Contract, durable cross-process delivery and immutable per-target review.
Synthetic credential/catalog only; no real service, game or production signing.
"""
import base64
import copy
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from lib import gaming_runtime_evidence_delivery as d, gaming_runtime_evidence_export as ex
from lib import gaming_squashfs_binding as b, gaming_squashfs_manifest as sq
from lib import gaming_navigation as nav, gaming_native_navigation as nn, gaming_native_catalog as nc
from lib import native_port_manifest as native, gaming_catalog as c
import gaming_manager_evidence_receive as recv
import gaming_manager_port_evidence as pe
import gaming_manager_port_binding as manager
import gaming_manager_port_tasks as tasks
import test_gm_r07_port_evidence_release as fixture


class Delivery(fixture.Setup):
    def setUp(self):
        super().setUp()
        self.profile=self.folder/"sender"
        self.profile.mkdir(mode=0o700)
        self.store=self.folder/"port-profile-lab-v1"
        self.store.mkdir(mode=0o700)
        self.out=ex.Outbox(self.profile,fixture.KEY)
        self.eid,_=self.out.put(self.report())
        self.raw=(self.out.root/("evidence-"+self.eid+".json")).read_bytes()
        self.receiver="lab-ubuntu"

    def send(self,raw):
        return recv.receive(raw,self.store,self.keys,self.pins,self.receiver)

    def tick(self,send=None,allowed=lambda:True):
        return d.deliver_one(self.profile,fixture.KEY,self.receiver,send or self.send,allowed=allowed)

    def receipt_path(self):
        return self.profile/d.DIRECTORY/("receipt-"+self.eid+".json")

    def test_disconnect_after_commit_then_exact_retry(self):
        def lost(raw):
            self.send(raw)
            raise OSError("disconnect")
        with self.assertRaises(OSError): self.tick(lost)
        self.assertFalse(self.receipt_path().exists())
        self.assertEqual(self.tick(),"DELIVERED")
        self.assertEqual(self.tick(lambda _:self.fail("already acknowledged")),"IDLE")
        self.assertEqual(d.verify_receipt(self.receipt_path().read_bytes(),self.raw,fixture.KEY,self.receiver)["evidence_id"],self.eid)
        self.assertEqual(pe.import_report(self.store,self.raw,self.keys,self.pins)["status"],"EXISTS")
        with pe.ledger(self.store) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM evidence").fetchone()[0],1)
        # R08 uses this same ledger, including when its old local inbox is empty.
        inbox=self.folder/"inbox";inbox.mkdir(mode=0o700)
        result=tasks.inbox_cycle(self.store,inbox,self.keys,self.pins,self.port,self.base,self.context)
        self.assertEqual(result["review"]["changed_targets"],[fixture.NG])
        self.assertEqual(result["review"]["descriptor_draft"]["profiles"][fixture.NE],self.base["profiles"][fixture.NE])
        self.assertFalse(result["review"]["published"])
        self.assertTrue((self.out.root/("evidence-"+self.eid+".json")).exists())

    def test_bad_ack_pin_conflict_and_defer(self):
        self.assertEqual(self.tick(allowed=lambda:False),"DEFERRED")
        with self.assertRaises(ValueError): self.tick(lambda raw:d.receipt(raw,fixture.KEY,"wrong-receiver"))
        self.assertFalse(self.receipt_path().exists())
        with self.assertRaises(ValueError): recv.receive(self.raw,self.store,self.keys,[],self.receiver)
        self.assertEqual(self.tick(),"DELIVERED")
        candidate=self.report();candidate["duration_ns"]+=1
        with self.assertRaises(ValueError): self.send(ex.make(candidate,fixture.KEY)[1])
        self.receipt_path().write_bytes(b"tamper")
        with self.assertRaises(ValueError): self.tick()

    def test_ack_staging_recovery(self):
        ack=self.send(self.raw)
        root=self.receipt_path().parent;root.mkdir(mode=0o700)
        pending=root/(".pending-"+self.receipt_path().name)
        ex._write_new(pending,ack[:31])
        self.assertEqual(self.tick(),"DELIVERED")
        self.assertFalse(pending.exists())
        self.receipt_path().unlink()
        ex._write_new(pending,ack)
        self.assertEqual(self.tick(lambda _:self.fail("complete receipt recovered")),"RECOVERED")
        self.assertEqual(self.receipt_path().read_bytes(),ack)
        self.assertFalse(pending.exists())

    def test_sender_disabled_or_busy_does_not_transfer(self):
        import importlib.util
        import io
        from contextlib import redirect_stdout
        path=Path(__file__).resolve().parents[1]/"service.cloud.masqelec/tools/gaming_runtime_evidence_delivery.py"
        spec=importlib.util.spec_from_file_location("sender_lab",path)
        sender=importlib.util.module_from_spec(spec);spec.loader.exec_module(sender)
        with patch.object(sender.nav,"PROFILE",self.profile),patch.object(d,"deliver_one") as transfer,redirect_stdout(io.StringIO()):
            self.assertEqual(sender.main(),0)
            (self.profile/d.CONFIG).touch(mode=0o600)
            with patch.object(sender.os,"geteuid",return_value=0),patch.object(sender.gaming_editorial,"role",return_value="MASTER"),patch.object(d,"config",return_value={}),patch.object(ex,"load_key",return_value=fixture.KEY),patch.object(sender,"idle",return_value=False):
                self.assertEqual(sender.main(),0)
            transfer.assert_not_called()
        with patch.object(sender.gaming_editorial,"role",return_value="CLIENT"),patch.object(sender.q,"closed") as gate:
            self.assertFalse(sender.idle())
            gate.assert_not_called()

    def test_private_ssh_config_and_fixed_command(self):
        for name in ("identity","known_hosts"):
            f=self.folder/name
            f.write_bytes(b"synthetic test path")
            f.chmod(0o600)
        cfg={"enabled":True,"receiver_id":self.receiver,"host":"ubuntu.lab","user":"evidence",
             "port":22,"identity_file":str(self.folder/"identity"),"known_hosts":str(self.folder/"known_hosts")}
        f=self.profile/d.CONFIG
        f.write_bytes(ex.canonical(cfg));f.chmod(0o600)
        args=d.ssh_args(d.config(self.profile))
        self.assertIn("StrictHostKeyChecking=yes",args)
        self.assertIn("IdentityAgent=none",args)
        self.assertEqual(args[-2:],["evidence@ubuntu.lab",d.COMMAND])
        f.write_bytes(ex.canonical(dict(cfg,host="-bad")))
        with self.assertRaises(ValueError):d.config(self.profile)

    def test_actual_receiver_subprocess_bounded_protocol(self):
        def put(name,value):
            path=self.folder/name
            path.write_bytes(ex.canonical(value));path.chmod(0o600)
            return str(path)
        keys=put("keys.json",[fixture.KEY]);pins=put("pins.json",self.pins)
        script=Path(recv.__file__).resolve()
        args=[sys.executable,str(script),"--store",str(self.store),"--credentials",keys,
              "--pins",pins,"--receiver-id",self.receiver]
        with patch.dict(os.environ,{"SSH_ORIGINAL_COMMAND":d.COMMAND}):
            self.assertEqual(self.tick(lambda raw:d.exchange(args,raw)),"DELIVERED")
        with self.assertRaises(ValueError):
            d.exchange([sys.executable,"-c","print('x'*5000)"],b"")
        with self.assertRaises(ValueError):
            d.exchange([sys.executable,"-c","import time;time.sleep(2)"],b"",timeout=.1)
        with patch.dict(os.environ,{"SSH_ORIGINAL_COMMAND":"wrong"}):
            with self.assertRaises(ValueError): d.exchange(args,self.raw)


class Binding(fixture.Setup):
    def test_detached_signed_pointer_chain_and_revision_floor(self):
        # Ephemeral test authority only. The Galaxy-only registry is replaced
        # in this fixture; all cryptographic verification is real.
        key=self.folder/"navigation-signing.pem"
        subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",str(key)],check=True)
        key.chmod(0o600)
        public=subprocess.check_output(["openssl","pkey","-in",str(key),"-pubout"])
        def envelope(body,message):
            f=self.folder/"message";f.write_bytes(message(body))
            signature=subprocess.check_output(["openssl","pkeyutl","-sign","-rawin","-inkey",str(key),"-in",str(f)])
            return native.canonical({"body":body,"signature":base64.b64encode(signature).decode()})
        with patch.object(native,"KEY_SHA",native.sha(public)),patch.object(nav.r48,"KEY_SHA256",c.digest(public)),patch.object(native,"validate",native.validate_structure):
            gid=nn.game_id(nav.LIBRARY,self.port["port_id"],self.port["variant"])
            index={"schema":nav.VERSION,"library":nav.LIBRARY,"games":{gid:nn.row(self.port)}}
            payload=c.encode(index)
            m={"schema":nav.VERSION,"library":nav.LIBRARY,"revision":17,"bytes":len(payload),"generation":c.digest(payload)}
            resolver=nav.resolver_object(m,{})
            signed_nav=nav.sign_binding(m,resolver,self.folder,public_key=public)
            nraw=nc.sign(m,self.port,key,public)
            def chain(body):
                draw=sq.sign(body,self.port,key,public)
                ctx={"generation":m["generation"],"game_id":gid,"manifest_digest":native.sha(nraw),
                     "descriptor_sha256":native.sha(draw),"catalog_parent":"1"*40}
                value=manager.body(self.port,body,ctx)
                br=envelope(value,b.message)
                pointer=b.pointer_body(value,native.sha(br))
                pr=envelope(pointer,b.pointer_message)
                return draw,br,pr,ctx
            tree_data=bytes(self.base["verity"]["tree_bytes"])
            self.base["verity"]["tree_sha256"]=native.sha(tree_data)
            draw,br,pr,ctx=chain(self.base)
            def check(draw,br,pr,pin,minimum):
                return b.verify_chain(m,index,resolver,signed_nav,nraw,draw,br,pr,
                    catalog_parent="1"*40,expected_pointer_sha256=pin,minimum_profile_revision=minimum,public=public)
            self.assertEqual(check(draw,br,pr,native.sha(pr),1)["context"],ctx)
            # Update ONLY NG, whole envelope revision increases; immutable payload
            # identity and underlying navigation generation/manifest stay the same.
            changed=copy.deepcopy(self.base)
            changed["profiles"][fixture.NG]["background_priority_blocks"]=[6,3]
            changed["profile_revision"]+=1
            dr2,br2,pr2,ctx2=chain(changed)
            r=check(dr2,br2,pr2,native.sha(pr2),changed["profile_revision"])
            self.assertEqual(r["descriptor"]["profiles"][fixture.NE],self.base["profiles"][fixture.NE])
            self.assertEqual(r["descriptor"]["image"],self.base["image"])
            self.assertEqual(r["descriptor"]["verity"],self.base["verity"])
            self.assertEqual(ctx["generation"],ctx2["generation"])
            self.assertEqual(ctx["manifest_digest"],ctx2["manifest_digest"])
            self.assertNotEqual(ctx["descriptor_sha256"],ctx2["descriptor_sha256"])
            for arguments in ((draw,br,pr,native.sha(pr2),1),
                              (draw,br,pr,native.sha(pr),changed["profile_revision"]),
                              (draw,br2,pr2,native.sha(pr2),1),
                              (dr2,br,pr2,native.sha(pr2),1)):
                with self.assertRaises(ValueError): check(*arguments)
            self.assertEqual(b.pointer_path(m["generation"],gid),
                             "gaming/squashfs/pointers/v1/"+m["generation"]+"/"+gid+".json")
            # Read-only MASTER identity inventory with independent persistent pin;
            # only synthetic cached view and artifacts, no real device.
            import importlib.util
            path=Path(__file__).resolve().parents[1]/"service.cloud.masqelec/tools/gaming_squashfs_identity.py"
            spec=importlib.util.spec_from_file_location("identity_lab",path)
            audit=importlib.util.module_from_spec(spec);spec.loader.exec_module(audit)
            profile=self.folder/"master";profile.mkdir(mode=0o700)
            pilot=profile/"native-squashfs-pilot-v1";pilot.mkdir(mode=0o700)
            navdir=profile/nav.DIRECTORY;navdir.mkdir(mode=0o700)
            view={"manifest":m,"index":index,"resolver":resolver,"binding":signed_nav,"native":native.decode(nraw)}
            pin={k:ctx[k] for k in ("generation","manifest_digest","descriptor_sha256")}
            for path,data in ((navdir/"navigation-public.pem",public),(navdir/"view.json",c.encode(view)),
                              (pilot/"authorization-v1",native.canonical(pin)),(pilot/"descriptor.json",draw),
                              (pilot/"hash.verity",tree_data)):
                path.write_bytes(data);path.chmod(0o600)
            result=audit.audit(profile)
            self.assertEqual(result["descriptor_sha256"],ctx["descriptor_sha256"])
            self.assertFalse(result["image_bytes_verified"])
            (pilot/"authorization-v1").write_bytes(native.canonical(dict(pin,descriptor_sha256="0"*64)))
            with self.assertRaises(ValueError):audit.audit(profile)



if __name__=="__main__":
    unittest.main()
