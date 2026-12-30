import os
from pathlib import Path
from unittest.mock import patch, Mock
import unittest
from lib import gaming_native_catalog as nc, native_port_manifest as native
from lib import gaming_navigation as nav, gaming_github as github, gaming_ipc
from gaming_native_catalog_prepare import prepare
from gaming_ubuntu_stage import GitBaseline
import test_r26_ubuntu_stage as fixtures

@unittest.skipUnless(os.environ.get("NATIVE_INVENTORY"),"accredited native inventory required")
class NativeCatalog(unittest.TestCase):
    setUp = fixtures.StageTests.setUp
    git = fixtures.StageTests.git

    def init_native(self):
        p = patch.object(native,"KEY_SHA",native.sha(self.public))
        p.start()
        self.addCleanup(p.stop)
        self.raw_inventory=Path(os.environ["NATIVE_INVENTORY"]).read_bytes()
        self.port=native.inventory(self.raw_inventory)
        self.key=self.keys/"navigation-signing.pem"
        self.raw=nc.sign(self.old,self.port,self.key,self.public)
        self.store=Mock()
        self.store.directory=self.root/"cache"
        self.store.directory.mkdir(mode=0o700)
        self.store.read.return_value={"manifest":self.old,"binding":True,"resolver":True}

    def test_signed_generation(self):
        self.init_native()
        self.assertEqual(nc.authenticate(self.raw,self.old,self.public)["port"],self.port)
        next_manifest=dict(self.old,revision=self.old["revision"]+1)
        with self.assertRaises(ValueError): nc.authenticate(self.raw,next_manifest,self.public)
        changed=native.decode(self.raw)
        changed["body"]["port"]["title"]="Changed"
        with self.assertRaises(ValueError): nc.authenticate(native.canonical(changed),self.old,self.public)

    def test_native_tree_selection_binding(self):
        from lib.gaming_native_tree import Selection
        self.init_native()
        selected = Selection(self.raw, self.old, self.public)
        self.assertEqual(selected.digest, native.sha(self.raw))
        selected.check(selected.identity)
        with self.assertRaises(ValueError):
            selected.check(dict(selected.identity, resource_revision="0"*64))
        with self.assertRaises(ValueError):
            Selection(self.raw, dict(self.old, generation="0"*64), self.public)

    def test_sync_and_absent(self):
        self.init_native()
        transport=Mock()
        transport.read.return_value=self.raw
        self.assertEqual(nc.sync(self.store,transport,public=self.public),"VERIFIED")
        self.assertEqual(nc.read_cached(self.store,public=self.public),self.raw)
        transport.read.assert_called_once_with(nc.object_path(self.old),nc.LIMIT)
        self.assertTrue(github.CONTENT_PATH.fullmatch(nc.object_path(self.old)))
        transport.read.return_value=None
        self.assertEqual(nc.sync(self.store,transport,public=self.public),"ABSENT")
        self.assertIsNone(nc.read_cached(self.store,public=self.public))

    def test_invalid_remote_does_not_replace_verified(self):
        self.init_native()
        transport=Mock()
        transport.read.return_value=self.raw
        nc.sync(self.store,transport,public=self.public)
        transport.read.return_value=b"{}"
        with self.assertRaises(ValueError): nc.sync(self.store,transport,public=self.public)
        self.assertEqual(nc.read_cached(self.store,public=self.public),self.raw)
        self.store.read.return_value={"manifest":dict(self.old,revision=self.old["revision"]+1),"binding":True,"resolver":True}
        with self.assertRaises(ValueError): nc.read_cached(self.store,public=self.public)

    def test_local_git_only(self):
        self.init_native()
        ref=self.baseline.ref
        report=prepare(self.repo,ref,self.raw_inventory,self.public,self.key,self.root/"candidate")
        self.assertFalse(report["published"])
        self.assertEqual(self.git("rev-parse","HEAD").decode().strip(),ref)
        self.assertEqual(GitBaseline(self.repo,report["commit"]).read(report["object"],nc.LIMIT),self.raw)
        self.assertEqual(report["games_preserved"],1)

    def test_manager_command_and_snapshot(self):
        from gaming_manager_desktop_model import command, Jobs
        self.init_native()
        state=self.root/"jobs"
        out=self.root/"out"
        src=Path(os.environ["NATIVE_INVENTORY"])
        fields={"dist":str(self.repo),"ref":self.baseline.ref,"public-key":str(self.keys/"public"),
                "inventory":str(src),"signing-key":str(self.key),"approved":True}
        cmd=command("native-seal",fields,out)
        self.assertEqual(len(cmd),9)
        self.assertEqual(cmd[-2],"--authorize-sign")
        self.assertTrue(cmd[5].startswith("--inventory="))
        jobs=Jobs(state,persistent=True)
        try:
            jid=jobs.submit("native-seal",fields)
            snapshot=state/jid/"native-inventory.json"
            self.assertEqual(snapshot.read_bytes(),self.raw_inventory)
            self.assertIn("--inventory="+str(snapshot),jobs.pending[0][1])
            jobs.cancel(jid)
        finally:
            jobs.close()

    def test_optional_ipc_not_launch(self):
        self.init_native()
        self.assertFalse(nc.handle_request({"operation":"capabilities"})["launch"])
        self.assertIn(("gaming-native-catalog/1","manifest"),gaming_ipc.BULK)
        with patch.object(nav,"Store",return_value=self.store),patch.object(nav,"navigation_key",return_value=self.public):
            t=Mock()
            t.read.return_value=self.raw
            nc.sync(self.store,t,public=self.public)
            result=nc.handle_request({"operation":"manifest","generation":self.old["generation"]})
            self.assertEqual(result["result"],"OK")
            self.assertFalse(result["download"])
            self.assertEqual(nc.handle_request({"operation":"manifest","generation":"0"*64})["reason"],"NAVIGATION_CHANGED")

if __name__=="__main__": unittest.main()
