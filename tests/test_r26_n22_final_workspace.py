"""Tests with genuine signed synthetic navigation and persistent queue."""
from pathlib import Path
import unittest
import subprocess
from unittest.mock import patch

from lib import gaming_catalog as c
from gaming_manager_desktop_model import Jobs
from gaming_manager_queue import PersistentJobs
from gaming_manager_operations import edit_candidate
import gaming_manager_workspace as ws
import test_r26_gaming_manager_desktop as fixtures


class WorkspaceTests(unittest.TestCase):
    setUp = fixtures.LibraryTests.setUp
    git = fixtures.LibraryTests.git
    prepare = fixtures.LibraryTests.prepare

    def init(self):
        self.prepare()
        self.state = self.root / "queue"
        self.old = ws.activate(self.state,None,self.repo,self.ref,self.key,self.stage,self.db)

    def test_edit_completed_without_gui_and_reopen(self):
        self.init()
        gui=PersistentJobs(self.state)
        request=self.root/"request.json"
        request.write_bytes(c.encode({"game":self.gid,"changes":{"title":"First correction"},"images":{}}))
        fields={k:self.old[k] for k in ("dist","ref","public-key","stage","generation")}
        jid=gui.submit("edit",{**fields,"request":request,"request-sha256":c.digest(request.read_bytes())})
        stale=gui.submit("edit",{**fields,"request":request,"request-sha256":c.digest(request.read_bytes())})
        gui.close()
        worker=Jobs(self.state,persistent=True)
        try:
            # Queue ordering is not guaranteed by UUID. Force known order.
            from gaming_manager_desktop_model import json_at
            worker.pending=[(j,json_at(self.state/j,"command.json")) for j in (jid,stale)]
            real_popen=subprocess.Popen
            from unittest.mock import Mock
            launch=Mock()
            launch.poll.return_value=0
            calls=[]
            def spawn(cmd,*args,**kwargs):
                if len(cmd)<2 or not str(cmd[1]).endswith("gaming_manager_operations.py"): return real_popen(cmd,*args,**kwargs)
                calls.append(cmd)
                return launch
            with patch("gaming_manager_desktop_model.subprocess.Popen",side_effect=spawn):
                worker.tick()
                lib=fixtures.LibraryTests.load(self); lib.public=self.public
                edit_candidate(lib,self.gid,self.old["generation"],{"title":"First correction"},{},self.state/jid/"result")
                worker.tick()
                self.assertEqual(worker.rows[jid]["status"],"DONE")
                self.assertEqual(worker.rows[stale]["status"],"FAILED")
                self.assertEqual(len(calls),1)
        finally:
            worker.close()
        new=ws.read(self.state)
        self.assertNotEqual(new["generation"],self.old["generation"])
        self.assertEqual(new["stage"],str(self.state/jid/"result"))
        self.assertEqual(PersistentJobs(self.state).rows[jid]["status"],"DONE")
        from gaming_manager_desktop_model import Library
        actual=Library.load(new["dist"],new["ref"],new["public-key"],new["stage"],new["database"])
        self.assertEqual(actual.games[self.gid]["title"],"First correction")
        with self.assertRaisesRegex(ValueError,"WORKSPACE_CHANGED"):
            ws.choose(self.state,self.old,stage=self.stage)
        self.assertEqual(ws.read(self.state),new)

    def test_invalid_candidate_does_not_replace_pointer(self):
        self.init()
        invalid=self.root/"invalid"
        invalid.mkdir()
        with self.assertRaises((ValueError,OSError)):
            ws.choose(self.state,self.old,stage=str(invalid))
        self.assertEqual(ws.read(self.state),self.old)

    def test_corrupt_pointer_fails_closed(self):
        self.init()
        (self.state/ws.NAME).write_bytes(b"bad")
        with self.assertRaises(ValueError):
            ws.read(self.state)

    def test_database_and_signed_reference_part_of_cas(self):
        self.init()
        new=ws.choose(self.state,self.old,database="")
        self.assertEqual(new["generation"],self.old["generation"])
        self.assertNotEqual(new,self.old)
        with self.assertRaisesRegex(ValueError,"WORKSPACE_CHANGED"):
            ws.choose(self.state,self.old,database="")


    def test_recover_to_permanent_path_and_repeat(self):
        self.prepare()
        lib=fixtures.LibraryTests.load(self); lib.public=self.public
        output=self.root/"latest"
        edit_candidate(lib,self.gid,lib.manifest["generation"],{"title":"Recovered title"},{},output)
        state=self.root/"permanent"
        doc=ws.recover(state,self.repo,self.ref,self.key,output,self.db,self.stage,1,1)
        self.assertTrue(Path(doc["stage"]).is_relative_to(state))
        self.assertEqual(Path(doc["database"]),state/"editorial.sqlite3")
        self.assertTrue(output.exists())
        self.assertEqual(ws.recover(state,self.repo,self.ref,self.key,output,self.db,self.stage,1,1),doc)
        self.assertEqual(ws.read(state),doc)


