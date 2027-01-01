"""GM-R11: genuine signature, preferences, batch recovery and edit CAS."""
import os
from pathlib import Path
import subprocess
from unittest.mock import patch
import unittest
from lib import gaming_catalog as c
from gaming_manager_operations import signed_commit
from gaming_manager_desktop_model import Library
import gaming_manager_preferences as p
import gaming_manager_workspace as ws
import test_r26_gaming_manager_operations as fixture

class Premium(unittest.TestCase):
    setUp=fixture.OperationsTests.setUp
    git=fixture.OperationsTests.git
    prepare=fixture.OperationsTests.prepare
    load=fixture.OperationsTests.load
    scan=fixture.OperationsTests.scan

    def init(self):
        self.prepare()
        self.state=self.root/"jobs"
        self.state.mkdir(mode=0o700)
        self.pointer=ws.activate(self.state,None,self.repo,self.ref,self.key,self.stage,self.db)

    def test_key_and_private_preferences(self):
        self.init()
        doc=dict(p.defaults(),key_directory=str(self.keys))
        self.assertEqual(p.signing_directory(self.keys,self.key),self.keys)
        p.save(self.state,doc)
        self.assertEqual(p.load(self.state),doc)
        self.assertEqual((self.state/p.NAME).stat().st_mode & 0o777,0o600)
        self.assertNotIn("PRIVATE KEY",(self.state/p.NAME).read_text())
        key=self.keys/"navigation-signing.pem"
        key.chmod(0o644)
        with self.assertRaises((ValueError,OSError)):p.signing_directory(self.keys,self.key)
        key.chmod(0o600)
        subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",str(key)],check=True)
        with self.assertRaisesRegex(ValueError,"SIGNING_KEY_MISMATCH"):p.signing_directory(self.keys,self.key)
        (self.state/p.NAME).chmod(0o644)
        with self.assertRaises(ValueError):p.load(self.state)

    def test_real_verified_seal_and_tamper(self):
        self.init()
        lib=self.load();lib.public=self.public
        jid="job-"+"a"*32
        (self.state/jid).mkdir(mode=0o700)
        out=self.state/jid/"result"
        report=signed_commit(lib,lib.manifest["generation"],self.keys,out,self.scan)
        rows={jid:{"action":"seal","status":"DONE","created":1,"workspace":self.pointer}}
        self.assertEqual(p.verified_seal(self.state,rows,lib,self.pointer),report)
        self.assertIsNone(p.verified_seal(self.state,rows,lib,dict(self.pointer,generation="0"*64)))
        (out/"report.json").write_bytes(c.encode(dict(report,commit=self.ref)))
        self.assertIsNone(p.verified_seal(self.state,rows,lib,self.pointer))
        self.assertEqual(ws.read(self.state),self.pointer)
        self.assertEqual(self.git("rev-parse","HEAD").decode().strip(),self.ref)

    def test_durable_batch_scope(self):
        self.init()
        jid="job-"+"b"*32; out=self.state/jid/"result";out.mkdir(parents=True)
        batch=next((self.base/"batches").iterdir())
        (out/"report.json").write_bytes(c.encode({"published":False,"database":str(self.db),"batches":[str(batch)]}))
        rows={jid:{"action":"scrape","status":"DONE","created":1,"workspace":self.pointer}}
        self.assertEqual(p.discover_batches(self.state,rows,self.pointer),[batch])
        self.assertEqual(p.discover_batches(self.state,rows,dict(self.pointer,generation="0"*64)),[])
        self.assertEqual(p.discover_batches(self.state,rows,self.pointer,str(self.base/"batches")),[batch])

    def test_edit_closes_only_on_exact_pointer(self):
        self.init()
        jid="job-"+"c"*32;out=self.state/jid/"result";out.mkdir(parents=True)
        (out/"report.json").write_bytes(c.encode({"candidate":{"generation":self.pointer["generation"]}}))
        self.assertFalse(p.edit_committed(self.state,jid,{"status":"DONE"}))
        self.assertFalse(p.edit_committed(self.state,jid,{"status":"FAILED"}))
        with patch("gaming_manager_workspace.read",return_value=dict(self.pointer,stage=str(out))):
            self.assertTrue(p.edit_committed(self.state,jid,{"status":"DONE"}))
        with patch("gaming_manager_workspace.read",return_value=dict(self.pointer,stage=str(out),generation="0"*64)):
            self.assertFalse(p.edit_committed(self.state,jid,{"status":"DONE"}))

    def test_only_one_frontend(self):
        root=Path(__file__).parents[1]/"tools"
        for name in ("gaming_manager_desktop.py","gaming_manager_ui.py"):
            code=(root/name).read_text()
            self.assertNotIn("tkinter",code)
            self.assertNotIn("ttk.",code)
