"""C4: narrow timestamp equivalence, no writes to the original databases."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import gaming_manager_editorial_db as editorial
from gaming_manager_gnome import desktop_entry


class EquivalenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root / "manager"
        self.runtime = self.root / "worker/state"
        self.state.mkdir(mode=0o700)
        self.runtime.mkdir(parents=True)
        self.a = self.state / "editorial.sqlite3"
        self.b = self.runtime / "editorial.sqlite3"
        for path, stamp in ((self.a, "old"), (self.b, "new")):
            with sqlite3.connect(path) as db:
                db.execute("CREATE TABLE jobs (gc_id TEXT PRIMARY KEY, resource_revision TEXT, status TEXT, updated_at TEXT)")
                db.execute("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT)")
                db.execute("CREATE TABLE worker_receipts (gc_id TEXT PRIMARY KEY, updated_at TEXT)")
                db.executemany("INSERT INTO jobs VALUES (?,?,?,?)", [
                    ("gc-one","r1","READY",stamp), ("gc-two","r2","INCOMPLETE",stamp)])
                db.execute("INSERT INTO settings VALUES ('key','value')")
                db.execute("INSERT INTO worker_receipts VALUES ('gc-one','same')")

    def change(self, sql):
        with sqlite3.connect(self.b) as db:
            db.execute(sql)

    def test_only_job_timestamps_are_equivalent_not_identical(self):
        report = editorial.compare(self.a, self.b)
        self.assertFalse(report["identical"])
        self.assertTrue(report["editorial_equivalent"])
        self.assertEqual(report["allowed_differences"], {"jobs.updated_at": 2})
        self.assertEqual(report["tables"]["jobs"]["manager_only"], 2)

    def test_identical_still_accepted(self):
        self.change("UPDATE jobs SET updated_at='old'")
        report = editorial.compare(self.a, self.b)
        self.assertTrue(report["identical"])
        self.assertTrue(report["editorial_equivalent"])

    def test_status_change_rejected(self):
        self.change("UPDATE jobs SET status='READY' WHERE gc_id='gc-two'")
        self.assertFalse(editorial.compare(self.a, self.b)["editorial_equivalent"])

    def test_revision_change_rejected(self):
        self.change("UPDATE jobs SET resource_revision='r3' WHERE gc_id='gc-one'")
        self.assertFalse(editorial.compare(self.a, self.b)["editorial_equivalent"])

    def test_identity_change_rejected(self):
        self.change("UPDATE jobs SET gc_id='gc-other' WHERE gc_id='gc-one'")
        self.assertFalse(editorial.compare(self.a, self.b)["editorial_equivalent"])

    def test_receipt_timestamp_change_rejected(self):
        self.change("UPDATE worker_receipts SET updated_at='other'")
        self.assertFalse(editorial.compare(self.a, self.b)["editorial_equivalent"])

    def test_setting_change_rejected(self):
        self.change("UPDATE settings SET value='other'")
        self.assertFalse(editorial.compare(self.a, self.b)["editorial_equivalent"])

    def test_schema_change_rejected(self):
        self.change("ALTER TABLE jobs ADD COLUMN extra TEXT")
        self.assertFalse(editorial.compare(self.a, self.b)["editorial_equivalent"])

    def test_duplicate_identity_rejected(self):
        for path in (self.a, self.b):
            with sqlite3.connect(path) as db:
                db.execute("CREATE TABLE replacement AS SELECT * FROM jobs")
                db.execute("DROP TABLE jobs")
                db.execute("ALTER TABLE replacement RENAME TO jobs")
                db.execute("INSERT INTO jobs SELECT * FROM jobs WHERE gc_id='gc-one'")
        self.assertFalse(editorial.compare(self.a, self.b)["editorial_equivalent"])

    def test_activation_explicit_and_preserves_originals(self):
        old = {"database": str(self.a)}
        before = self.a.read_bytes(), self.b.read_bytes()
        with patch.object(editorial,"STATE",self.root/"lease"), \
             patch.object(editorial,"runtime_db",return_value=self.b), \
             patch.object(editorial.workspace,"read",return_value=old), \
             patch.object(editorial.workspace,"choose") as choose:
            strict = editorial.reconcile(self.state,self.root/"strict",activate=True)
            self.assertFalse(strict["activated"])
            choose.assert_not_called()
            allowed = editorial.reconcile(self.state,self.root/"allowed",activate=True,allow_updated_at=True)
            self.assertTrue(allowed["activated"])
            choose.assert_called_once_with(self.state,old,database=str(self.b),database_only=True)
        self.assertEqual(before,(self.a.read_bytes(),self.b.read_bytes()))
        for name in ("manager.sqlite3","worker.sqlite3"):
            self.assertTrue((self.root/"allowed"/name).is_file())

    def test_conflict_blocks_even_explicit_activation(self):
        self.change("UPDATE jobs SET status='READY'")
        with patch.object(editorial,"STATE",self.root/"lease"), \
             patch.object(editorial,"runtime_db",return_value=self.b), \
             patch.object(editorial.workspace,"read",return_value={"database":str(self.a)}), \
             patch.object(editorial.workspace,"choose") as choose:
            report = editorial.reconcile(self.state,self.root/"conflict",activate=True,allow_updated_at=True)
            self.assertFalse(report["activated"])
            choose.assert_not_called()

    def test_database_only_cas_refuses_changed_generation(self):
        import gaming_manager_workspace as workspace
        old = {"dist":"/dist","ref":"ref","public-key":"/key","stage":"/stage",
               "generation":"original","database":str(self.a)}
        new = {**old,"database":str(self.b),"generation":"changed"}
        with patch.object(workspace,"verified",return_value=new), patch.object(workspace,"record") as record:
            with self.assertRaisesRegex(ValueError,"DATABASE_ONLY_CHANGED"):
                workspace.choose(self.state,old,database=str(self.b),database_only=True)
            record.assert_not_called()

    def test_queue_not_idle_blocks_equivalent_activation(self):
        job=self.state/"job-test"
        job.mkdir()
        (job/"job.json").write_text('{"status":"RUNNING"}')
        with patch.object(editorial,"STATE",self.root/"lease"), \
             patch.object(editorial,"runtime_db",return_value=self.b), \
             patch.object(editorial.workspace,"read",return_value={"database":str(self.a)}), \
             patch.object(editorial.workspace,"choose") as choose:
            with self.assertRaisesRegex(ValueError,"QUEUE_NOT_IDLE"):
                editorial.reconcile(self.state,self.root/"busy",activate=True,allow_updated_at=True)
            choose.assert_not_called()

    def test_gnome_one_category(self):
        launcher=self.root/"launcher"
        launcher.write_text("#!/bin/sh\n")
        launcher.chmod(0o700)
        self.assertIn("Categories=Game;\n",desktop_entry(launcher))
        self.assertNotIn("Utility;",desktop_entry(launcher))


if __name__ == "__main__":
    unittest.main()
