"""N22 genuine signed catalog, local manifest and Git transaction fixtures."""
from contextlib import contextmanager
from pathlib import Path
import tempfile
import shutil
from gaming_import import plan
from gaming_import_transfer import Rclone,execute,fingerprint,validate
import time
import unittest
from unittest.mock import patch
from lib import gaming_catalog as c, gaming_navigation as nav, gaming_download_manifest as m
from gaming_manager_batch import batch
from gaming_manager_publish import prepare_commit, publish, BRANCH
from gaming_manager_operations import signed_commit
from gaming_manager_desktop_model import Jobs, command
from gaming_manager_queue import PersistentJobs
from gaming_ubuntu_stage import GitBaseline, validate_baseline
from gaming_ubuntu_download import manifest_path
import test_r26_gaming_manager_operations as old

class N22Tests(unittest.TestCase):
    setUp=old.OperationsTests.setUp
    git=old.OperationsTests.git
    prepare=old.OperationsTests.prepare
    load=old.OperationsTests.load
    scan=old.OperationsTests.scan

    def source(self):
        class Fixture:
            reads=0
            def identity(inner,path):
                s=(self.mount/path).stat()
                return s.st_dev,s.st_ino,s.st_size,s.st_ctime_ns,s.st_mtime_ns
            @contextmanager
            def open(inner,path,identity):
                inner.reads+=1
                with (self.mount/path).open("rb") as stream: yield stream
        return Fixture()

    def sealed(self):
        self.prepare()
        lib=self.load(); lib.public=self.public
        return signed_commit(lib,lib.manifest["generation"],self.keys,self.root/"sealed",self.scan)["commit"]

    def test_batch_resume_and_cache(self):
        src=self.source()
        private=(self.keys/"navigation-signing.pem").read_bytes()
        dest=self.root/"batch"
        first=batch(self.baseline,self.public,None,src,dest,private=private,cache=self.root/"cache")
        self.assertEqual(first["counts"],{"GENERATED":1})
        self.assertEqual(src.reads,1)
        second=batch(self.baseline,self.public,None,src,dest,private=private,cache=self.root/"cache")
        self.assertEqual(second["counts"],{"REUSED_CACHE":1})
        self.assertEqual(src.reads,1)
        self.assertEqual(m.authenticate((dest/manifest_path(self.gid)).read_bytes(),self.public).body["game_id"],self.gid)
        (self.mount/"roms/gba/A.gba").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError,"CONTENT_CHANGED"):
            batch(self.baseline,self.public,None,src,dest,private=private,cache=self.root/"cache")

    def test_unsigned_cannot_publish(self):
        candidate=self.sealed()
        out=self.root/"batch"
        batch(GitBaseline(self.repo,candidate),self.public,None,self.source(),out)
        dest=self.root/"publication"; dest.mkdir()
        with self.assertRaisesRegex(ValueError,"BATCH_NOT_BOUND"):
            prepare_commit(self.repo,self.ref,candidate,self.public,None,self.source(),self.scan,dest,out)

    def test_atomic_local_transaction_and_remote_race(self):
        candidate=self.sealed()
        out=self.root/"batch"
        private=(self.keys/"navigation-signing.pem").read_bytes()
        batch(GitBaseline(self.repo,candidate),self.public,None,self.source(),out,private=private)
        dest=self.root/"pub"; dest.mkdir()
        report=prepare_commit(self.repo,self.ref,candidate,self.public,None,self.source(),self.scan,dest,out)
        self.assertFalse(report["published"])
        self.assertEqual(report["manifests_changed"],1)
        final=GitBaseline(self.repo,report["commit"])
        self.assertEqual(validate_baseline(final,self.public)[0]["revision"],16)
        m.authenticate(final.read(manifest_path(self.gid),m.MAX_MANIFEST),self.public)
        self.assertEqual(self.git("rev-parse","HEAD").decode().strip(),self.ref)
        import subprocess
        bare=self.root/"remote.git"
        subprocess.run(["git","init","--bare","-q",str(bare)],check=True)
        self.git("remote","add","origin",str(bare))
        self.git("push","origin",self.ref+":"+BRANCH)
        with patch("gaming_manager_publish.check_origin"):
            result=publish(self.repo,report)
            self.assertTrue(result["published"])
            self.assertTrue(publish(self.repo,report)["published"])
            with self.assertRaisesRegex(ValueError,"REMOTE_HEAD_CHANGED"):
                publish(self.repo,dict(report,commit="a"*40))

    def test_queue_keeps_jobs_after_gui_close(self):
        # A harmless pinned command is mocked at launch. Real queue records
        # and server restart handling, no provider or subprocess invocation.
        state=self.root/"queue"
        cli=PersistentJobs(state)
        jid=cli.submit("plan",{"source":self.mount})
        cli.close()
        worker=Jobs(state,persistent=True)
        with patch("gaming_manager_desktop_model.subprocess.Popen") as pop:
            pop.return_value.poll.return_value=0
            worker.tick(); self.assertEqual(worker.active,jid)
            worker.tick()
            self.assertEqual(worker.rows[jid]["status"],"DONE")
        worker.close()
        self.assertEqual(PersistentJobs(state).rows[jid]["status"],"DONE")

    @unittest.skipUnless(shutil.which("rclone"),"local rclone required")
    def test_port_import_order_and_replay(self):
        src=self.root/"port-input"
        data=src/"ports/example/resource.bin"
        launcher=src/"ports_scripts/example.sh"
        data.parent.mkdir(parents=True)
        launcher.parent.mkdir(parents=True)
        data.write_bytes(b"synthetic data")
        launcher.write_bytes(b"#!/bin/sh\nexit 0\n")
        dest=self.root/"port-remote"; dest.mkdir()
        doc=plan(src,dest,"ports")
        self.assertEqual([r["destination"] for r in doc["files"]],
                         ["ports/example/resource.bin","ports_scripts/example.sh"])
        bad=dict(doc,files=list(reversed(doc["files"])))
        with self.assertRaises(ValueError): validate(bad)
        remote=Rclone(dest,"/dev/null",binary=shutil.which("rclone"))
        promote=remote.promote
        def verify(staging,path):
            if path.startswith("ports_scripts/"):
                self.assertEqual((dest/"ports/example/resource.bin").read_bytes(),data.read_bytes())
            return promote(staging,path)
        remote.promote=verify
        for _ in range(2):
            execute(doc,fingerprint(doc),self.root/"transfer-state",remote,authorized=True)
        self.assertEqual((dest/"ports_scripts/example.sh").read_bytes(),launcher.read_bytes())
        self.assertTrue(data.exists())

    def test_command_publication_requires_approval(self):
        fields={"dist":self.repo,"ref":self.ref,"parent":self.ref,"public-key":self.keys/"navigation-public.pem"}
        with self.assertRaisesRegex(ValueError,"EXPLICIT_PUBLISH"):
            command("publish",fields,self.root/"output")
        cmd=command("publish",dict(fields,approved=True),self.root/"out")
        self.assertIn("--authorize-publish",cmd)
        self.assertNotIn("publish",cmd[2:])

if __name__=="__main__": unittest.main()
