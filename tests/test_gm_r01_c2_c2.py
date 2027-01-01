"""Specific regressions; no real mount, network, or active workspace."""
import sqlite3
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock

import gaming_manager_mount as mount
import gaming_manager_editorial_db as editorial
from gaming_manager_desktop_model import Library, command
from gaming_manager_workspace import check_submission


class EditorialTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.a, self.b = self.root / "a.sqlite3", self.root / "b.sqlite3"
        for path in (self.a, self.b):
            with sqlite3.connect(path) as db:
                db.execute("CREATE TABLE jobs (id TEXT PRIMARY KEY, status TEXT)")
                db.execute("CREATE TABLE worker_receipts (id TEXT PRIMARY KEY, digest TEXT)")
                db.execute("INSERT INTO jobs VALUES ('one','READY')")
                db.execute("INSERT INTO worker_receipts VALUES ('one','receipt')")
    def test_equal_snapshots_and_preserve_sources(self):
        before = self.a.read_bytes(), self.b.read_bytes()
        editorial.snapshot(self.a, self.root / "backup-a")
        editorial.snapshot(self.b, self.root / "backup-b")
        self.assertTrue(editorial.compare(self.root / "backup-a", self.root / "backup-b")["identical"])
        self.assertEqual(before, (self.a.read_bytes(), self.b.read_bytes()))
    def test_equal_counts_but_different_receipt(self):
        with sqlite3.connect(self.b) as db:
            db.execute("UPDATE worker_receipts SET digest='other'")
        result = editorial.compare(self.a, self.b)
        self.assertFalse(result["identical"])
        self.assertEqual(result["tables"]["worker_receipts"]["manager_only"], 1)
    def test_schema_mismatch(self):
        with sqlite3.connect(self.b) as db:
            db.execute("ALTER TABLE jobs ADD COLUMN extra TEXT")
        self.assertFalse(editorial.compare(self.a,self.b)["identical"])
    def test_worker_base_requires_explicit_canonical(self):
        base = self.root / "runtime"
        db = base / "state/editorial.sqlite3"
        db.parent.mkdir(parents=True)
        db.touch()
        with patch.object(editorial, "runtime_db", return_value=db):
            self.assertEqual(editorial.worker_base(db), base)
            for wrong in (None, self.a):
                with self.assertRaisesRegex(ValueError, "NOT_RECONCILED"):
                    editorial.worker_base(wrong)
    def test_reconcile_conflict_never_activates(self):
        state=self.root/"manager"; state.mkdir()
        runtime=self.root/"runtime/state"; runtime.mkdir(parents=True)
        local=state/"editorial.sqlite3"; self.a.rename(local)
        remote=runtime/"editorial.sqlite3"; self.b.rename(remote)
        audit=self.root/"audit"; audit.mkdir(mode=0o700)
        with sqlite3.connect(remote) as db:
            db.execute("UPDATE jobs SET status='INCOMPLETE'")
        before=(local.read_bytes(),remote.read_bytes())
        with patch.object(editorial,"STATE",self.root/"lease"), patch.object(editorial,"runtime_db",return_value=remote), \
             patch.object(editorial.workspace,"read",return_value={"database":str(local)}), \
             patch.object(editorial.workspace,"choose") as choose:
            result=editorial.reconcile(state,audit,activate=True)
            self.assertFalse(result["identical"])
            self.assertFalse(result["activated"])
            choose.assert_not_called()
        self.assertEqual(before,(local.read_bytes(),remote.read_bytes()))
        self.assertTrue((audit/"manager.sqlite3").is_file())
        self.assertTrue((audit/"worker.sqlite3").is_file())

    def test_native_state_ignores_rom_receipts(self):
        lib = Library({}, {"port":{"title":"Port","platform":"ports","images":{}}, "rom":{"title":"ROM","resource_revision":"x","platform":"nes","images":{}}}, {"rom":"roms/a"},
                      {"port":("x","x","READY"), "rom":("x","x","READY")}, None, None, None)
        self.assertEqual(lib.counts(), {"NATIVE":1,"INCOMPLETE":1})
        self.assertEqual(lib.select(state="NATIVE"), ["port"])
    def test_workspace_db_fence_and_cli(self):
        fields = {"dist":"/d","ref":"ref","public-key":"/k","stage":"/s","generation":"g",
                  "worker":"/worker","limit":"1","approved":True}
        old = {**fields,"database":str(self.a)}
        with patch("gaming_manager_workspace.read",return_value=old):
            with self.assertRaisesRegex(ValueError, "DATABASE_CHANGED"):
                check_submission(self.root,"scrape",{**fields,"database":str(self.b)})
            self.assertEqual(check_submission(self.root,"scrape",{**fields,"database":str(self.a)}),old)
        self.assertIn("--database="+str(self.a),command("scrape",{**fields,"database":str(self.a)},self.root))


