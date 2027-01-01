"""Resumable unsigned flow: local Git fixtures and mocked external operations."""
import unittest
from unittest.mock import patch
from pathlib import Path
from types import SimpleNamespace
import sqlite3

from lib import gaming_catalog as c
from gaming_manager import build_candidate
from gaming_manager_operations import edit_candidate
from gaming_import import plan
from gaming_import_transfer import fingerprint, record
from gaming_manager_desktop_model import Jobs
from gaming_manager_selected import check_scrape_mount
import gaming_manager_import_flow as flow
import gaming_manager_workspace as ws
import test_r26_gaming_manager_operations as operations

class FlowTests(unittest.TestCase):
    setUp=operations.OperationsTests.setUp
    git=operations.OperationsTests.git
    prepare=operations.OperationsTests.prepare
    scan=operations.OperationsTests.scan
    load=operations.OperationsTests.load

    def setup_flow(self):
        self.prepare()
        pin=patch.object(flow,"binding_pin",return_value="a"*64);pin.start();self.addCleanup(pin.stop)
        self.state=self.root/"state-flow"
        self.pointer=ws.activate(self.state,None,self.repo,self.ref,self.key,self.stage,self.db)
        self.req={"mode":"new","workspace":self.pointer,"worker":str(self.root/"gamingcloud-worker.py"),
                  "plan":"","sha256":"","limit":5,"approved":True}
        self.out=self.root/"flow"
    def added(self):
        (self.mount/"roms/gba/B.gba").write_bytes(b"new")
        stage=self.root/"added"
        build_candidate(self.baseline,self.public,self.scan,stage,previous_stage=self.stage)
        self.pointer=ws.choose(self.state,self.pointer,stage=str(stage))
        self.req["workspace"]=self.pointer
        return flow.eligible(self.pointer,None,5)[0]
    def scrape(self,lib,expected,gid,query,worker,out,*,automatic):
        assert automatic and query is None
        out.mkdir(mode=0o700)
        r=edit_candidate(lib,gid,expected,{"title":"Imported B","rating":0.8},{},out/"candidate")
        record(out,{"game":gid,"previous_generation":expected,"published":False,"candidate":r["candidate"]},"report.json")
    def test_existing_new_rom_retry_and_metadata(self):
        self.setup_flow();gid=self.added()
        # Prior failed scraping status does not suppress recovery.
        with sqlite3.connect(self.db) as db:
            rev=flow.load_library(self.pointer).games[gid]["resource_revision"]
            db.execute("INSERT INTO jobs VALUES (?,?,?,?)",(gid,rev,"","INCOMPLETE"))
        before=self.db.read_bytes()
        with patch.object(flow,"selected_scrape",side_effect=ValueError("SCRAPER_PROVIDER_PROCESS_FAILED")):
            with self.assertRaisesRegex(ValueError,"SCRAPER_PROVIDER"): flow.run(self.state,self.req,self.out)
        with patch.object(flow,"selected_scrape",side_effect=self.scrape) as scrape:
            r=flow.run(self.state,self.req,self.out)
            self.assertEqual(r["completed"],[gid])
            self.assertEqual(flow.run(self.state,self.req,self.out),r)
            scrape.assert_called_once()
        active=flow.load_library(ws.read(self.state))
        self.assertEqual(active.games[gid]["title"],"Imported B")
        self.assertEqual(active.games[self.gid],self.load().games[self.gid])
        self.assertEqual(self.db.read_bytes(),before)
    def test_import_resume_does_not_repeat_verified_transfer(self):
        self.setup_flow()
        source=self.root/"flow-source";source.mkdir()
        (source/"B.gba").write_bytes(b"new")
        doc=plan(source,self.mount,"gba")
        data=self.root/"plan.json";data.write_bytes(c.encode(doc))
        self.req.update(mode="import",plan=str(data),sha256=fingerprint(doc))
        def transfer(path,sha,probe,out):
            (self.mount/"roms/gba/B.gba").write_bytes(b"new")
            out.mkdir(mode=0o700)
            record(out,{"plan_sha256":sha,"publication_authorized":False,"files":{
                r["destination"]:{"status":"VERIFIED","bytes":r["size"],"sha256":r["sha256"]} for r in doc["files"]}})
        def catalog(pointer,out):
            return build_candidate(self.baseline,self.public,self.scan,out,previous_stage=Path(pointer["stage"]))
        with patch.object(flow,"import_plan",side_effect=transfer) as transfer_mock:
            with patch.object(flow,"catalogue",side_effect=ValueError("INVENTORY_UNAVAILABLE")):
                with self.assertRaisesRegex(ValueError,"INVENTORY_UNAVAILABLE"):flow.run(self.state,self.req,self.out)
            with patch.object(flow,"catalogue",side_effect=catalog),patch.object(flow,"selected_scrape",side_effect=self.scrape):
                r=flow.run(self.state,self.req,self.out)
            transfer_mock.assert_called_once()
        self.assertEqual(len(r["completed"]),1)
        self.assertEqual(len(flow.load_library(ws.read(self.state)).games),2)
    def test_activation_checkpoint_recovery(self):
        self.setup_flow();gid=self.added()
        original=ws.activate
        def crash(*args,**kwargs):
            result=original(*args,**kwargs)
            raise RuntimeError("interrupted after CAS")
        with patch.object(flow,"selected_scrape",side_effect=self.scrape) as scrape:
            with patch.object(ws,"activate",side_effect=crash):
                with self.assertRaises(RuntimeError):flow.run(self.state,self.req,self.out)
            r=flow.run(self.state,self.req,self.out)
            scrape.assert_called_once()
        self.assertEqual(r["completed"],[gid])
    def test_binding_changed_blocks_recovery(self):
        self.setup_flow();self.added()
        with patch.object(flow,"selected_scrape",side_effect=ValueError("STOP")):
            with self.assertRaises(ValueError):flow.run(self.state,self.req,self.out)
        with patch.object(flow,"binding_pin",return_value="b"*64),patch.object(flow,"selected_scrape") as scrape:
            with self.assertRaisesRegex(ValueError,"FLOW_MOUNT_BINDING_CHANGED"):flow.run(self.state,self.req,self.out)
            scrape.assert_not_called()
    def test_pointer_changed_blocks(self):
        self.setup_flow();self.added()
        with patch.object(flow,"selected_scrape",side_effect=ValueError("STOP")):
            with self.assertRaises(ValueError):flow.run(self.state,self.req,self.out)
        ws.choose(self.state,self.pointer,stage=str(self.stage))
        with patch.object(flow,"selected_scrape") as scrape:
            with self.assertRaisesRegex(ValueError,"WORKSPACE_CHANGED"):flow.run(self.state,self.req,self.out)
            scrape.assert_not_called()
    def test_no_match_review_and_queue_approval(self):
        self.setup_flow();gid=self.added()
        jobs=Jobs(self.state)
        fields={k:v for k,v in self.req.items() if k!="workspace"}
        try:
            with self.assertRaises(ValueError):jobs.submit("import-flow",{**fields,"approved":False})
            jid=jobs.submit("import-flow",fields);jobs.cancel(jid)
            snapshot=c.decode((self.state/jid/"flow-request.json").read_bytes())
            self.assertEqual(snapshot,self.req)
        finally:jobs.close()
        with patch.object(flow,"selected_scrape",side_effect=ValueError("SCRAPER_NO_MATCH")):
            r=flow.run(self.state,self.req,self.out)
        self.assertEqual(r["review"],[{"game":gid,"reason":"SCRAPER_NO_MATCH"}])
        self.assertEqual(r["completed"],[])
    def test_mount_binding_change_is_not_ignored(self):
        path="roms/gba/A.gba"; root=self.mount/"roms"
        binding=SimpleNamespace(mount=self.mount)
        with patch("gaming_manager_selected.require_stable_mount") as stable:
            check_scrape_mount(binding,root,path)
            self.assertEqual(stable.call_count,2)
            stable.side_effect=ValueError("MOUNT_OR_ACCOUNT_CHANGED")
            with self.assertRaisesRegex(ValueError,"MOUNT_OR_ACCOUNT_CHANGED"):check_scrape_mount(binding,root,path)
        with patch("gaming_manager_selected.require_stable_mount"),patch.object(Path,"read_text",return_value=f"1 0 0:1 / {root} rw - tmpfs none rw"):
            with self.assertRaisesRegex(ValueError,"SCRAPE_NESTED_MOUNT"):check_scrape_mount(binding,root,path)

if __name__=="__main__":unittest.main()
