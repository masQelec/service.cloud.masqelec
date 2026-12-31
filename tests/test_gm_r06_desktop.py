"""GM-R06: desktop inputs, native dialog, and immutable edit queue snapshots."""
from pathlib import Path
import subprocess
import io
from contextlib import redirect_stdout
import unittest
from unittest.mock import patch
from PIL import Image
from lib import gaming_catalog as c
from gaming_manager_ui import parse_editor_fields, native_picker, provider_choices, palette
from gaming_manager_operations import edited_row, image_data
from gaming_manager_queue import PersistentJobs
from gaming_manager_desktop_model import Library, json_at
import gaming_manager_workspace as ws
import test_r26_gaming_manager_desktop as fixtures

class FormTests(unittest.TestCase):
    def test_spanish_inputs(self):
        for val in ("0,8","8/10","4/5","80%"):
            self.assertEqual(parse_editor_fields({},{"rating":val},""),{"rating":0.8})
        self.assertEqual(parse_editor_fields({},{"release_date":"1990","players":"1 – 2"},""),
                         {"release_date":"1990-01-01","players":"1-2"})
        self.assertEqual(parse_editor_fields({},{"release_date":"29/02/2000"},""),
                         {"release_date":"2000-02-29"})
        self.assertEqual(parse_editor_fields({"rating":0.8},{"rating":""},""),{"rating":None})
        self.assertEqual(parse_editor_fields({"title":"Magic Jewelry"},{"title":"Magic Jewelry"},""),{})

    def test_field_errors(self):
        for key,val,match in (("rating","NaN","Valoración"),("rating","8","Valoración"),
             ("release_date","31/02/1990","Fecha"),("players","2-1","Jugadores"),
             ("title","","Título"),("developer","a"*257,"Desarrollador")):
            with self.subTest(key=key,val=val),self.assertRaisesRegex(ValueError,match):
                parse_editor_fields({"title":"old"},{key:val},"")
        with self.assertRaisesRegex(ValueError,"EDITORIAL_VALUE:release_date"):
            edited_row({},{"release_date":"1990"})
        with self.assertRaisesRegex(ValueError,"EDITORIAL_VALUE:rating"):
            edited_row({},{"rating":1.1})

    @patch("gaming_manager_ui.shutil.which",return_value="/usr/bin/zenity")
    @patch("gaming_manager_ui.subprocess.run")
    def test_gtk_picker(self,run,which):
        run.return_value=subprocess.CompletedProcess([],0,"/tmp/Ficha #1.png\n","")
        self.assertEqual(native_picker(filetypes=[("Imágenes","*.png *.webp")]),"/tmp/Ficha #1.png")
        self.assertIn("--file-filter=Imágenes | *.png *.webp",run.call_args.args[0])
        run.return_value=subprocess.CompletedProcess([],1,"","")
        self.assertEqual(native_picker(directory=True),"")
        self.assertIn("--directory",run.call_args.args[0])

    @patch("gaming_manager_repair.worker_base",return_value=Path("/tmp"))
    @patch("gaming_manager_repair.credential_ready",side_effect=lambda conf,p:p=="launchbox")
    def test_providers_only_authorized_and_ready(self,ready,base):
        self.assertEqual(provider_choices("/tmp/db",{"launchbox":3,"igdb":2}),["launchbox"])
        self.assertEqual(provider_choices("/tmp/db",{"igdb":2}),[])
        self.assertNotEqual(palette(True),palette(False))

class QueueTests(unittest.TestCase):
    setUp=fixtures.LibraryTests.setUp
    git=fixtures.LibraryTests.git
    prepare=fixtures.LibraryTests.prepare

    def init(self):
        self.prepare()
        self.state=self.root/"queue"
        self.old=ws.activate(self.state,None,self.repo,self.ref,self.key,self.stage,self.db)
        self.gui=PersistentJobs(self.state)
        self.image_path=self.root/"Carátula #1: prueba.png"
        Image.new("RGB",(20,20),(200,10,30)).save(self.image_path)
        self.raw=self.image_path.read_bytes()
        self.req=self.root/"request.json"
        self.req.write_bytes(c.encode({"game":self.gid,"changes":{"rating":0.8,"release_date":"1990-01-01"},
            "images":{"cover":{"path":str(self.image_path),"sha256":c.digest(self.raw)}}}))
        self.fields={k:self.old[k] for k in ("dist","ref","public-key","stage","generation")}

    def submit(self):
        return self.gui.submit("edit",{**self.fields,"request":self.req,"request-sha256":c.digest(self.req.read_bytes())})

    def test_snapshot_and_real_edit_after_original_deleted(self):
        self.init()
        jid=self.submit()
        root=self.state/jid
        self.assertEqual((root/"request-approved.json").read_bytes(),self.req.read_bytes())
        self.image_path.unlink()
        cmd=json_at(root,"command.json")
        from gaming_manager_operations import main
        with patch("sys.argv",cmd[1:]), redirect_stdout(io.StringIO()):
            main()
        ws.complete_edit(self.state,self.gui.rows[jid],root/"result")
        active=ws.read(self.state)
        lib=Library.load(active["dist"],active["ref"],active["public-key"],active["stage"],active["database"])
        self.assertEqual(lib.image(self.gid,"cover"),self.raw)
        self.assertEqual(lib.games[self.gid]["rating"],0.8)
        self.assertEqual(lib.games[self.gid]["release_date"],"1990-01-01")
        self.assertEqual(self.db.read_bytes(),self.before)
        self.assertEqual(active["ref"],self.old["ref"])

    def test_changed_media_not_queued(self):
        self.init()
        Image.new("RGB",(20,20),(0,10,30)).save(self.image_path)
        with self.assertRaisesRegex(ValueError,"EDIT_IMAGE_CHANGED"):
            self.submit()
        self.assertFalse(list(self.state.glob("job-*/job.json")))
        self.assertEqual(ws.read(self.state),self.old)

    def test_invalid_images(self):
        self.init()
        self.image_path.write_bytes(b"x"*(c.MEDIA_LIMIT+1))
        with self.assertRaisesRegex(ValueError,"IMAGE_SIZE_LIMIT"):
            image_data(self.image_path)
        link=self.root/"symlink.png"
        link.symlink_to(self.image_path)
        with self.assertRaises(OSError):
            image_data(link)
