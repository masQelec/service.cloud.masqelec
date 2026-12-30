"""Real Git and Ed25519; no production credentials, network or ROM payload."""
import os
from pathlib import Path
import unittest
from unittest.mock import patch
from lib import gaming_native_navigation as nn, gaming_native_catalog as nc
from lib import gaming_navigation as nav, native_port_manifest as native
from gaming_native_navigation import prepare
from gaming_native_release import prepare as prepare_g5
from gaming_ubuntu_stage import GitBaseline, validate_baseline
import test_r26_gaming_manager_operations as fixtures


@unittest.skipUnless(os.environ.get("NATIVE_INVENTORY"),"accredited inventory required")
class NativeNavigation(unittest.TestCase):
    setUp=fixtures.OperationsTests.setUp
    git=fixtures.OperationsTests.git
    prepare_library=fixtures.OperationsTests.prepare
    load=fixtures.OperationsTests.load
    scan=fixtures.OperationsTests.scan

    def init(self):
        self.prepare_library()
        p=patch.object(native,"KEY_SHA",native.sha(self.public))
        p.start()
        self.addCleanup(p.stop)
        lib=self.load()
        lib.public=self.public
        self.private=self.keys/"navigation-signing.pem"
        self.g5=prepare_g5(lib,Path(os.environ["NATIVE_INVENTORY"]).read_bytes(),
                           self.private,self.root/"g5",self.scan,self.ref)
        self.base=GitBaseline(self.repo,self.g5["commit"])

    def candidate(self):
        return prepare(self.base,self.public,self.private,self.root/"g6",expected_count=1,
                       expected_generation=self.g5["navigation"]["generation"])

    def test_signed_increment_preserves_every_ordinary_row(self):
        self.init()
        old,index,resolver=validate_baseline(self.base,self.public)
        r=self.candidate()
        self.assertEqual(r["game"],"gc-ad2a618c077dfc0c78e4b189167d1b50")
        self.assertEqual(r["local"],"np-ef033478f04ee2656decc40cd2d52a50")
        candidate=GitBaseline(self.repo,r["commit"])
        m,new,paths,port,raw=nn.verify(candidate,self.public)
        self.assertEqual(m["revision"],17)
        self.assertEqual(new["games"][r["game"]],nn.row(port))
        self.assertEqual(dict(new,games={gid:row for gid,row in new["games"].items() if gid!=r["game"]}),index)
        self.assertEqual(paths["paths"],resolver["paths"])
        self.assertEqual(r["manifest_digest"],native.sha(raw))
        self.assertFalse(r["published"] or r["launch"] or r["download"])
        self.assertEqual(validate_baseline(candidate,self.public),(m,new,paths))
        self.assertEqual(self.git("rev-parse","HEAD").decode().strip(),self.ref)
        self.assertEqual(self.db.read_bytes(),self.before)

    def test_wrong_generation_and_missing_sidecar_block(self):
        self.init()
        with self.assertRaisesRegex(ValueError,"G6_BASELINE"):
            prepare(self.base,self.public,self.private,self.root/"wrong",expected_count=1,
                    expected_generation="0"*64)
        original=self.base.read
        self.base.read=lambda path,limit: None if path==nc.object_path(self.g5["navigation"]) else original(path,limit)
        with self.assertRaises((ValueError,TypeError)):
            self.candidate()

    def test_tampered_sidecar_and_old_generation_rejected(self):
        self.init()
        r=self.candidate()
        receiver=GitBaseline(self.repo,r["commit"])
        original=receiver.read
        path=nc.object_path(r["navigation"])
        for bad in (b"{}",self.base.read(nc.object_path(self.g5["navigation"]),nc.LIMIT)):
            receiver.read=lambda p,n: bad if p==path else original(p,n)
            with self.assertRaises((ValueError,TypeError,KeyError)):
                nn.verify(receiver,self.public)
