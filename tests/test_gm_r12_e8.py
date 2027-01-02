"""E8 local port workflow, no real catalogue or remote writes."""
import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import os, shutil
from lib import native_port_manifest as native, gaming_native_navigation as nn
import gaming_manager_port_import as e8
import gaming_manager_simple_profiles as sp
import gaming_manager_squashfs_build as gb
from gaming_manager_queue import PersistentJobs
from gaming_manager_desktop_model import Jobs, command, json_at
from gaming_manager_import_flow import ws
from test_gm_r07_squashfs_build import fixture

class E8(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.state=self.root/"state";self.state.mkdir(mode=0o700)
        self.job=self.state/("job-"+"a"*32);self.job.mkdir(mode=0o700)
        self.src=fixture(self.root/"source")
        self.spec={"port_id":"test-port","title":"Test Port","variant":"test-v1","remote_slug":"test",
                   "engine":{"name":"test.aarch64","abi":"aarch64","adapter":"test-1","sha256":"a"*64},
                   "runtime_targets":[sp.NG,sp.NE]}
        self.lib="11111111-2222-4333-8444-555555555555"
        self.gid=nn.game_id(self.lib,self.spec["port_id"],self.spec["variant"])
        self.workspace={k:"" for k in ws.FIELDS};self.workspace["generation"]="a"*64
        self.configs={}
        for t in (sp.NG,sp.NE):
            p=self.root/t;p.write_text("CONFIG_SQUASHFS=y\nCONFIG_SQUASHFS_LZ4=y\n");self.configs[t]=p
        self.req=e8.request(self.src,self.workspace,self.lib,self.gid,self.spec,self.configs,sp.empty())
        self.prior=native.draft({**self.spec,"entries":gb.inventory(self.src)})
        self.editorial={"platform":"ports","format":"native","availability":"UNVERIFIED","title":"Ficha existente",
                        "description":"Descripción conservada","images":{}}
    def test_request_pins_identity_and_classification(self):
        self.assertEqual(e8.classify(self.prior,None),"NEW")
        self.assertEqual(e8.classify(self.prior,self.prior),"IDENTICAL_RESOURCES_REPACK")
        self.assertEqual(e8.classify(dict(self.prior,title="changed"),self.prior),"UPDATE")
        with self.assertRaises(ValueError):e8.validate_request(dict(self.req,approved=False))
        with self.assertRaises(ValueError):e8.request(self.src,self.workspace,self.lib,"gc-"+"b"*32,self.spec,self.configs,sp.empty())
        self.configs[sp.NG].write_text("CONFIG_SQUASHFS=y\n")
        with self.assertRaises(ValueError):e8.configs_for(self.req)
    def test_queue_snapshot_and_explicit_resume(self):
        gui=PersistentJobs(self.state)
        with patch("gaming_manager_workspace.check_submission",return_value=self.workspace):
            jid=gui.submit("port-import",{"request":self.req})
        folder=self.state/jid
        self.assertEqual(json_at(folder,"port-request.json"),self.req)
        self.assertEqual(json_at(folder,"command.json"),command("port-import",
            {"state":self.state,"request":folder/"port-request.json","request-sha256":native.sha((folder/"port-request.json").read_bytes())},folder/"result"))
        gui.rows[jid]["status"]="CANCELLED";gui.save(gui.rows[jid])
        gui.resume(jid);self.assertTrue((folder/"resume").is_file())
    def test_changed_source_and_cleanup(self):
        checkpoint={"request_sha256":native.sha(native.canonical(self.req)),"port":self.prior}
        from gaming_import_transfer import record
        record(self.job,checkpoint,"e8-inventory.json")
        (self.src/"gamedata"/"new.dat").write_bytes(b"change")
        with patch.object(e8,"authenticated_context",return_value=(self.spec,None,dict(self.editorial))),              self.assertRaisesRegex(ValueError,"SOURCE_CHANGED_SINCE_APPROVAL"):
            e8.prepare(self.req,self.state,self.job)
        temp=self.job/".gm-squashfs-test";temp.mkdir(mode=0o700)
        (temp/"file").write_bytes(b"junk")
        unrelated=self.job/"keep";unrelated.mkdir()
        e8.safe_cleanup(self.job)
        self.assertFalse(temp.exists());self.assertTrue(unrelated.exists())
        temp.symlink_to(unrelated,target_is_directory=True)
        with self.assertRaises(ValueError):e8.safe_cleanup(self.job)
        self.assertTrue(unrelated.exists())
    def test_full_orchestration_and_retry_synthetic(self):
        from test_gm_r07_port_profiler import synthetic
        from gaming_import_transfer import record
        _,report,_=synthetic()
        report.update(resource_revision=self.prior["revision"],data_bytes=self.prior["data_bytes"],
                      files=sum(x["kind"]=="file" for x in self.prior["entries"]),
                      directories=sum(x["kind"]=="directory" for x in self.prior["entries"]))
        def build(source,bundle,**kwargs):
            bundle.mkdir(mode=0o700);record(bundle,report,"report.json")
        proof={"verity_verify":"PASS","image_sha256":report["image"]["sha256"]}
        output=self.job/"result"
        with patch.object(e8,"authenticated_context",return_value=(self.spec,self.prior,dict(self.editorial))), \
             patch("gaming_manager_workspace.read",return_value=self.workspace),patch.object(e8,"RESERVE",0), \
             patch("gaming_manager_port_analyzer.analyze_bundle"),patch("gaming_manager_port_tasks.verify_files",return_value=proof), \
             patch.object(sp,"audit_image",return_value={"uncompressed_inodes":False,"uncompressed_data":False,"compressor":"lz4","block_bytes":131072}), \
             patch.object(gb,"build",side_effect=build) as called:
            first=e8.execute(self.req,self.state,output)
            self.assertEqual(e8.execute(self.req,self.state,output),first)
            self.assertEqual(called.call_count,1)
            self.assertEqual(first["editorial"]["description"],"Descripción conservada")
            self.assertEqual(first["classification"],"IDENTICAL_RESOURCES_REPACK")
            self.assertEqual(first["descriptor_draft"]["profiles"].keys(),{sp.NG,sp.NE})
            self.assertFalse(first["transfer"]["authorized"])

    def test_full_real_build_and_resume(self):
        if not all(shutil.which(x,path="/usr/bin:/bin:/usr/sbin:/sbin") for x in ("mksquashfs","unsquashfs","veritysetup")):
            if os.environ.get("GM_R07_B_REQUIRE_REAL")=="1":self.fail("Missing real tools")
            self.skipTest("No real squashfs/verity tools")
        output=self.job/"result"
        with patch.object(e8,"authenticated_context",return_value=(self.spec,self.prior,dict(self.editorial))),              patch("gaming_manager_workspace.read",return_value=self.workspace),patch.object(e8,"RESERVE",0):
            first=e8.execute(self.req,self.state,output)
            self.assertEqual(first["classification"],"IDENTICAL_RESOURCES_REPACK")
            self.assertEqual(first["editorial"]["title"],"Ficha existente")
            self.assertEqual(first["descriptor_draft"]["profiles"].keys(),{sp.NG,sp.NE})
            self.assertEqual(first["image"]["verity_verify"],"PASS")
            self.assertIsNone(first["descriptor_draft"]["profiles"][sp.NG]["background_bytes_s"])
            self.assertFalse(first["transfer"]["authorized"])
            with patch.object(gb,"build",side_effect=AssertionError("rebuild forbidden")):
                self.assertEqual(e8.execute(self.req,self.state,output),first)
            self.assertTrue((self.job/"e8-bundle/game.squashfs").exists())
            self.assertFalse(first["signed"]);self.assertFalse(first["published"])
