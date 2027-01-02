"""Bilateral native editorial contract and ROM-less offline provider fixtures."""
import unittest
from contextlib import closing
from unittest.mock import patch
import zipfile
from PIL import Image
from lib import gaming_catalog as c, gaming_navigation as nav, gaming_native_navigation as nn, gaming_native_catalog as nc
from gaming_manager import build_candidate
from gaming_manager_desktop_model import Library, command
from gaming_manager_operations import edit_candidate, signed_commit
from gaming_manager_publish import prepare_commit
from gaming_ubuntu_stage import GitBaseline, preview_resolver
import gaming_manager_launchbox as lb
import gaming_manager_native_editorial as ne
import test_gm_r01_mixed_manager as fx


class NativeEditorial(unittest.TestCase):
    setUp=fx.MixedManager.setUp
    git=fx.MixedManager.git
    scan=fx.MixedManager.scan
    mixed=fx.MixedManager.mixed

    def test_edit_rebuild_seal_and_consumer_preserve_body(self):
        lib=self.mixed(); lib.public=self.public
        img=self.root/"cover.png"; Image.new("RGB",(4,4)).save(img)
        edit_candidate(lib,self.native_gid,lib.manifest["generation"],
                       {"title":"Translated title","description":"Descripción","rating":0.8},
                       {"cover":{"path":str(img),"sha256":c.digest(img.read_bytes())}},self.root/"edit")
        view=Library.load(self.repo,self.mixed_ref,self.key,self.root/"edit")
        self.assertEqual(view.games[self.gid],lib.games[self.gid])
        self.assertEqual(view.resolver,lib.resolver)
        self.assertEqual(nn.technical_row(view.games[self.native_gid]),nn.technical_row(lib.games[self.native_gid]))
        build_candidate(self.mixed_base,self.public,self.scan,self.root/"rebuild",previous_stage=view.stage)
        rebuilt=Library.load(self.repo,self.mixed_ref,self.key,self.root/"rebuild")
        self.assertEqual(view.games,rebuilt.games)
        self.assertEqual(rebuilt.image(self.native_gid,"cover"),img.read_bytes())
        rebuilt.public=self.public
        report=signed_commit(rebuilt,rebuilt.manifest["generation"],self.keys,self.root/"seal",self.scan)
        baseline=GitBaseline(self.repo,report["commit"])
        manifest,index,resolver,port,raw=nn.verify(baseline,self.public)
        self.assertEqual(port,self.port)
        # Exact consumer activation validator, not merely Manager preview.
        view={"manifest":manifest,"index":index,"resolver":resolver,
              "binding":c.decode(baseline.read(nav.binding_path(manifest),4096)),"native":c.decode(raw)}
        with patch.object(nav,"navigation_key",return_value=self.public):
            self.assertEqual(nav.validate_bound_view(view),manifest)
            broken={**view,"index":{**index,"games":{**index["games"],self.native_gid:{**index["games"][self.native_gid],"title":"Tampered"}}}}
            with self.assertRaises(ValueError):nav.validate_bound_view(broken)
        self.assertEqual(index["games"],rebuilt.games)
        self.assertEqual(resolver["paths"],lib.resolver)
        self.assertNotEqual(raw,self.mixed_base.read(nc.object_path(lib.manifest),nc.LIMIT))
        with self.assertRaises(ValueError):nc.authenticate(raw,lib.manifest,self.public)
        (self.root/"pub").mkdir()
        with self.assertRaisesRegex(ValueError,"NATIVE_EDITORIAL_PUBLICATION_HOLD"):
            prepare_commit(self.repo,self.mixed_ref,report["commit"],self.public,None,None,self.scan,self.root/"pub")
        self.assertEqual(self.db.read_bytes(),self.before)

    def test_signed_bad_rows_fail_even_with_valid_signatures(self):
        lib=self.mixed()
        good=lib.games[self.native_gid]
        for change in ({"resource_revision":"a"*64},{"format":"rom"},{"availability":"READY"},
                       {"relative_path":"roms/gba/A.gba"},{"port_id":"other"},
                       {"rating":2},{"players":False},{"images":{"logo":{"bytes":1,"sha256":"a"*64,"type":"bad"}}}):
            with self.subTest(change=change):
                idx={"schema":nav.VERSION,"library":nav.LIBRARY,"games":{**lib.games,self.native_gid:{**good,**change}}}
                raw=c.encode(idx); m=dict(lib.manifest,generation=c.digest(raw),bytes=len(raw),revision=18)
                resolver=nav.resolver_object(m,lib.resolver)
                binding=nav.sign_binding(m,resolver,self.keys,public_key=self.public)
                sidecar=nc.sign(m,self.port,self.key16,self.public)
                with self.assertRaises(ValueError):
                    nn.verify_parts(m,idx,resolver,binding,sidecar,public=self.public)

    def test_native_launchbox_without_rom_and_missing_only(self):
        lib=self.mixed();lib.public=self.public
        # A manual value (including zero) must never be replaced.
        edit_candidate(lib,self.native_gid,lib.manifest["generation"],{"rating":0,"description":"Manual"}, {},self.root/"manual")
        lib=Library.load(self.repo,self.mixed_ref,self.key,self.root/"manual");lib.public=self.public
        archive=self.root/"Metadata.zip"; title=self.port["title"]
        with zipfile.ZipFile(archive,"w") as z:
            z.writestr("Metadata.xml",f"""<LaunchBox><Game><DatabaseID>1</DatabaseID><Name>{title}</Name><Platform>Nintendo Wii</Platform><Developer>Fixture</Developer><ReleaseDate>2010-01-02T00:00:00</ReleaseDate><Overview>English</Overview></Game><Game><DatabaseID>2</DatabaseID><Name>Unrelated</Name><Platform>Nintendo Wii</Platform></Game><GameImage><DatabaseID>1</DatabaseID><Type>Clear Logo</Type><FileName>one.png</FileName></GameImage></LaunchBox>""")
            for name in ("Files.xml","Mame.xml"):z.writestr(name,"<LaunchBox/>")
        location=self.root/"launchbox"; lb.build_index(archive,lb.digest_file(archive),location)
        img=self.root/"logo.png";Image.new("RGB",(3,3)).save(img)
        raw=img.read_bytes();desc={"bytes":len(raw),"sha256":c.digest(raw),"type":"image/png"}
        retrieve=lb.retrieve
        def fake(*args,**kw):
            self.assertIsNone(args[2])
            return retrieve(*args,**kw,download=lambda *_:(desc,raw))
        with patch.object(lb,"location",return_value=location),patch.object(ne,"policy",return_value={"launchbox":1}),patch.object(lb,"retrieve",side_effect=fake):
            with closing(lb.open_index()) as db:
                self.assertEqual(lb.match(db,"wii",title,None,"gameid=2")[1],"IDENTITY_REVIEW")
            args=dict(platform="wii",provider="launchbox",limit=1,gids=[self.native_gid])
            r=ne.repair_native(lib,lib.manifest["generation"],self.root/"repair",**args)
            self.assertEqual(r["changed"],1)
            with self.assertRaisesRegex(ValueError,"NATIVE_PROVIDER_NO_DIRECT_ADAPTER"):
                ne.repair_native(lib,lib.manifest["generation"],self.root/"bad",**{**args,"provider":"igdb"})
        updated=Library.load(self.repo,self.mixed_ref,self.key,self.root/"repair/candidate")
        row=updated.games[self.native_gid]
        self.assertEqual(row["description"],"Manual")
        self.assertEqual(row["rating"],0)
        self.assertEqual(row["developer"],"Fixture")
        self.assertEqual(row["release_date"],"2010-01-02")
        self.assertEqual(updated.image(self.native_gid,"logo"),raw)
        self.assertEqual(updated.resolver,lib.resolver)
        self.assertEqual(updated.games[self.gid],lib.games[self.gid])
        self.assertEqual(self.db.read_bytes(),self.before)
        cmd=command("scrape-repair",{"dist":self.repo,"ref":self.mixed_ref,"stage":"","public-key":self.key,
            "generation":lib.manifest["generation"],"worker":self.root/"worker.py","database":self.db,
            "provider":"launchbox","limit":"1","games":self.native_gid,"native-platform":"wii","approved":True},self.root/"result")
        self.assertIn("--native-platform=wii",cmd)

if __name__=="__main__":unittest.main()
