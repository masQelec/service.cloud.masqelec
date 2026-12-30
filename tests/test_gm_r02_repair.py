"""Offline multiprovider repair: no real mount or provider requests."""
import runpy
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from PIL import Image

from lib import gaming_catalog as c, gaming_navigation as nav
from gaming_manager_desktop_model import Library, command
from gaming_manager_operations import WORKER_FILES
from gaming_ubuntu_stage import write_file
from gaming_manager_workspace import check_submission
import gaming_manager_repair as repair
import test_r26_gaming_manager_operations as fixtures


class Rules(unittest.TestCase):
    def test_fill_only_and_title_matching(self):
        row={"title":"The Game","description":"Manual","images":{"cover":{"old":True}},"genre":"Acción"}
        entry={"metadata":{"title":"THE GAME","description":"New","genre":"New","developer":"Studio"},
               "images":{"cover":{"new":True},"logo":{"new":True}}}
        self.assertEqual(repair.additions(row,entry),{"metadata":{"developer":"Studio"},"images":{"logo":{"new":True}}})
        self.assertIsNone(repair.additions(row,{**entry,"metadata":{"title":"The Game II"}}))
        self.assertEqual(repair.additions(row,entry,{"metadata":{"developer":"Other"},"images":{"logo":{}}}),
                         {"metadata":{},"images":{}})
    def test_only_missing_roms(self):
        row={"title":"A","platform":"gba","description":"","images":{}}
        lib=SimpleNamespace(games={"a":row,"b":row,"native":row,
                                   "full":{**row,"description":"Done","images":{k:{} for k in nav.MEDIA}}},
                            resolver={"a":"roms/gba/a","b":"ports/a","full":"roms/gba/full"})
        rows=repair.plan(lib)
        self.assertEqual({r["game"] for r in rows},{"a","b"})
        self.assertEqual([r["game"] for r in rows if r["qualified"]],["a"])
    def test_policy_requires_private_explicit_permission(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"policy.json"
            doc={"schema":1,"providers":{"thegamesdb":{"max_queries":5,"redistribution_authorized":True}}}
            p.write_bytes(c.encode(doc)); p.chmod(0o600)
            self.assertEqual(repair.policy(p),{"thegamesdb":5})
            doc["providers"]["thegamesdb"]["redistribution_authorized"]=False
            p.write_bytes(c.encode(doc))
            with self.assertRaisesRegex(ValueError,"POLICY_INVALID"): repair.policy(p)
            p.chmod(0o644)
            with self.assertRaisesRegex(ValueError,"PRIVATE_REQUIRED"): repair.policy(p)
    def test_provider_credentials_not_reused(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"config"
            p.write_text('[main]\nuserCreds="screen:secret"\n[igdb]\nuserCreds="id:token"\n'); p.chmod(0o600)
            self.assertTrue(repair.credential_ready(p,"screenscraper"))
            self.assertTrue(repair.credential_ready(p,"igdb"))
            self.assertFalse(repair.credential_ready(p,"mobygames"))
    def test_quota_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"log"
            p.write_text("requests remaining: 199")
            self.assertTrue(repair.quota_stop(p,"screenscraper"))
            p.write_text("HTTP status 429")
            self.assertTrue(repair.quota_stop(p,"igdb"))
            p.write_text("requests remaining: 250")
            self.assertFalse(repair.quota_stop(p,"screenscraper"))
    def test_command_and_workspace_fence(self):
        common={"dist":"/d","ref":"ref","public-key":"/k","stage":"/s","generation":"g",
                "worker":"/worker","database":"/db","provider":"auto","limit":"5","approved":True}
        with patch("gaming_manager_workspace.read",return_value=common):
            check_submission(Path("/state"),"scrape-repair",common)
            with self.assertRaisesRegex(ValueError,"DATABASE_CHANGED"):
                check_submission(Path("/state"),"scrape-repair",{**common,"database":"/other"})
        self.assertIn("--provider=auto",command("scrape-repair",common,Path("/result")))
        with self.assertRaisesRegex(ValueError,"APPROVAL_REQUIRED"):
            command("scrape-repair",{**common,"approved":False},Path("/result"))


class Integration(unittest.TestCase):
    setUp=fixtures.OperationsTests.setUp
    git=fixtures.OperationsTests.git
    prepare=fixtures.OperationsTests.prepare
    load=fixtures.OperationsTests.load
    scan=fixtures.OperationsTests.scan

    def test_fallback_candidate_preserves_manual_media_and_db(self):
        self.prepare()
        lib=self.load()
        lib.public=self.public
        path=lib.resolver[self.gid]
        root=self.root
        home=root/"home"
        base=home/"GitHub/gamingcloud-scraper/skyscraper"
        (base/"state").mkdir(parents=True)
        exporter=home/"GitHub/EmuELEC-Addon/tools/prepare-retrobat-editorial.py"
        exporter.parent.mkdir(parents=True); exporter.write_text("# fake exporter")
        worker_dir=root/"worker"; worker_dir.mkdir()
        pins={}
        for name in (*WORKER_FILES,repair.ADAPTER):
            (worker_dir/name).write_text(name)
            pins[name]=c.digest((worker_dir/name).read_bytes())
        state=root/"lease"
        image=Image.new("RGB",(2,2),(255,0,0))
        file=root/"logo.png"; image.save(file)
        raw_logo=file.read_bytes()
        logo={"sha256":c.digest(raw_logo),"bytes":len(raw_logo),"type":"image/png"}
        providers=[]
        def fake_run(cmd,log,fds,timeout=1800):
            if "-s" in cmd:
                name=cmd[cmd.index("-s")+1]
                providers.append(name)
                log.write_text("requests remaining: 999")
                if name=="screenscraper":
                    return
                cache=Path(cmd[cmd.index("-d")+1]); (cache/"db.xml").touch(); (cache/"quickid.xml").touch()
            else:
                index=Path(cmd[cmd.index("--output")+1])
                mapping=c.decode(Path(cmd[cmd.index("--mapping")+1]).read_bytes())
                raw=c.encode({"schema":2,"library":nav.LIBRARY,"inventory_generation":mapping["generation"],
                              "games":{self.gid:{"resource_revision":lib.games[self.gid]["resource_revision"],
                              "metadata":{"title":lib.games[self.gid]["title"],"description":"New"},
                              "images":{"cover":logo,"logo":logo}}}})
                batch=index/c.digest(raw)
                write_file(batch,"editorial.json",raw)
                write_file(batch,c.media_path(logo),raw_logo)
        def adapter_prepare(cache,roms,platform,out,**kw):
            write_file(out,"index.json",c.encode({"schema":"retrobat-editorial/1","games":{path:{}}}))
        fake={"BINARY_SHA":"fake","file_sha":lambda _:"fake","inspect_config":lambda _:None,
              "EXCLUDED":set(repair.EXCLUDED),"revision":lambda root,p:(lib.games[self.gid]["resource_revision"],"stamp"),
              "run":fake_run,"module":lambda *a:SimpleNamespace(prepare=adapter_prepare),
              "validate_delivery":lambda directory,mapping,selected:{self.gid:{"batch":next(directory.iterdir()).name}}}
        actual_run=subprocess.run
        def run(*a,**kw):
            return SimpleNamespace(stdout=b"--query") if str(a[0][0])=="/usr/local/bin/Skyscraper" else actual_run(*a,**kw)
        live=self.scan()
        with patch.object(repair,"worker_base",return_value=base), patch.object(repair,"policy",return_value={"screenscraper":1,"thegamesdb":1}), \
             patch.object(repair,"credential_ready",return_value=True), patch.object(repair,"discover",return_value=SimpleNamespace(mount=self.mount)), \
             patch.object(repair,"require_stable_mount"), patch.object(repair,"DirectRead"), patch.object(repair,"direct_scan",return_value=live), \
             patch.object(repair,"STATE",state), patch.object(repair.Path,"home",return_value=home), \
             patch.object(repair,"WORKER_FILES",{n:pins[n] for n in WORKER_FILES}),patch.object(repair,"ADAPTER_SHA",pins[repair.ADAPTER]), \
             patch.object(runpy,"run_path",return_value=fake), patch.object(subprocess,"run",side_effect=run):
            report=repair.repair(lib,lib.manifest["generation"],worker_dir/"gamingcloud-worker.py",self.db,root/"repair",limit=1)
        self.assertEqual(providers,["screenscraper","thegamesdb"])
        self.assertEqual(report["changed"],1)
        self.assertEqual(report["origins"][self.gid]["logo"],"thegamesdb")
        final=Library.load(self.repo,self.ref,self.key,root/"repair/candidate")
        self.assertEqual(final.games[self.gid]["images"]["cover"],lib.games[self.gid]["images"]["cover"])
        self.assertEqual(final.image(self.gid,"logo"),raw_logo)
        self.assertEqual(self.db.read_bytes(),self.before)
        self.assertEqual(self.load().games,lib.games)


if __name__=="__main__":
    unittest.main()