class MountRecipeTests(unittest.TestCase):
    def test_exact_crypt_mount_rewrite(self):
        from types import SimpleNamespace
        from gaming_manager_mount import readonly_args, REMOTE
        binding=SimpleNamespace(binary="/usr/local/bin/rclone", mount=Path("/home/ubuntu/GamingCloud"),config=Path("/home/ubuntu/.config/rclone/account3.conf"),
                                cache_dir=Path("/home/ubuntu/.cache/rclone/gaming"),cache_mode="full")
        args=[binding.binary,"mount",REMOTE,str(binding.mount),"--config="+str(binding.config),
              "--cache-dir="+str(binding.cache_dir),"--vfs-cache-mode=full","--vfs-write-back=5s","--transfers=4"]
        new=readonly_args(args,binding)
        self.assertIn("--read-only",new)
        self.assertIn("--vfs-cache-mode=off",new)
        self.assertNotIn("--vfs-write-back=5s",new)
        self.assertEqual(new[:4],args[:4])
        self.assertIn("--transfers=4",new)
        with self.assertRaisesRegex(ValueError,"MOUNT_OPTION_UNSUPPORTED"):
            readonly_args(args+["--onedrive-token=SECRET"],binding)

    def test_mount_transition_rollback(self):
        import os
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from unittest.mock import Mock
        import gaming_manager_mount as mm
        with TemporaryDirectory() as tmp:
            home=Path(tmp)
            bind=SimpleNamespace(mount=home/"mount",config=home/"rclone.conf",cache_dir=home/"cache",
                                 pid=os.getpid(),readonly=False,cache_mode="full",account="same",check=Mock(),
                                 binary="/usr/local/bin/rclone",binary_identity=(1,2,3,4,5))
            new=SimpleNamespace(mount=bind.mount,config=bind.config,readonly=True,cache_mode="off",account="different")
            def cmd(*args):
                return str(bind.pid) if args[0]=="show" else ""
            with patch.object(mm.Path,"home",return_value=home), patch.object(mm,"STATE",home/"lease"), \
                 patch.object(mm,"discover",return_value=bind), patch.object(mm,"settle",side_effect=[new,bind]), \
                 patch.object(mm,"readonly_args",return_value=[bind.binary,"mount",mm.REMOTE,str(bind.mount),"--read-only"]), \
                 patch.object(mm,"systemctl",side_effect=cmd) as ctl, \
                 patch.object(mm,"system_control",return_value="0"), \
                 patch.object(mm,"require_stable_mount"), \
                 patch.object(mm,"preflight",return_value={"inventory_match":True,"cache_observation":"NO_DIRTY_METADATA_OBSERVED"}), \
                 patch.object(mm,"cache_observation",return_value=("NO_DIRTY_METADATA_OBSERVED",0)), \
                 patch.object(mm,"DirectRead"), patch.object(mm,"direct_inventory",return_value={"roms/gba/A":1}):
                with self.assertRaisesRegex(ValueError,"ACCOUNT_CHANGED"):
                    mm.switch(confirmed=True)
            self.assertFalse((home/".config/systemd/user/gaming-cloud.service.d/90-masqelec-producer-ro.conf").exists())
            calls=[x.args for x in ctl.call_args_list]
            self.assertEqual(calls.count(("stop",mm.UNIT)),2)
            self.assertEqual(calls.count(("start",mm.UNIT)),2)

    def test_mount_transition_refuses_unconfirmed(self):
        import gaming_manager_mount as mm
        with patch.object(mm,"discover") as observe:
            with self.assertRaisesRegex(ValueError,"EXPLICIT_NO_WRITERS"):
                mm.switch()
            observe.assert_not_called()
