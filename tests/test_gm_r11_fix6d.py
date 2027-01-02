"""Exact native editorial approval; synthetic Git/Ed25519, no remote writes."""
from unittest import TestCase
from unittest.mock import patch
from gaming_manager_operations import edit_candidate, signed_commit
from gaming_manager_desktop_model import Library, command
import gaming_manager_publish as pub
import test_gm_r01_mixed_manager as fx


class NativePublication(TestCase):
    setUp=fx.MixedManager.setUp
    git=fx.MixedManager.git
    scan=fx.MixedManager.scan
    mixed=fx.MixedManager.mixed

    def test_exact_native_editorial_signed_child(self):
        lib=self.mixed(); lib.public=self.public
        edit_candidate(lib,self.native_gid,lib.manifest["generation"],
                       {"title":"Edited native"}, {},self.root/"edit")
        view=Library.load(self.repo,self.mixed_ref,self.key,self.root/"edit")
        view.public=self.public
        signed=signed_commit(view,view.manifest["generation"],self.keys,self.root/"seal",self.scan)
        candidate=signed["commit"]; parent=self.mixed_ref
        generation=view.manifest["generation"]; revision=view.manifest["revision"]
        self.assertFalse(pub.native_editorial_scope(candidate,parent,generation,revision))
        out=self.root/"pub";out.mkdir()
        args=(self.repo,parent,candidate,self.public,None,None,self.scan,out)
        with self.assertRaisesRegex(ValueError,"NATIVE_EDITORIAL_PUBLICATION_HOLD"):
            pub.prepare_commit(*args,compatible_active_consumers=True)
        with patch.object(pub,"NATIVE_EDITORIAL_ACKS",frozenset({(candidate,parent,generation,revision)})):
            with self.assertRaisesRegex(ValueError,"ACTIVE_CONSUMERS_COMPATIBILITY_REQUIRED"):
                pub.prepare_commit(*args)
            with self.assertRaisesRegex(ValueError,"NATIVE_EDITORIAL_EXACT_CANDIDATE_REQUIRED"):
                pub.prepare_commit(*args,batch_dir=self.root/"batch",compatible_active_consumers=True)
            review=pub.prepare_commit(*args,review_only=True)
            self.assertFalse(review["compatible_active_consumers"])
            with patch.object(pub,"check_origin"),patch.object(pub,"git") as git:
                with self.assertRaisesRegex(ValueError,"PUBLICATION_REVIEW_ONLY"):
                    pub.publish(self.repo,review)
                git.assert_not_called()
            result=pub.prepare_commit(*args,compatible_active_consumers=True)
            self.assertEqual(result["commit"],candidate)
            self.assertTrue(result["native_editorial_ack"])
            self.assertFalse(result["published"])
            self.assertEqual(result["manifests_changed"],0)
            with patch.object(pub,"check_origin"),patch.object(pub,"remote_head",return_value="f"*40),patch.object(pub,"git") as git:
                with self.assertRaisesRegex(ValueError,"REMOTE_HEAD_CHANGED"):
                    pub.publish(self.repo,result)
                git.assert_not_called()
            for edit in ({"commit":"f"*40},{"native_editorial_ack":False},
                         {"compatible_active_consumers":False},{"generation":"f"*64},{"generation":"f"*64,"native_editorial_ack":False},{"manifests_changed":1}):
                with self.subTest(edit=edit),patch.object(pub,"check_origin"),patch.object(pub,"git") as git:
                    with self.assertRaises(ValueError):pub.publish(self.repo,{**result,**edit})
                    git.assert_not_called()
            with patch.object(pub,"check_origin"),patch.object(pub,"remote_head",side_effect=[parent,candidate]),patch.object(pub,"git",side_effect=[f"{candidate} {parent}\n".encode(),b""]) as git:
                self.assertTrue(pub.publish(self.repo,result)["published"])
                self.assertIn("--force-with-lease="+pub.BRANCH+":"+parent,git.call_args.args)
                self.assertEqual(git.call_args.args[-1],candidate+":"+pub.BRANCH)
        self.assertEqual(self.db.read_bytes(),self.before)

    def test_reviewed_real_pin_and_job_attestation(self):
        candidate,parent,generation,revision=next(iter(pub.NATIVE_EDITORIAL_ACKS))
        self.assertEqual(candidate,"c2af9a88c2275902a1eae480d5dcf3a421dfb612")
        self.assertEqual(parent,"41c2b592a81813ba386b1abee46a0847f191108d")
        self.assertEqual(generation,"092ee904d21b9cfed435fe3a91b7ec9f72dbef3e60e925d8f5e221da4af3b69c")
        self.assertEqual(revision,19)
        manifest={"generation":generation,"revision":revision}
        pub.require_native_editorial_ack(candidate,parent,manifest,True,None)
        for args in (("f"*40,parent,manifest),(candidate,"f"*40,manifest),
                     (candidate,parent,{**manifest,"generation":"f"*64}),
                     (candidate,parent,{**manifest,"revision":20})):
            with self.assertRaisesRegex(ValueError,"NATIVE_EDITORIAL_PUBLICATION_HOLD"):
                pub.require_native_editorial_ack(*args,True,None)
        with self.assertRaisesRegex(ValueError,"ACTIVE_CONSUMERS_COMPATIBILITY_REQUIRED"):
            pub.require_native_editorial_ack(candidate,parent,manifest,"yes",None)
        fields={"dist":self.repo,"ref":candidate,"public-key":self.root/"public.pem","parent":"auto","approved":True}
        self.assertNotIn("--compatible-active-consumers",command("publish",fields,self.root/"result"))
        self.assertIn("--compatible-active-consumers",command("publish",{**fields,"compatible-active-consumers":True},self.root/"result"))
        self.assertNotIn("--compatible-active-consumers",command("publish",{**fields,"compatible-active-consumers":"yes"},self.root/"result"))
