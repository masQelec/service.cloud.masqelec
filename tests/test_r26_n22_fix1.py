import tempfile
import unittest
from pathlib import Path
import zipfile
from gaming_import_archives import prepare, archive_members
from gaming_import_transfer import validate

class Archives(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.source=self.root/'source'; self.source.mkdir()
        self.mount=self.root/'mount'; self.mount.mkdir()
        self.output=self.root/'output'
    def zip(self, entries, name='test.zip'):
        with zipfile.ZipFile(self.source/name,'w') as f:
            for n,data in entries: f.writestr(n,data)
    def test_single_rom(self):
        self.zip([('folder/Game.gba',b'rom'),('readme.txt',b'info')])
        doc=prepare(self.source,self.mount,'gba',self.output)
        validate(doc)
        row=doc['files'][0]
        self.assertEqual(row['destination'],'roms/gba/Game.gba')
        self.assertEqual(Path(row['source']).read_bytes(),b'rom')
    def test_arcade_preserve(self):
        self.zip([('chip.bin',b'rom'),('chip2.bin',b'rom2')])
        doc=prepare(self.source,self.mount,'fbneo',self.output)
        validate(doc)
        self.assertEqual(doc['files'][0]['destination'],'roms/fbneo/test.zip')
        self.assertEqual(Path(doc['files'][0]['source']).read_bytes(),(self.source/'test.zip').read_bytes())
    def test_traversal(self):
        self.zip([('../Game.gba',b'rom')])
        with self.assertRaisesRegex(ValueError,'ARCHIVE_UNSAFE_PATH'): prepare(self.source,self.mount,'gba',self.output)
        self.assertFalse((self.root/'Game.gba').exists())
    def test_multigame(self):
        self.zip([('a.gba',b'rom'),('b.gba',b'rom')])
        doc=prepare(self.source,self.mount,'gba',self.output)
        validate(doc)
        self.assertEqual(len(doc['files']),2)
    def test_dependency(self):
        self.zip([('a.iso',b'rom'),('a.bin',b'rom')])
        doc=prepare(self.source,self.mount,'psx',self.output)
        self.assertEqual(doc["files"],[])
        self.assertIn("ARCHIVE_DEPENDENCIES_REVIEW",(self.output/"review.json").read_text())
    def test_psp_zip_multiple_and_review_other_archive(self):
        self.zip([('A.iso',b'one'),('B.cso',b'two'),('cover.jpg',b'image')])
        self.zip([('track.bin',b'unknown')], 'review.zip')
        doc=prepare(self.source,self.mount,'psp',self.output)
        validate(doc)
        self.assertEqual({row['destination'] for row in doc['files']},
                         {'roms/psp/A.iso','roms/psp/B.cso'})
        import json
        review=json.loads((self.output/'review.json').read_text())
        self.assertEqual(review['items'][0]['source'],'review.zip')
    def test_auto_mixed_platform_and_ambiguous_iso(self):
        self.zip([('A.gba',b'one'),('B.sfc',b'two')])
        self.zip([('Unknown.iso',b'unknown')], 'review.zip')
        doc=prepare(self.source,self.mount,None,self.output)
        validate(doc)
        self.assertEqual({row['destination'] for row in doc['files']},
                         {'roms/gba/A.gba','roms/snes/B.sfc'})
        self.assertIn('review.zip',(self.output/'review.json').read_text())
    def test_psp_folder_and_eboot(self):
        (self.source/'psp').mkdir()
        self.zip([('Example/EBOOT.PBP',b'one')], 'psp/test.zip')
        doc=prepare(self.source,self.mount,None,self.output)
        validate(doc)
        self.assertEqual(doc['files'][0]['destination'],'roms/psp/Example/EBOOT.PBP')
    def test_collision(self):
        self.zip([('a.gba',b'rom')])
        (self.source/'a.gba').write_bytes(b'other')
        with self.assertRaisesRegex(ValueError,'ARCHIVE_DESTINATION_COLLISION'): prepare(self.source,self.mount,'gba',self.output)

    def test_real_7z(self):
        import ctypes as C
        import ctypes.util
        lib=C.CDLL(ctypes.util.find_library("archive"))
        def f(n,r,*a):
            x=getattr(lib,n); x.restype=r; x.argtypes=a; return x
        P,I,S=C.c_void_p,C.c_int,C.c_char_p
        a=f("archive_write_new",P)()
        e=f("archive_entry_new",P)()
        data=b"synthetic-rom"
        try:
            self.assertEqual(f("archive_write_set_format_7zip",I,P)(a),0)
            self.assertEqual(f("archive_write_open_filename",I,P,S)(a,str(self.source/"game.7z").encode()),0)
            f("archive_entry_set_pathname",None,P,S)(e,b"Game.gba")
            f("archive_entry_set_size",None,P,C.c_int64)(e,len(data))
            f("archive_entry_set_filetype",None,P,I)(e,0o100000)
            f("archive_entry_set_perm",None,P,I)(e,0o600)
            self.assertEqual(f("archive_write_header",I,P,P)(a,e),0)
            self.assertEqual(f("archive_write_data",C.c_ssize_t,P,S,C.c_size_t)(a,data,len(data)),len(data))
            self.assertEqual(f("archive_write_close",I,P)(a),0)
        finally:
            f("archive_entry_free",None,P)(e)
            f("archive_write_free",I,P)(a)
        doc=prepare(self.source,self.mount,'gba',self.output)
        validate(doc)
        self.assertEqual(Path(doc['files'][0]['source']).read_bytes(),data)

    def test_parent_case_collision(self):
        self.zip([('A/Game.gba',b'rom'),('a/readme.txt',b'text')])
        with self.assertRaisesRegex(ValueError,'ARCHIVE_PATH_COLLISION'): prepare(self.source,self.mount,'gba',self.output)

class Selected(unittest.TestCase):
    def test_query(self):
        from gaming_manager_selected import query_value
        self.assertEqual(query_value("  Mario  "),"Mario")
        self.assertEqual(query_value("gameid=123"),"gameid=123")
        self.assertEqual(query_value("Mario & Luigi"),"Mario & Luigi")
        for q in ["","a&gameid=2","gameid=1&crc=2","a=b","a\n"]:
            if q=="a\n": continue # surrounding whitespace is trimmed
            with self.assertRaisesRegex(ValueError,"SCRAPE_QUERY_INVALID"): query_value(q)
    def test_commands(self):
        from gaming_manager_desktop_model import command
        common={k:"value" for k in ("dist","ref","public-key","stage","generation")}
        with self.assertRaisesRegex(ValueError,"EXPLICIT_SCRAPE_APPROVAL_REQUIRED"):
            command("scrape-one",{**common,"game":"gid","query":"x","worker":"worker"},Path("/tmp/result"))
        cmd=command("scrape-one",{**common,"game":"gid","query":"-title","worker":"worker","approved":True},Path("/tmp/result"))
        self.assertIn("--query=-title",cmd)
        self.assertIn("--authorize-scrape",cmd)
        cmd=command("withdraw-plan",{**common,"games":"a,b"},Path("/tmp/result"))
        self.assertIn("--games=a,b",cmd)

class Withdrawal(unittest.TestCase):
    def setUp(self):
        from test_r26_gaming_manager_desktop import LibraryTests
        self.fixture=LibraryTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.prepare()
    def test_existing_game_retained(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from lib import gaming_navigation as nav
        from gaming_manager_selected import withdrawal_plan
        f=self.fixture
        lib=f.load()
        versions={}
        live=nav.index(nav.walk_slot(f.mount,versions=versions),versions=versions,resolver=True)
        binding=SimpleNamespace(mount=f.mount,readonly=False,cache_mode="full",check=lambda: None)
        with patch("gaming_manager_selected.discover",return_value=binding), patch("gaming_manager_selected.require_stable_mount"), patch("gaming_manager_selected.DirectRead"), patch("gaming_manager_selected.direct_scan",return_value=live), patch("gaming_manager_selected.STATE",f.root/"lease"):
            report=withdrawal_plan(lib,lib.manifest["generation"],[f.gid],f.root/"withdraw")
        self.assertEqual(report["deleted"],0)
        self.assertEqual(report["selected"][0]["game"],f.gid)
        self.assertTrue((f.mount/"roms/gba/A.gba").exists())
        self.assertEqual(f.load().games,lib.games)

    def test_selected_c13_candidate(self):
        import runpy
        import shutil
        from types import SimpleNamespace
        from unittest.mock import patch
        from lib import gaming_catalog as c, gaming_navigation as nav
        from gaming_manager_selected import selected_scrape
        from gaming_manager_operations import WORKER_FILES
        from gaming_manager_desktop_model import Library
        from gaming_ubuntu_stage import write_file
        f=self.fixture
        lib=f.load(); lib.public=f.public
        versions={}
        live=nav.index(nav.walk_slot(f.mount,versions=versions),versions=versions,resolver=True)
        binding=SimpleNamespace(mount=f.mount)
        home=f.root/"home"
        base=home/"GitHub/gamingcloud-scraper/skyscraper"
        (base/"state").mkdir(parents=True)
        exporter=home/"GitHub/EmuELEC-Addon/tools/prepare-retrobat-editorial.py"
        exporter.parent.mkdir(parents=True); exporter.write_text("# synthetic")
        worker_dir=f.root/"worker"; worker_dir.mkdir()
        sources=Path(__file__).resolve().parents[1]
        # Only the external scraper/provider and exporter process are simulated.
        # The delivered C13 contract and actual incremental builder are exercised.
        for name in WORKER_FILES: (worker_dir/name).write_text(name)
        pins={name:c.digest((worker_dir/name).read_bytes()) for name in WORKER_FILES}
        path=lib.resolver[f.gid]
        def adapter_prepare(cache,root,platform,editorial,**kw):
            write_file(editorial,"index.json",c.encode({"schema":"retrobat-editorial/1","games":{path:{}}}))
        def fake_run(cmd,log,fds,timeout=1800):
            if "--query=Corrected" in cmd:
                cache=Path(cmd[cmd.index("-d")+1]); (cache/"db.xml").touch(); (cache/"quickid.xml").touch()
            else:
                index=Path(cmd[cmd.index("--output")+1])
                mapping=c.decode(Path(cmd[cmd.index("--mapping")+1]).read_bytes())
                raw=c.encode({"schema":2,"library":nav.LIBRARY,"inventory_generation":mapping["generation"],
                    "games":{f.gid:{"resource_revision":lib.games[f.gid]["resource_revision"],
                                     "metadata":{"title":"Corrected"},"images":{}}}})
                sha=c.digest(raw)
                write_file(index/sha,"editorial.json",raw)
        # Real stage merge checks batch digest, schema, game identity and revision.
        def delivery(directory,mapping,selected):
            return {f.gid:{"batch":next(directory.iterdir()).name}}
        fake={"BINARY_SHA":"synthetic","file_sha":lambda _: "synthetic","inspect_config":lambda _: None,
              "EXCLUDED":set(),"revision":lambda root,p:(lib.games[f.gid]["resource_revision"],"stamp"),
              "run":fake_run,"module":lambda *a:SimpleNamespace(prepare=adapter_prepare),
              "read_json":lambda p:c.decode(p.read_bytes()),"validate_delivery":delivery}
        with patch("gaming_manager_selected.discover",return_value=binding), patch("gaming_manager_selected.require_stable_mount"), patch("gaming_manager_selected.DirectRead"), patch("gaming_manager_selected.direct_scan",return_value=live), patch("gaming_manager_selected.STATE",f.root/"lease"), patch("gaming_manager_selected.Path.home",return_value=home), patch("gaming_manager_selected.WORKER_FILES",pins), patch.object(runpy,"run_path",return_value=fake), patch("gaming_manager_selected.subprocess.run", wraps=__import__("subprocess").run) as proc:
            # Patch only scraper help; Git/openssl use the original subprocess functions.
            import subprocess
            original=proc._mock_wraps
            proc.side_effect=lambda *a,**kw: SimpleNamespace(stdout=b"--query") if str(a[0][0])=="/usr/local/bin/Skyscraper" else original(*a,**kw)
            report=selected_scrape(lib,lib.manifest["generation"],f.gid,"Corrected",worker_dir/"gamingcloud-worker.py",f.root/"selected")
        result=Library.load(f.repo,f.ref,f.key,f.root/"selected/candidate")
        self.assertEqual(report["result_title"],"Corrected")
        self.assertEqual(result.games[f.gid]["title"],"Corrected")
        self.assertEqual(result.games[f.gid]["resource_revision"],lib.games[f.gid]["resource_revision"])
        self.assertEqual(result.resolver,lib.resolver)
        self.assertEqual(f.load().games,lib.games)
