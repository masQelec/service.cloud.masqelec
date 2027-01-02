"""Desktop adapters exercised against the genuine N19 engine."""
from collections import Counter
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from lib import gaming_catalog as c, gaming_navigation as nav
from gaming_manager import build_candidate
from gaming_import import plan
from gaming_manager_desktop_model import Library, Jobs, command, import_review, batch_dirs
import test_r26_ubuntu_stage as existing


class LibraryTests(unittest.TestCase):
    setUp = existing.StageTests.setUp
    git = existing.StageTests.git

    def prepare(self):
        def scan():
            versions = {}
            return nav.index(nav.walk_slot(self.mount, versions=versions), versions=versions, resolver=True)
        self.stage = self.root / "candidate"
        self.key = self.keys / "navigation-public.pem"
        self.key.write_bytes(self.public)
        self.report = build_candidate(self.baseline, self.public, scan, self.stage,
                                      batch_dirs(self.base / "batches"))
        self.db = self.root / "editorial.sqlite"
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("CREATE TABLE jobs (gc_id, resource_revision, processed_revision, status)")
            rev = c.decode((self.stage/"mapping.json").read_bytes())["games"]["roms/gba/A.gba"]["resource_revision"]
            db.execute("INSERT INTO jobs VALUES (?,?,?,?)", (self.gid, rev, rev, "READY"))
        self.before = self.db.read_bytes()

    def load(self, stage=True):
        return Library.load(self.repo, self.ref, self.key, self.stage if stage else None, self.db)

    def test_signed_base_and_unsigned_candidate(self):
        self.prepare()
        base, candidate = self.load(False), self.load()
        self.assertEqual(base.manifest["revision"], 15)
        self.assertEqual(candidate.manifest["revision"], 16)
        self.assertEqual(candidate.counts(), {"INCOMPLETE": 1})
        self.assertEqual(candidate.worker_state(self.gid),"READY")
        self.assertEqual(candidate.select("new title", "gba", "INCOMPLETE", True), [self.gid])
        self.assertEqual(candidate.select(platform="nes"), [])
        self.assertEqual(candidate.image(self.gid, "cover"), self.image)
        self.assertIsNone(candidate.image(self.gid, "logo"))
        self.assertEqual(self.db.read_bytes(), self.before)
        self.assertEqual(self.git("status","--porcelain"), b"")

    def test_candidate_tamper(self):
        self.prepare()
        (self.stage/nav.object_path(self.report["candidate"])).write_bytes(b"bad")
        with self.assertRaises(ValueError):
            self.load()

    def test_media_tamper(self):
        self.prepare()
        library = self.load()
        (self.stage/c.media_path(self.asset)).write_bytes(b"bad")
        with self.assertRaises(ValueError):
            library.image(self.gid, "cover")

    def test_stale_status(self):
        self.prepare()
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE jobs SET processed_revision='old'")
        self.assertEqual(self.load().counts(), {"INCOMPLETE": 1})
        self.assertEqual(self.load().worker_state(self.gid),"STALE")

    def test_published_report_rejected(self):
        self.prepare()
        self.report["published"] = True
        (self.stage/"report.json").write_bytes(c.encode(self.report))
        with self.assertRaisesRegex(ValueError, "PREVIEW_BASELINE"):
            self.load()

    def test_wrong_mapping_rejected(self):
        self.prepare()
        mapping = c.decode((self.stage/"mapping.json").read_bytes())
        mapping["games"].clear()
        (self.stage/"mapping.json").write_bytes(c.encode(mapping))
        with self.assertRaisesRegex(ValueError, "PREVIEW_MAPPING"):
            self.load()

    def test_untrusted_key_rejected(self):
        self.prepare()
        self.key.write_bytes(b"other key")
        with self.assertRaises(ValueError):
            self.load()

    def test_real_plan_review(self):
        src = self.root / "incoming"
        src.mkdir()
        (src/"A.gba").write_bytes(b"different")
        (src/"B.gba").write_bytes(b"synthetic new")
        doc = plan(src,self.mount,"gba")
        output = self.root / "plan"
        output.mkdir()
        (output/"plan.json").write_bytes(c.encode(doc))
        rows,counts,sha = import_review(output)
        self.assertEqual(counts, {"CONFLICT":1,"NEW":1})
        self.assertEqual(len(sha),64)
        self.assertEqual(len(rows),2)
        doc["files"][0]["size"] = -1
        (output/"plan.json").write_bytes(c.encode(doc))
        with self.assertRaises(ValueError):
            import_review(output)

    @unittest.skipUnless(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"), "No graphical display")
    def test_native_gui_smoke(self):
        from types import SimpleNamespace
        import gaming_manager_desktop as desktop
        desktop.init_gtk()
        self.prepare()
        app=desktop.Adw.Application(application_id="org.masqelec.GamingManager.Test")
        app.register(None)
        ui=desktop.App(app,SimpleNamespace(state=self.root/"gui-jobs",dist=self.repo,
            ref=self.ref,public_key=self.key,stage=self.stage,database=self.db,
            planner=Path("/nonexistent/planner"),worker=Path("/nonexistent/worker")))
        ui.root.present()
        context=desktop.GLib.MainContext.default()
        deadline=time.monotonic()+15
        try:
            while ui.pending_load is not None and time.monotonic()<deadline:
                while context.pending():context.iteration(False)
                time.sleep(.025)
            self.assertIsNotNone(ui.library)
            self.assertEqual(list(ui.pages),["library","import","catalog","tasks","settings"])
            self.assertEqual(ui.ids,[self.gid])
            ui.select_game(self.gid)
            self.assertEqual(ui.selected,self.gid)
            self.assertIsNone(ui.port_panel)
            # Exercise real GTK widgets for both a native pilot and an ordinary game,
            # without real data, jobs, signature, or publication.
            from gaming_manager_port_tasks import GALAXY_ID
            import gaming_manager_e7_ui as e7
            lib=ui.library
            lib.games[GALAXY_ID]=dict(lib.games[self.gid],title="Synthetic pilot",platform="ports",images={})
            original_state=lib.state
            with patch.object(lib,"state",side_effect=lambda gid:"NATIVE" if gid==GALAXY_ID else original_state(gid)):
                ui.query.set_text("not a match");ui.filter()
                ui.select_port(GALAXY_ID)
                self.assertEqual(ui.selected,GALAXY_ID)
                self.assertEqual(ui.stack.get_visible_child_name(),"library")
                self.assertIsNotNone(ui.port_panel)
                def titles(widget):
                    out=[]
                    if isinstance(widget,desktop.Adw.PreferencesRow):out.append(widget.get_title())
                    child=widget.get_first_child()
                    while child:
                        out.extend(titles(child));child=child.get_next_sibling()
                    return out
                names=titles(ui.port_panel)
                for name in ("Consultar perfiles firmados","Generar borrador simple","Preparar y firmar perfil local","Verificar imagen existente","Diagnóstico y optimización","Información técnica"):
                    self.assertIn(name,names)
                self.assertNotIn("Editar ficha",names)
                with patch.object(desktop,"wait_response",return_value=desktop.Gtk.ResponseType.CANCEL):
                    e7.edit(ui,GALAXY_ID,e7.sp.NG)
                    e7.edit(ui,GALAXY_ID,e7.sp.NE)
                    e7.edit(ui)
                    e7.build_editor(ui)
                ui.select_game(self.gid)
                self.assertIsNone(ui.port_panel)
                self.assertIsNone(ui.port_gid)
                ui.port_details(GALAXY_ID)
                self.assertIsNone(ui.port_panel)
            self.assertEqual(self.db.read_bytes(),self.before)
            print("GTK4_PORT_SMOKE=PASS",flush=True)
        finally:
            ui.root.close()
            app.quit()

    def test_real_planner_queue(self):
        self.prepare()
        planner = os.environ.get("R26_SKYSCRAPER_PLANNER")
        if not planner:
            self.skipTest("Skyscraper planner source not supplied")
        # Use the actual planner schema, with no external service.
        db = self.root/"real.sqlite"
        subprocess.run([sys.executable, planner, "--mapping", str(self.stage/"mapping.json"),
                        "--database", str(db)], check=True, stdout=subprocess.DEVNULL)
        before = db.read_bytes()
        jobs=Jobs(self.root/"jobs")
        jid=jobs.submit("scraper-preview", {"planner":planner,"database":db,"mapping":self.stage/"mapping.json"})
        wait(jobs,jid)
        self.assertEqual(jobs.rows[jid]["status"],"DONE",jobs.log(jid))
        self.assertTrue((jobs.result(jid)/"editorial.sqlite3").is_file())
        self.assertEqual(db.read_bytes(),before)
        jobs.close()


def wait(jobs,jid):
    deadline=time.monotonic()+15
    while jobs.rows[jid]["status"] not in {"DONE","FAILED","CANCELLED","INTERRUPTED"}:
        jobs.tick()
        if time.monotonic()>deadline:
            jobs.cancel(jid)
            raise AssertionError("timeout")
        time.sleep(.025)


class QueueTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)/"jobs"

    def test_whitelist_and_flags(self):
        with self.assertRaises(ValueError):
            command("import",{},self.root)
        with self.assertRaises(ValueError):
            command("plan",{"source":"test","authorize-import":"yes"},self.root)
        cmd=command("plan",{"source":"--authorize-import"},self.root)
        self.assertIn("--source=--authorize-import",cmd)
        self.assertNotIn("--authorize-import",cmd)
        with self.assertRaises(ValueError):
            command("catalog",{"dist":"/tmp","ref":"HEAD","public-key":"/tmp/key"},self.root)
        with self.assertRaises(ValueError):
            command("scraper-preview",{"planner":__file__,"database":"/tmp/a","mapping":"/tmp/b"},self.root)

    def test_queue_lock_completion_and_reopen(self):
        jobs=Jobs(self.root)
        with self.assertRaises(BlockingIOError):
            Jobs(self.root)
        with patch("gaming_manager_desktop_model.command",return_value=[sys.executable,"-c","print('ok')"]):
            first=jobs.submit("plan",{})
            second=jobs.submit("plan",{})
        jobs.cancel(second)
        wait(jobs,first)
        self.assertEqual(jobs.rows[first]["status"],"DONE")
        log = jobs.log(first).strip()
        self.assertRegex(
            log,
            r"\Aok\n\nTIMING phase=job_total seconds=\d+\.\d{3}\Z",
        )
        self.assertEqual(jobs.rows[second]["status"],"CANCELLED")
        jobs.close()
        jobs=Jobs(self.root)
        self.assertEqual(jobs.rows[first]["status"],"DONE")
        jobs.close()

    def test_cancel_running(self):
        jobs=Jobs(self.root)
        with patch("gaming_manager_desktop_model.command",return_value=[sys.executable,"-c","import time; time.sleep(60)"]):
            jid=jobs.submit("plan",{})
        jobs.tick()
        jobs.cancel(jid)
        wait(jobs,jid)
        self.assertEqual(jobs.rows[jid]["status"],"CANCELLED")
        jobs.close()

    def test_interrupted_not_replayed(self):
        jobs=Jobs(self.root)
        jid=jobs.submit("plan",{"source":"/tmp/source"})
        # Simulate GUI process exit before worker start.
        os.close(jobs.fd)
        recovered=Jobs(self.root)
        self.assertEqual(recovered.rows[jid]["status"],"INTERRUPTED")
        self.assertFalse(recovered.pending)
        recovered.close()

    def test_reject_state_on_mount(self):
        from gaming_manager_desktop_model import MOUNT
        with self.assertRaises(ValueError):
            Jobs(MOUNT/"desktop-test")

if __name__ == "__main__":
    unittest.main()
