"""LaunchBox offline index, safe matching, translation and candidate checks."""
from pathlib import Path
from unittest.mock import patch
from unittest import TestCase
from contextlib import closing
import tempfile
import zipfile
import json
from types import SimpleNamespace
from PIL import Image

from lib import gaming_catalog as c
import gaming_manager_launchbox as lb
import gaming_manager_repair as repair
import test_r26_gaming_manager_operations as fixtures
from gaming_manager_desktop_model import Library


def fixture(path, title="New title"):
    with zipfile.ZipFile(path,"w") as z:
        z.writestr("Metadata.xml",f"""<LaunchBox>
<Game><DatabaseID>1</DatabaseID><Name>{title}</Name><Platform>Nintendo Game Boy Advance</Platform><Overview>Original English text.</Overview></Game>
<Game><DatabaseID>2</DatabaseID><Name>Other Game</Name><Platform>Nintendo Game Boy Advance</Platform></Game>
<Game><DatabaseID>3</DatabaseID><Name>{title}</Name><Platform>Arcade</Platform></Game>
<GameAlternateName><DatabaseID>1</DatabaseID><AlternateName>Mr. Nutz</AlternateName></GameAlternateName>
<GameImage><DatabaseID>1</DatabaseID><Type>Clear Logo</Type><FileName>one.png</FileName><Region>Europe</Region></GameImage>
<GameImage><DatabaseID>1</DatabaseID><Type>Clear Logo</Type><FileName>two.png</FileName><Region>Japan</Region></GameImage>
<GameImage><DatabaseID>1</DatabaseID><Type>Box - Front</Type><FileName>cover.png</FileName></GameImage>
</LaunchBox>""")
        z.writestr("Files.xml","<LaunchBox><File><Platform>Nintendo Game Boy Advance</Platform><FileName>Other.gba</FileName><GameName>Other Game</GameName></File><File><Platform>Nintendo Game Boy Advance</Platform><FileName>A.gba</FileName><GameName>"+title+"</GameName></File></LaunchBox>")
        z.writestr("Mame.xml","<LaunchBox><MameFile><FileName>rom.zip</FileName><Name>"+title+"</Name></MameFile></LaunchBox>")