class MountTests(unittest.TestCase):
    def test_owner_system_not_residual_user(self):
        binding = SimpleNamespace(pid=2835)
        with patch.object(mount, "systemctl", return_value="0"), patch.object(mount,"system_control",return_value="2835"):
            self.assertEqual(mount.owner(binding)[0],"system")
            binding.readonly=False; binding.cache_mode="full"
            with patch.object(mount,"discover",return_value=binding), patch.object(mount,"preflight") as pre:
                with self.assertRaisesRegex(ValueError,"ADMIN_AUTHORIZATION_REQUIRED"):
                    mount.switch(confirmed=True)
                pre.assert_not_called()
    def test_ambiguous_owner_refused(self):
        with patch.object(mount,"systemctl",return_value="123"), patch.object(mount,"system_control",return_value="123"):
            with self.assertRaisesRegex(ValueError,"PID_MISMATCH"):
                mount.owner(SimpleNamespace(pid=123))


    def test_restore_rw_only_exact_dropin(self):
        import os
        with tempfile.TemporaryDirectory() as tmp:
            home=Path(tmp)
            ro=SimpleNamespace(pid=os.getpid(),readonly=True,cache_mode="off",mount=home/"mount",
                               config=home/"config",cache_dir=home/"cache",account="same",check=Mock(),
                               binary="/usr/local/bin/rclone",binary_identity=(1,2,3,4,5))
            rw=SimpleNamespace(**{**vars(ro),"readonly":False,"cache_mode":"full"})
            cmd=[ro.binary,"mount",mount.REMOTE,str(ro.mount),"--read-only"]
            conf=home/".config/systemd/user"/(mount.UNIT+".d")
            conf.mkdir(parents=True)
            drop=conf/"90-masqelec-producer-ro.conf"
            data=("[Service]\nExecStart=\nExecStart="+" ".join(cmd)+"\n").encode()
            ctl=Mock()
            with patch.object(mount.Path,"home",return_value=home), \
                 patch.object(mount,"STATE",home/"lease"), patch.object(mount,"discover",return_value=ro), \
                 patch.object(mount,"owner",return_value=("user",ctl)), patch.object(mount,"readonly_args",return_value=cmd), \
                 patch.object(mount,"settle",return_value=rw), patch.object(mount,"require_stable_mount"), \
                 patch.object(mount,"preflight",return_value={"inventory_match":True,"cache_observation":"OFF_NO_DISK_CACHE"}), \
                 patch.object(mount,"DirectRead"), patch.object(mount,"direct_inventory",return_value={"roms/a":1}):
                drop.write_bytes(b"not managed")
                with self.assertRaisesRegex(ValueError,"DROPIN_MISSING_OR_CHANGED"):
                    mount.switch(confirmed=True,restore=True)
                ctl.assert_not_called()
                drop.write_bytes(data)
                self.assertEqual(mount.switch(confirmed=True,restore=True),"READWRITE_CACHE_FULL")
                self.assertFalse(drop.exists())
                ctl.assert_any_call("stop",mount.UNIT)
                ctl.assert_any_call("start",mount.UNIT)


class DesktopTests(unittest.TestCase):
    def test_candidate_no_overwrite(self):
        from gaming_manager_gnome import write_entry
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            launcher=root/"manager"; launcher.write_text("#!/bin/sh\n"); launcher.chmod(0o700)
            target=root/"manager.desktop"
            with patch("gaming_manager_gnome.subprocess.run") as validator:
                write_entry(target,launcher)
                self.assertIn(f'Exec="{launcher}"',target.read_text())
                validator.assert_called_once()
                target.write_text("existing custom entry")
                with self.assertRaises(FileExistsError):
                    write_entry(target,launcher)
                self.assertEqual(target.read_text(),"existing custom entry")


if __name__ == "__main__":
    unittest.main()
