"""G3 local signed native candidate, real Ed25519/Git, no live publication."""
import os
from pathlib import Path
import unittest
from unittest.mock import patch
from lib import native_port_manifest as native, gaming_native_catalog as nc, gaming_navigation as nav
from gaming_native_release import prepare, verify_result, latest
from gaming_manager_desktop_model import Jobs
from gaming_manager_workspace import activate, read
from gaming_ubuntu_stage import GitBaseline, validate_baseline
import test_r26_gaming_manager_operations as fixtures

@unittest.skipUnless(os.environ.get("NATIVE_INVENTORY"),"accredited native inventory required")
class NativeRelease(unittest.TestCase):
    setUp=fixtures.OperationsTests.setUp
    git=fixtures.OperationsTests.git
    prepare_library=fixtures.OperationsTests.prepare
    load=fixtures.OperationsTests.load
    scan=fixtures.OperationsTests.scan

    def init(self):
        self.prepare_library()
        p=patch.object(native,"KEY_SHA",native.sha(self.public))
        p.start(); self.addCleanup(p.stop)
        self.lib=self.load(); self.lib.public=self.public
        self.inventory=Path(os.environ["NATIVE_INVENTORY"]).read_bytes()
        self.private=self.keys/"navigation-signing.pem"

    def test_combined_commit_preserves_edits_and_reopens(self):
        self.init()
        state=self.root/"jobs"
        old=activate(state,None,self.repo,self.ref,self.key,self.stage,self.db)
        jid="job-"+"a"*32
        job=state/jid; job.mkdir(mode=0o700)
        result=job/"result"
        report=prepare(self.lib,self.inventory,self.private,result,self.scan,self.ref)
        self.assertEqual(read(state),old)
        self.assertEqual(self.db.read_bytes(),self.before)
        self.assertEqual(self.git("rev-parse","HEAD").decode().strip(),self.ref)
        self.assertEqual(self.git("rev-parse",report["commit"]+"^").decode().strip(),self.ref)
        baseline=GitBaseline(self.repo,report["commit"])
        m,index,resolver=validate_baseline(baseline,self.public)
        self.assertEqual(index["games"],self.lib.games)
        self.assertEqual(resolver["paths"],self.lib.resolver)
        self.assertEqual(m,self.lib.manifest)
        self.assertEqual(verify_result(result,self.lib,self.public),report)
        rows={jid:{"id":jid,"action":"native-release","status":"DONE","created":1}}
        self.assertEqual(latest(state,self.lib,self.public,rows),report)
        self.assertIsNone(latest(state,self.load(False),self.public,rows))
        self.assertFalse(report["published"])
        self.assertEqual(native.authenticate((result/"smg.signed.json").read_bytes(),self.public)["data_bytes"],3385183628)
        (result/"smg.signed.json").write_bytes(b"{}")
        self.assertIsNone(latest(state,self.lib,self.public,rows))

    def test_native_only_and_idempotent(self):
        self.init()
        plain=self.load(False); plain.public=self.public
        out=self.root/"native"
        r=prepare(plain,self.inventory,self.private,out,self.scan,self.ref)
        from gaming_manager_publish import changed
        self.assertEqual(changed(self.repo,self.ref,r["commit"]),{nc.object_path(plain.manifest):"A"})
        self.assertEqual(verify_result(out,plain,self.public),r)

    def test_live_change_and_wrong_parent_block(self):
        self.init()
        with self.assertRaisesRegex(ValueError,"NATIVE_BASE_NOT_REMOTE_HEAD"):
            prepare(self.lib,self.inventory,self.private,self.root/"wrong",self.scan,"0"*40)
        (self.mount/"roms/gba/A.gba").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError,"LIVE_RESOURCES_CHANGED"):
            prepare(self.lib,self.inventory,self.private,self.root/"bad",self.scan,self.ref)

    def test_queue_snapshot_and_workspace_fence(self):
        self.init()
        state=self.root/"jobs"
        activate(state,None,self.repo,self.ref,self.key,self.stage,self.db)
        from gaming_manager_queue import PersistentJobs
        jobs=PersistentJobs(state)
        fields={"dist":self.repo,"ref":self.ref,"public-key":self.key,"state":state,
                "generation":self.lib.manifest["generation"],"stage":self.stage,
                "inventory":Path(os.environ["NATIVE_INVENTORY"]),"signing-key":self.private,"approved":True}
        jid=jobs.submit("native-release",fields)
        self.assertIn("--inventory="+str(state/jid/"native-inventory.json"),__import__("json").loads((state/jid/"command.json").read_text()))
        self.assertEqual((state/jid/"native-inventory.json").read_bytes(),self.inventory)
        self.assertEqual(jobs.rows[jid]["workspace"],read(state))
        # Exercise the durable worker command parser, not just GUI submission.
        jobs.close()
        worker=Jobs(state,persistent=True)
        self.addCleanup(worker.close)
        with patch("gaming_manager_desktop_model.subprocess.Popen") as spawn:
            spawn.return_value.poll.return_value=None
            worker.tick()
            self.assertEqual(worker.active,jid)
            spawn.assert_called_once()
            spawn.return_value.poll.return_value=0
            worker.tick()
            self.assertEqual(worker.rows[jid]["status"],"DONE")
        with self.assertRaisesRegex(ValueError,"WORKSPACE_CHANGED"):
            jobs.submit("native-release",dict(fields,generation="0"*64))
