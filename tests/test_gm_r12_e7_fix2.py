import copy
import hashlib
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
from lib import gaming_squashfs_manifest as sq
from lib import native_port_manifest as native
import gaming_manager_simple_profiles as sp
import gaming_manager_squashfs_build as gb
import gaming_manager_e7_ui as ui
from gaming_manager_desktop_model import Library
from test_gm_r07_port_profiler import synthetic

GID="gc-"+"a"*32

class Fix2(unittest.TestCase):
    def test_lab_policy_and_legacy_zero(self):
        port,report,_=synthetic()
        old=sp.generate(port,report,sp.empty(),GID)
        old["profiles"][sp.NE]["background_bytes_s"]=0
        sq.validate(old,port)
        original=copy.deepcopy(old)
        new=sp.draft_lab(port,old,sp.NG,dict(sp.DEFAULTS,strategy="PRELOAD_PROGRESSIVE",preload_percent=25),2)
        cfg=new["profiles"][sp.NG]
        self.assertEqual(cfg["speed_policy"],sp.SPEED_POLICY)
        self.assertIsNone(cfg["background_bytes_s"])
        self.assertIs(cfg["adaptive"],True)
        self.assertIs(cfg["validated"],False)
        self.assertEqual(new["profiles"][sp.NE],old["profiles"][sp.NE])
        self.assertEqual(old,original)
        self.assertEqual(new["image"],old["image"])
        self.assertEqual(new["verity"],old["verity"])
        with self.assertRaises(ValueError):sq.validate(new,port)
        for k,v in (("speed_policy","OTHER"),("background_bytes_s",0),("adaptive",False),("validated",True),("unknown",1)):
            bad=copy.deepcopy(new);bad["profiles"][sp.NG][k]=v
            with self.assertRaises(ValueError):sp.validate_lab(bad,port)
        self.assertEqual(sp.generate_lab(port,report,sp.empty(),GID),sp.generate_lab(port,report,sp.empty(),GID))

    def test_percent_and_old_values(self):
        for pct in sp.PERCENTAGES:
            values=dict(sp.DEFAULTS,strategy="PRELOAD_PROGRESSIVE",preload_percent=pct)
            cfg=sp.lab_profile(values,4096*123)
            self.assertEqual(cfg["preload_bytes"],4096*123*pct//100)
            self.assertEqual(cfg["strategy"],"PRELOAD_FULL" if pct==100 else "PRELOAD_PROGRESSIVE")
        self.assertEqual(sp.lab_profile(dict(sp.DEFAULTS,strategy="STREAM_CACHED",preload_percent=75),4096)["preload_bytes"],0)
        with self.assertRaises(ValueError):sp.profile_settings({"preload_percent":33},True)
        with tempfile.TemporaryDirectory() as t:
            sp.save(t,values={"preload_percent":75})
            sp.save(t,gid=GID,scope=sp.NG,values={"preload_mib":1024})
            doc=sp.load(t)
            self.assertNotIn("preload_percent",sp.effective(doc,GID,sp.NG))
            self.assertEqual(sp.effective(doc,GID,sp.NE)["preload_percent"],75)
            self.assertEqual(ui.strategy_summary(dict(sp.DEFAULTS,strategy="PRELOAD_PROGRESSIVE",preload_mib=1024)),"1024 MiB previstos")

    def test_build_defaults_and_existing_config(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)
            self.assertEqual(sp.effective_build(sp.load(t)),sp.COMMON_BUILD_DEFAULTS)
            old=sp.empty();old.pop("build_ports");old["build"]=dict(sp.BUILD_DEFAULTS)
            sp.atomic(root/sp.FILE,native.canonical(old))
            self.assertEqual(sp.effective_build(sp.load(t)),sp.BUILD_DEFAULTS)
            sp.save(t,gid=GID,build=sp.COMMON_BUILD_DEFAULTS)
            self.assertEqual(sp.effective_build(sp.load(t),GID),sp.COMMON_BUILD_DEFAULTS)
            self.assertEqual(sp.effective_build(sp.load(t)),sp.BUILD_DEFAULTS)
            for bad in (dict(sp.COMMON_BUILD_DEFAULTS,compression="zstd"),dict(sp.COMMON_BUILD_DEFAULTS,block_bytes=65536)):
                with self.assertRaises(ValueError):sp.save(t,gid=GID,build=bad)
            sp.save(t,gid=GID,reset_build=True)
            self.assertEqual(sp.effective_build(sp.load(t),GID),sp.BUILD_DEFAULTS)
            configs={}
            for target in sq.TARGETS:
                p=root/target;p.write_text("CONFIG_SQUASHFS=y\nCONFIG_SQUASHFS_LZ4=y\n");configs[target]=p
            _,args=gb.build_recipe(sp.COMMON_BUILD_DEFAULTS,configs,True)
            self.assertIn("lz4",args);self.assertNotIn("-Xhc",args)
            self.assertNotIn("-noD",args)
            with self.assertRaises(ValueError):gb.build_recipe(sp.COMMON_BUILD_DEFAULTS,configs,False)

    def test_actual_lz4_build(self):
        import shutil,os
        from test_gm_r07_squashfs_build import fixture
        if not all(shutil.which(x,path="/usr/bin:/bin:/usr/sbin:/sbin") for x in ("mksquashfs","unsquashfs","veritysetup")):
            if os.environ.get("GM_R07_B_REQUIRE_REAL")=="1":self.fail("Missing real tools")
            self.skipTest("No real squashfs/verity tools")
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)
            configs={}
            for target in sq.TARGETS:
                p=root/target;p.write_text("CONFIG_SQUASHFS=y\nCONFIG_SQUASHFS_LZ4=y\n");configs[target]=p
            src=fixture(root/"source")
            a=gb.build(src,root/"a",settings=sp.COMMON_BUILD_DEFAULTS,kernel_configs=configs,approved=True)
            b=gb.build(src,root/"b",settings=sp.COMMON_BUILD_DEFAULTS,kernel_configs=configs,approved=True)
            self.assertEqual(a["image"],b["image"]);self.assertEqual(a["verity"],b["verity"])
            report=sp.verified_image_audit(root/"a"/"game.squashfs",a["image"])
            self.assertEqual(report["compressor"],"lz4")
            self.assertEqual(report["block_bytes"],131072)
            self.assertFalse(sp.rebuild_required(report,sp.COMMON_BUILD_DEFAULTS))

    def test_verified_superblock_rebuild(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"image"
            p.write_bytes(struct.pack("<5I6H",0x73717368,1,0,131072,0,1,17,3,1,4,0))
            identity={"bytes":p.stat().st_size,"sha256":hashlib.sha256(p.read_bytes()).hexdigest()}
            audit=sp.verified_image_audit(p,identity)
            self.assertTrue(sp.rebuild_required(audit,sp.COMMON_BUILD_DEFAULTS))
            self.assertFalse(sp.rebuild_required(audit,sp.BUILD_DEFAULTS))
            self.assertIsNone(sp.rebuild_required(None,sp.COMMON_BUILD_DEFAULTS))
            with self.assertRaises(ValueError):sp.verified_image_audit(p,dict(identity,sha256="0"*64))

    def test_native_accumulates_editorial_states(self):
        class Fake:
            state=lambda self,gid:"NATIVE"
            missing_editorial=lambda self,gid:["logo"]
        self.assertEqual(Library.display_status(Fake(),GID),"Port nativo · Incompleto")
        with patch.object(Fake,"missing_editorial",return_value=[]):
            self.assertEqual(Library.display_status(Fake(),GID),"Port nativo · Completo")