class IndexTests(TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.index=self.root/"index"
        self.archive=self.root/"Metadata.zip"
        fixture(self.archive)
        lb.build_index(self.archive,lb.digest_file(self.archive),self.index)
        mock=patch.object(lb,"location",return_value=self.index)
        mock.start(); self.addCleanup(mock.stop)

    def test_exact_platform_and_normalized_alias(self):
        with closing(lb.open_index()) as db:
            self.assertEqual(lb.match(db,"gba","Mr Nutz","roms/gba/unknown.gba"),({"1"},"MATCH"))
            self.assertEqual(lb.match(db,"mame","New title","roms/mame/rom.zip"),({"3"},"MATCH"))
            self.assertEqual(lb.match(db,"nes","New title","roms/nes/A.nes"),(set(),"NO_MATCH"))
            self.assertEqual(lb.match(db,"gba","Wrong name","roms/gba/A.gba"),({"1"},"MATCH"))

    def test_conflict_and_unrelated_manual_id(self):
        with closing(lb.open_index()) as db:
            self.assertEqual(lb.match(db,"gba","New title","roms/gba/Other.gba")[1],"IDENTITY_REVIEW")
            self.assertEqual(lb.match(db,"gba","New title","roms/gba/A.gba","gameid=2")[1],"IDENTITY_REVIEW")
            self.assertEqual(lb.match(db,"gba","New title","roms/gba/A.gba","gameid=1"),({"1"},"MATCH"))

    def test_reviewed_match_binds_archive_rom_platform_and_revision(self):
        path=self.index/"reviewed-matches.json"
        rev="a"*64
        row={"path":"roms/gba/A.gba","platform":"gba","resource_revision":rev,
             "database_id":"1","source_title":"New title","reviewed":True}
        doc={"schema":1,"archive_sha256":lb.digest_file(self.archive),"matches":{"gc-test":row}}
        def save():
            path.write_text(json.dumps(doc));path.chmod(0o600)
        save()
        with closing(lb.open_index()) as db:
            args={"game_id":"gc-test","resource_revision":rev}
            self.assertEqual(lb.match(db,"gba","Spanish title","roms/gba/A.gba",**args),({"1"},"REVIEWED_MATCH"))
            self.assertEqual(lb.match(db,"gba","Spanish title","roms/gba/B.gba",**args)[1],"IDENTITY_REVIEW")
            self.assertEqual(lb.match(db,"gba","Spanish title","roms/gba/A.gba",game_id="gc-test",resource_revision="b"*64)[1],"IDENTITY_REVIEW")
            self.assertEqual(lb.match(db,"gba","Spanish title","roms/gba/A.gba","gameid=2",**args)[1],"IDENTITY_REVIEW")
            self.assertEqual(lb.match(db,"gba","Spanish title","roms/gba/A.gba",game_id="gc-other",resource_revision=rev),({"1"},"MATCH"))
            row["database_id"]="3"
            save()
            self.assertEqual(lb.match(db,"gba","Spanish title","roms/gba/A.gba",**args)[1],"IDENTITY_REVIEW")
            row["database_id"]="1"
            doc["archive_sha256"]="0"*64
            save()
            self.assertEqual(lb.match(db,"gba","Spanish title","roms/gba/A.gba",**args)[1],"IDENTITY_REVIEW")

    def test_register_explicit_same_platform_and_preserve_existing(self):
        lib=SimpleNamespace(stage=self.root, resolver={"gc-example":"roms/gba/A.gba"},
                            games={"gc-example":{"platform":"gba","resource_revision":"a"*64}})
        with self.assertRaisesRegex(ValueError,"PLATFORM_MISMATCH"):
            lb.register_reviewed(lib,[("gc-example","3")])
        self.assertFalse((self.index/"reviewed-matches.json").exists())
        registered=lb.register_reviewed(lib,[("gc-example","1")])
        self.assertEqual(registered["gc-example"]["source_title"],"New title")
        with self.assertRaisesRegex(ValueError,"ALREADY_EXISTS"):
            lb.register_reviewed(lib,[("gc-example","2")])
        with closing(lb.open_index()) as db:
            self.assertEqual(lb.match(db,"gba","Different title","roms/gba/A.gba",game_id="gc-example",resource_revision="a"*64),({"1"},"REVIEWED_MATCH"))

    def test_bad_archive_and_unsafe_filename(self):
        with self.assertRaisesRegex(ValueError,"ARCHIVE_HASH"):
            lb.build_index(self.archive,"0"*64,self.index)
        with self.assertRaisesRegex(ValueError,"IMAGE_NAME"):
            lb.fetch_image("../secret.png","logo")

    def test_translation_requires_hash_language_and_review(self):
        self.assertIsNone(lb.translation("1","Original English text."))
        path=self.index/"translations-es.json"
        row={"source_sha256":c.digest(b"Original English text."),"language":"es-ES",
             "reviewed":True,"text":"Texto traducido al español."}
        path.write_text(json.dumps({"schema":1,"translations":{"1":row}}));path.chmod(0o600)
        self.assertEqual(lb.translation("1","Original English text."),row["text"])
        self.assertIsNone(lb.translation("1","Updated English text."))
        row["reviewed"]=False
        path.write_text(json.dumps({"schema":1,"translations":{"1":row}}))
        self.assertIsNone(lb.translation("1","Original English text."))

    def test_missing_only_and_region_order(self):
        names=[]
        image=self.root/"logo.png"; Image.new("RGBA",(4,4),(255,0,0,80)).save(image)
        raw=image.read_bytes()
        desc={"sha256":c.digest(raw),"bytes":len(raw),"type":"image/png"}
        def download(file,role):
            names.append((file,role)); return desc,raw
        with closing(lb.open_index()) as db:
            add,objects,evidence=lb.retrieve(db,{"platform":"gba","title":"New title"},"roms/gba/A.gba",
                                            {"logo","description"},download=download)
        self.assertEqual(names,[("one.png","logo")])
        self.assertEqual(set(add["images"]),{"logo"})
        self.assertEqual(add["metadata"],{})
        self.assertEqual(evidence["translation"]["status"],"PENDING_ES")
        self.assertEqual(objects[c.media_path(desc)],raw)


class Candidate(TestCase):
    setUp=fixtures.OperationsTests.setUp
    git=fixtures.OperationsTests.git
    prepare=fixtures.OperationsTests.prepare
    load=fixtures.OperationsTests.load
    scan=fixtures.OperationsTests.scan

    def test_direct_without_skyscraper_or_exporter(self):
        self.prepare()
        lib=self.load(); lib.public=self.public
        base=self.root/"base"; (base/"state").mkdir(parents=True)
        worker=self.root/"worker"/"gamingcloud-worker.py"; worker.parent.mkdir(); worker.touch()
        index=self.root/"launchbox"
        archive=self.root/"Metadata.zip"
        fixture(archive,lib.games[self.gid]["title"])
        lb.build_index(archive,lb.digest_file(archive),index)
        image=self.root/"logo.png"; Image.new("RGB",(2,2),(255,0,0)).save(image)
        raw=image.read_bytes()
        desc={"sha256":c.digest(raw),"bytes":len(raw),"type":"image/png"}
        retrieve=lb.retrieve
        def fake_retrieve(*args,**kwargs):
            return retrieve(*args,**kwargs,download=lambda file,role:(desc,raw))
        with patch.object(lb,"location",return_value=index), patch.object(lb,"retrieve",side_effect=fake_retrieve), \
             patch.object(repair,"worker_base",return_value=base),patch.object(repair,"policy",return_value={"launchbox":1}), \
             patch.object(repair,"discover",return_value=SimpleNamespace(mount=self.mount)),patch.object(repair,"require_stable_mount"), \
             patch.object(repair,"DirectRead"),patch.object(repair,"direct_scan",return_value=self.scan()), \
             patch.object(repair,"STATE",self.root/"lease"),patch.object(repair.runpy,"run_path",side_effect=AssertionError("Skyscraper must not run")):
            report=repair.repair(lib,lib.manifest["generation"],worker,self.db,self.root/"repair",provider="launchbox",limit=1)
        self.assertEqual(report["changed"],1)
        self.assertEqual(report["origins"][self.gid],{"logo":"launchbox"})
        result=Library.load(self.repo,self.ref,self.key,self.root/"repair/candidate")
        self.assertEqual(result.games[self.gid]["images"]["cover"],lib.games[self.gid]["images"]["cover"])
        self.assertEqual(result.image(self.gid,"logo"),raw)
        self.assertEqual(result.games[self.gid]["description"],lib.games[self.gid]["description"])
        self.assertEqual(self.db.read_bytes(),self.before)
