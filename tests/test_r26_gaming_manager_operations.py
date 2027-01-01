"""N21: real local Git/C13 operations; no live account or scraper calls."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PIL import Image
from lib import gaming_catalog as c, gaming_navigation as nav
from gaming_manager import build_candidate
from gaming_manager_desktop_model import Library, Jobs, command
from gaming_manager_operations import edited_row, edit_candidate, signed_commit, exact_plan, image_data, scrape_new
from gaming_import import plan
from gaming_import_transfer import fingerprint
from gaming_ubuntu_stage import GitBaseline, validate_baseline
import test_r26_gaming_manager_desktop as desktop

class OperationsTests(unittest.TestCase):
    setUp=desktop.LibraryTests.setUp
    git=desktop.LibraryTests.git
    prepare=desktop.LibraryTests.prepare
    load=desktop.LibraryTests.load

    def scan(self):
        versions={}
        return nav.index(nav.walk_slot(self.mount,versions=versions),versions=versions,resolver=True)

    def test_edit_preserves_resource_and_revision_and_media(self):
        self.prepare()
        lib=self.load()
        lib.public=self.public
        img=self.root/"cover.png"
        Image.new("RGB",(20,20),(200,10,30)).save(img)
        descriptor,_=image_data(img)
        output=self.root/"edited"
        report=edit_candidate(lib,self.gid,lib.manifest["generation"],{"title":"Corregido","rating":0.8},
            {"cover":{"path":str(img),"sha256":descriptor["sha256"]}},output)
        edited=Library.load(self.repo,self.ref,self.key,output,self.db)
        self.assertEqual(edited.games[self.gid]["title"],"Corregido")
        self.assertEqual(edited.games[self.gid]["resource_revision"],lib.games[self.gid]["resource_revision"])
        self.assertEqual(edited.manifest["revision"],16)
        self.assertEqual(edited.image(self.gid,"cover"),img.read_bytes())
        self.assertFalse(report["signed"])
        self.assertEqual(self.load().games[self.gid]["title"],"New title")
        self.assertEqual(self.db.read_bytes(),self.before)
        # Incremental rebuild preserves manual corrections and existing artwork.
        rebuilt=self.root/"rebuilt"
        build_candidate(self.baseline,self.public,self.scan,rebuilt,previous_stage=output)
        result=Library.load(self.repo,self.ref,self.key,rebuilt)
        self.assertEqual(result.games,edited.games)
        self.assertEqual(result.image(self.gid,"cover"),img.read_bytes())

    def test_edit_rejects_identity_and_invalid_values(self):
        for changes in ({"resource_revision":"x"},{"platform":"nes"},{"rating":1.1},{"players":0},{"title":""}):
            with self.assertRaises(ValueError): edited_row({},changes)

    def test_sign_real_local_commit_and_preserve_refs(self):
        self.prepare()
        lib=self.load(); lib.public=self.public
        out=self.root/"signed"
        report=signed_commit(lib,lib.manifest["generation"],self.keys,out,self.scan)
        self.assertTrue(report["signed"])
        self.assertFalse(report["published"])
        self.assertEqual(self.git("rev-parse","HEAD").decode().strip(),self.ref)
        m,idx,r=validate_baseline(GitBaseline(self.repo,report["commit"]),self.public)
        self.assertEqual(m,lib.manifest)
        self.assertEqual(idx["games"],lib.games)
        self.assertEqual(r["paths"],lib.resolver)
        self.assertEqual(self.git("status","--porcelain"),b"")
        self.assertFalse(any("signing.pem" in item.name for item in out.rglob("*")))

    def test_sign_rejects_changed_live_resources(self):
        self.prepare()
        lib=self.load(); lib.public=self.public
        (self.mount/"roms/gba/A.gba").write_bytes(b"modified")
        with self.assertRaisesRegex(ValueError,"LIVE_RESOURCES_CHANGED"):
            signed_commit(lib,lib.manifest["generation"],self.keys,self.root/"sign",self.scan)
        self.assertFalse((self.root/"sign").exists())

    def test_key_permissions_rejected_before_inventory(self):
        self.prepare()
        lib=self.load(); lib.public=self.public
        key=self.keys/"navigation-signing.pem"
        key.chmod(0o644)
        with patch.object(self,"scan",side_effect=AssertionError("unexpected network scan")) as scan:
            with self.assertRaises(ValueError):
                signed_commit(lib,lib.manifest["generation"],self.keys,self.root/"sign",scan)
            scan.assert_not_called()
        self.assertFalse((self.root/"sign").exists())

    def test_signed_metadata_preserved_on_new_inventory(self):
        self.prepare()
        lib=self.load(); lib.public=self.public
        report=signed_commit(lib,lib.manifest["generation"],self.keys,self.root/"signed",self.scan)
        signed=GitBaseline(self.repo,report["commit"])
        (self.mount/"roms/gba/B.gba").write_bytes(b"new")
        build_candidate(signed,self.public,self.scan,self.root/"next")
        result=Library.load(self.repo,report["commit"],self.key,self.root/"next")
        self.assertEqual(result.games[self.gid],lib.games[self.gid])
        self.assertEqual(len(result.games),2)

    def test_no_scrape_of_existing_inventory_even_if_database_is_empty(self):
        self.prepare()
        lib=self.load(); lib.public=self.public
        with patch("gaming_manager_operations.discover") as discover:
            with self.assertRaisesRegex(ValueError,"NO_NEW_UNEDITED_GAMES"):
                scrape_new(lib,lib.manifest["generation"],self.root/"worker.py",10,None,self.root/"scraped")
            discover.assert_not_called()

    def test_previous_candidate_additions_cannot_disappear(self):
        self.prepare()
        p=self.mount/"roms/gba/B.gba"; p.write_bytes(b"new")
        build_candidate(self.baseline,self.public,self.scan,self.root/"added",previous_stage=self.stage)
        p.unlink()
        with self.assertRaisesRegex(ValueError,"PREVIOUS_CANDIDATE_MISSING_GAMES"):
            build_candidate(self.baseline,self.public,self.scan,self.root/"removed",previous_stage=self.root/"added")

    def test_import_plan_exact_and_snapshot(self):
        source=self.root/"import-source"; source.mkdir()
        (source/"New.gba").write_bytes(b"synthetic new")
        doc=plan(source,self.mount,"gba")
        path=self.root/"plan.json"; path.write_bytes(c.encode(doc))
        sha=fingerprint(doc)
        self.assertEqual(exact_plan(path,sha),doc)
        jobs=Jobs(self.root/"jobs")
        jid=jobs.submit("import",{"plan":path,"sha256":sha,"probe":"a"*32,"approved":True})
        path.write_bytes(b"{}")
        self.assertEqual(exact_plan(jobs.state/jid/"plan.json",sha),doc)
        jobs.cancel(jid); jobs.close()
        with self.assertRaises(ValueError): exact_plan(path,sha)

    def test_explicit_approval_flags(self):
        for action in ("import","seal","scrape"):
            with self.assertRaises((ValueError,KeyError)):
                command(action,{},self.root/"out")
        fields={"dist":self.repo,"ref":self.ref,"public-key":self.keys/"navigation-public.pem",
                "games":[self.gid],"policy":self.root/"policy","policy-sha256":"a"*64,
                "signing-key":self.keys/"navigation-signing.pem"}
        with self.assertRaisesRegex(ValueError,"EXPLICIT_SIGN"):
            command("manifest",fields,self.root/"out")
        cmd=command("manifest",dict(fields,approved=True),self.root/"out")
        self.assertIn("--authorize-sign",cmd)
        self.assertNotIn("--publish",cmd)

if __name__=="__main__": unittest.main()
