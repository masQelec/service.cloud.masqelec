import copy
import os
from pathlib import Path
import struct
import tempfile
import unittest

from lib import gaming_squashfs_manifest as sq
from lib import gaming_squashfs_verity as dv
import gaming_manager_simple_profiles as sp
import gaming_manager_squashfs_build as gb
from test_gm_r07_port_profiler import synthetic

GID="gc-"+"a"*32

class E7(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        self.root=Path(t.name)
        self.port,self.report,_=synthetic()

    def test_inheritance_and_reset(self):
        sp.save(self.root,values={"reference_mbps":80,"background_mib_s":3})
        sp.save(self.root,gid=GID,scope="common",values={"preload_mib":1024})
        sp.save(self.root,gid=GID,scope=sp.NG,values={"adaptive":False})
        a=sp.load(self.root)
        self.assertEqual(sp.effective(a,GID,sp.NG)["reference_mbps"],80)
        self.assertFalse(sp.effective(a,GID,sp.NG)["adaptive"])
        self.assertTrue(sp.effective(a,GID,sp.NE)["adaptive"])
        self.assertEqual(sp.effective(a,"gc-"+"b"*32,sp.NG)["preload_mib"],512)
        sp.save(self.root,gid=GID,scope=sp.NG,values={})
        self.assertTrue(sp.effective(sp.load(self.root),GID,sp.NG)["adaptive"])
        self.assertEqual((self.root/sp.FILE).stat().st_mode & 0o777,0o600)

    def test_no_analysis_and_targets(self):
        doc=sp.empty();doc["ports"][GID]={sp.NG:{"strategy":"STREAM_CACHED"}}
        result=sp.generate(self.port,self.report,doc,GID)
        self.assertEqual(result["profiles"][sp.NG]["preload_bytes"],0)
        self.assertEqual(result["profiles"][sp.NE]["preload_bytes"],self.report["image"]["bytes"])
        self.assertFalse(result["profiles"][sp.NG]["validated"])
        self.assertNotIn("reference_mbps",result["profiles"][sp.NG])
        self.assertEqual(result,sp.generate(self.port,self.report,doc,GID))

    def test_profile_only(self):
        base=sp.generate(self.port,self.report,sp.empty(),GID)
        new=sp.draft(self.port,base,sp.NG,dict(sp.DEFAULTS,strategy="PRELOAD_PROGRESSIVE",preload_mib=8),3)
        self.assertEqual(new["profiles"][sp.NG]["preload_bytes"],8*sq.MIB)
        self.assertEqual(new["profiles"][sp.NE],base["profiles"][sp.NE])
        self.assertEqual(new["image"],base["image"]);self.assertEqual(new["verity"],base["verity"])
        self.assertEqual(len(dv.plan(new["image"]["bytes"],new["profiles"][sp.NG])[0]),2)
        with self.assertRaises(ValueError):sp.draft(self.port,base,sp.NG,sp.DEFAULTS,1)
        for k,v in (("read_streams",0),("adaptive",1),("reference_mbps",0),("unknown",1)):
            with self.assertRaises(ValueError):sp.profile_settings({k:v},True)

    def test_build_gate_and_audit(self):
        self.assertEqual(gb.build_recipe(None)[1],list(gb.SQUASH_ARGS))
        cfg=dict(sp.BUILD_DEFAULTS,compression="zstd",level=3,block_bytes=262144)
        with self.assertRaises(ValueError):gb.build_recipe(cfg)
        files={}
        for t in (sp.NG,sp.NE):
            path=self.root/t;path.write_text("CONFIG_SQUASHFS=y\nCONFIG_SQUASHFS_ZSTD=y\n")
            files[t]=path
        _,args=gb.build_recipe(cfg,files,True)
        self.assertIn("-comp",args);self.assertNotIn("-noD",args);self.assertIn("262144",args)
        files[sp.NE].write_text("CONFIG_SQUASHFS=y\n")
        with self.assertRaises(ValueError):gb.build_recipe(cfg,files,True)
        for bad in (dict(cfg,block_bytes=130000),dict(cfg,level=0),dict(cfg,compression="invalid")):
            with self.assertRaises(ValueError):sp.build_settings(bad)
        path=self.root/"image"
        path.write_bytes(struct.pack("<5I6H",0x73717368,1,0,131072,0,1,17,3,1,4,0))
        audit=sp.audit_image(path);self.assertTrue(audit["uncompressed_data"])
        self.assertEqual(audit["distribution_block_bytes"],sq.BLOCK)

    def test_actual_compressed_build(self):
        import shutil
        from test_gm_r07_squashfs_build import fixture
        if not all(shutil.which(x,path="/usr/bin:/bin:/usr/sbin:/sbin") for x in ("mksquashfs","unsquashfs","veritysetup")):
            if os.environ.get("GM_R07_B_REQUIRE_REAL")=="1":self.fail("Missing real tools")
            self.skipTest("No real squashfs/verity tools")
        src=fixture(self.root/"source")
        configs={}
        for t in (sp.NG,sp.NE):
            p=self.root/t;p.write_text("CONFIG_SQUASHFS=y\nCONFIG_SQUASHFS_ZLIB=y\n");configs[t]=p
        cfg=dict(sp.BUILD_DEFAULTS,compression="gzip",level=3,block_bytes=262144)
        a=gb.build(src,self.root/"a",settings=cfg,kernel_configs=configs,approved=True)
        b=gb.build(src,self.root/"b",settings=cfg,kernel_configs=configs,approved=True)
        self.assertEqual(a["image"],b["image"]);self.assertEqual(a["verity"],b["verity"])
        self.assertEqual(sp.audit_image(self.root/"a"/"game.squashfs")["block_bytes"],262144)

    def test_signed_revision_and_retry(self):
        import subprocess
        key=self.root/"key"; pub=self.root/"pub"
        subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",key],check=True)
        key.chmod(0o600)
        subprocess.run(["openssl","pkey","-in",key,"-pubout","-out",pub],check=True)
        from unittest.mock import patch
        from lib import native_port_manifest as native
        with self.assertRaises(ValueError):native.public_check(pub.read_bytes())
        pin=patch.object(native,"KEY_SHA",native.sha(pub.read_bytes()))
        pin.start();self.addCleanup(pin.stop)
        base=sp.generate(self.port,self.report,sp.empty(),GID)
        values=dict(sp.DEFAULTS,strategy="STREAM_CACHED")
        a,new,digest=sp.sign_revision(self.root,self.port,base,sp.NG,values,key,pub.read_bytes())
        self.assertEqual(new["profile_revision"],2)
        self.assertEqual(sq.authenticate(a.read_bytes(),self.port,pub.read_bytes()),new)
        self.assertEqual(sp.sign_revision(self.root,self.port,base,sp.NG,values,key,pub.read_bytes())[0],a)
        b,next_body,_=sp.sign_revision(self.root,self.port,base,sp.NE,values,key,pub.read_bytes(),use_latest=True)
        self.assertEqual(next_body["profile_revision"],3)
        self.assertEqual(next_body["profiles"][sp.NG],new["profiles"][sp.NG])
        self.assertNotEqual(a,b)
