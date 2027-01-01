"""Automatic qualification uses only synthetic local rclone in regression tests."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from gaming_import import plan
from gaming_import_transfer import fingerprint, record
from gaming_manager_desktop_model import Jobs, command
import gaming_manager_operations as op
import gaming_remote_qualification as q
import test_gaming_remote_qualification as probe_fixture

class AutoProbeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state=Path(self.tmp.name)/"state"
        self.state.mkdir(mode=0o700)
        self.binding=SimpleNamespace(account="test")
        self.digest="a"*64
        self.stable=patch.object(op,"require_stable_mount").start()
        self.preflight=patch.object(op,"preflight",return_value={"inventory_match":True}).start()
        self.prepare=patch.object(op,"probe_prepare",return_value="STAGED").start()
        self.resume=patch.object(op,"probe_resume",return_value="PASS").start()
        self.qualified=patch.object(op,"qualified").start()
        self.addCleanup(patch.stopall)

    def test_fresh_not_cached(self):
        one=op.automatic_probe(self.binding,self.digest,self.state)
        two=op.automatic_probe(self.binding,self.digest,self.state)
        self.assertNotEqual(one,two)
        self.assertEqual(self.prepare.call_count,2)
        self.assertEqual(self.resume.call_count,2)
        self.assertEqual(self.preflight.call_count,2)

    def test_interruption_before_receipt_same_namespace(self):
        self.prepare.side_effect=OSError("interrupted")
        with self.assertRaises(OSError):
            op.automatic_probe(self.binding,self.digest,self.state)
        first=self.prepare.call_args.args[1]
        self.prepare.side_effect=None
        self.assertEqual(op.automatic_probe(self.binding,self.digest,self.state),first)
        self.assertEqual(self.prepare.call_args.args[1],first)

    def test_interruption_after_receipt_resume(self):
        self.resume.side_effect=OSError("interrupted")
        with self.assertRaises(OSError):
            op.automatic_probe(self.binding,self.digest,self.state)
        first=self.prepare.call_args.args[1]
        directory=self.state/first;directory.mkdir(mode=0o700)
        record(directory,{"schema":1,"id":first,"account":"test","status":"STAGED"})
        self.resume.side_effect=None
        self.assertEqual(op.automatic_probe(self.binding,self.digest,self.state),first)
        self.prepare.assert_called_once()

    def test_bad_inventory_and_account(self):
        self.preflight.return_value={"inventory_match":False}
        with self.assertRaisesRegex(ValueError,"PROBE_PREFLIGHT_BLOCKED"):
            op.automatic_probe(self.binding,self.digest,self.state)
        self.prepare.assert_not_called()
        self.preflight.return_value={"inventory_match":True}
        op.automatic_probe(self.binding,self.digest,self.state)
        self.binding.account="other"
        with self.assertRaisesRegex(ValueError,"AUTO_PROBE_JOURNAL_INVALID"):
            op.automatic_probe(self.binding,self.digest,self.state)
        self.prepare.assert_called_once()

    def test_failed_probe_does_not_transfer(self):
        root=Path(self.tmp.name)
        source=root/"source";source.mkdir();(source/"test.iso").write_bytes(b"synthetic")
        mount=root/"mount";mount.mkdir()
        doc=plan(source,mount,"psp")
        self.binding.mount=mount
        with patch.object(op,"exact_plan",return_value=doc), patch.object(op,"discover",return_value=self.binding), \
             patch.object(op,"STATE",self.state), patch.object(op,"automatic_probe",side_effect=ValueError("PROBE_FAILED")), \
             patch.object(op,"execute") as execute:
            with self.assertRaisesRegex(ValueError,"PROBE_FAILED"):
                op.import_plan(root/"plan.json",fingerprint(doc),None,root/"result")
            execute.assert_not_called()

    def test_queue_snapshot_no_manual_probe(self):
        root=Path(self.tmp.name);source=root/"src";source.mkdir()
        (source/"test.iso").write_bytes(b"synthetic");mount=root/"mount";mount.mkdir()
        doc=plan(source,mount,"psp");sha=fingerprint(doc)
        path=root/"plan.json";path.write_bytes(op.c.encode(doc))
        jobs=Jobs(root/"jobs")
        fields={"plan":path,"sha256":sha,"approved":True}
        try:
            cmd=command("import",fields,root/"result")
            self.assertNotIn("--probe", " ".join(cmd))
            jid=jobs.submit("import",fields)
            path.write_bytes(b"{}")
            self.assertEqual(op.exact_plan(jobs.state/jid/"plan.json",sha),doc)
            self.assertIn("--confirm-exclusive-account-writer",cmd)
            with self.assertRaises(ValueError):
                command("import",dict(fields,approved=False),root/"result")
            jobs.cancel(jid)
        finally:
            jobs.close()

class LocalProbe(unittest.TestCase):
    def test_real_synthetic_rclone_fresh_flow(self):
        # Reuse the already qualified local-only adapter; never OneDrive.
        if not __import__("shutil").which("rclone"):
            self.skipTest("local rclone required")
        fixture=probe_fixture.RealProbeTests("test_no_authorization")
        fixture.setUp()
        try:
            with patch.object(op,"require_stable_mount"), patch.object(op,"preflight",return_value={"inventory_match":True}), \
                 patch.object(op,"qualified",side_effect=lambda b,j: self.assertEqual(q.probe_resume(b,j,fixture.state,authorized=True),"PASS")):
                job=op.automatic_probe(fixture.binding,"b"*64,fixture.state)
                self.assertEqual(q.probe_resume(fixture.binding,job,fixture.state,authorized=True),"PASS")
                self.assertEqual(list(fixture.dest.iterdir()),[])
        finally:
            fixture.doCleanups()
