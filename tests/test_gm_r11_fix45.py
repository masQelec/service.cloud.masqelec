"""Incremental editorial and publication gates; only synthetic local Git."""
import json
from unittest import TestCase
from unittest.mock import patch, Mock
from lib import gaming_catalog as c, gaming_navigation as nav
from gaming_manager import direct_revision, build_editorial_candidate, editorial_mapping
from gaming_manager_desktop_model import Library, command
from gaming_manager_operations import edit_candidate, signed_commit
from gaming_manager_publish import prepare_commit, publish, BRANCH
from gaming_ubuntu_stage import GitBaseline, write_file
import test_r26_gaming_manager_operations as old

class Fix45(TestCase):
    setUp=old.OperationsTests.setUp
    git=old.OperationsTests.git
    prepare=old.OperationsTests.prepare
    load=old.OperationsTests.load
    scan=old.OperationsTests.scan

    def test_editorial_truth_not_historical_receipt(self):
        self.prepare()
        lib=self.load()
        lib.statuses[self.gid]=(lib.games[self.gid]["resource_revision"],None,"INCOMPLETE")
        self.assertEqual(lib.state(self.gid),"INCOMPLETE")
        lib.games[self.gid]["images"]={k:self.asset for k in nav.MEDIA}
        lib.games[self.gid]["description"]="Descripción"
        self.assertEqual(lib.state(self.gid),"READY")
        self.assertEqual(lib.worker_state(self.gid),"INCOMPLETE")
        self.assertEqual(lib.counts(),{"READY":1})
        self.assertEqual(lib.select(state="INCOMPLETE"),[])
        self.assertEqual(self.db.read_bytes(),self.before)

    def test_edit_signed_baseline_without_global_scan(self):
        self.prepare()
        lib=self.load(False); lib.public=self.public
        out=self.root/"edited"
        edit_candidate(lib,self.gid,lib.manifest["generation"],{"title":"Actualizado"},{},out)
        view=Library.load(self.repo,self.ref,self.key,out,self.db)
        self.assertEqual(view.games[self.gid]["title"],"Actualizado")
        self.assertEqual(view.resolver,lib.resolver)
        self.assertEqual(self.db.read_bytes(),self.before)
        cmd=command("edit",{"dist":self.repo,"ref":self.ref,"stage":"","public-key":self.key,
            "generation":lib.manifest["generation"],"request":self.root/"request.json",
            "request-sha256":"a"*64},self.root/"out")
        self.assertFalse(any(x.startswith("--stage=") for x in cmd))

    def test_incremental_rebuild_preserves_mapping_and_changes(self):
        self.prepare()
        lib=self.load(); lib.public=self.public
        mapping=editorial_mapping(lib)
        body={"schema":2,"library":nav.LIBRARY,"inventory_generation":mapping["generation"],
              "games":{self.gid:{"resource_revision":lib.games[self.gid]["resource_revision"],
                  "metadata":{"title":"Nuevo título"},"images":{}}}}
        raw=c.encode(body); batch=self.root/c.digest(raw)
        write_file(batch,"editorial.json",raw)
        out=self.root/"editorial"
        with patch("gaming_manager.direct_scan",side_effect=AssertionError("global inventory")):
            build_editorial_candidate(lib,self.public,out,[batch])
        view=Library.load(self.repo,self.ref,self.key,out,self.db)
        self.assertEqual(view.games[self.gid]["title"],"Nuevo título")
        self.assertEqual(view.games[self.gid]["images"],lib.games[self.gid]["images"])
        self.assertEqual((out/"mapping.json").read_bytes(),(lib.stage/"mapping.json").read_bytes())
        self.assertEqual(self.db.read_bytes(),self.before)

    def test_batched_git_media_bounded_and_hash_checked(self):
        assets=[]
        for i in range(100):
            raw=b"\x89PNG\r\n\x1a\n"+str(i).encode()
            image={"type":"image/png","bytes":len(raw),"sha256":c.digest(raw)}
            write_file(self.repo,c.media_path(image),raw); assets.append(image)
        bad={"type":"image/png","bytes":9,"sha256":"a"*64}
        write_file(self.repo,c.media_path(bad),b"\x89PNG\r\n\x1a\nX")
        self.git("add",".");self.git("commit","-qm","fixture media")
        b=GitBaseline(self.repo,self.git("rev-parse","HEAD").decode().strip())
        with patch.object(b,"git",wraps=b.git) as calls:
            b.verify_media(assets)
            self.assertEqual(calls.call_count,2)
            print("GIT_MEDIA_PROCESSES_100=2; PREVIOUS=200")
        with self.assertRaises(ValueError): b.verify_media([bad])
        with self.assertRaises(ValueError): b.verify_media([{**assets[0],"bytes":1}])

    def test_targeted_remote_revision(self):
        remote=Mock()
        remote.path.return_value="fixture:roms/gba/A.gba"
        doc={"Name":"A.gba","IsDir":False,"Size":14,"ModTime":"2026-01-01T00:00:00Z"}
        remote.run.return_value=json.dumps(doc)
        path="roms/gba/A.gba"
        from gaming_ubuntu_download import timestamp
        self.assertEqual(direct_revision(remote,path),c.digest(c.encode([path,14,timestamp(doc["ModTime"])])))
        remote.run.assert_called_once_with("lsjson",remote.path.return_value,"--stat","--no-mimetype")
        remote.run.return_value=json.dumps({**doc,"IsDir":True})
        with self.assertRaises(ValueError):direct_revision(remote,path)

    def test_prepared_publication_reuses_signed_child_and_checks_inventory(self):
        self.prepare()
        lib=self.load(); lib.public=self.public
        with patch.object(self,"scan",wraps=self.scan) as scan:
            signed=signed_commit(lib,lib.manifest["generation"],self.keys,self.root/"sealed",scan)
            self.assertEqual(scan.call_count,1)
        out=self.root/"publish";out.mkdir()
        with patch.object(self,"scan",wraps=self.scan) as scan:
            report=prepare_commit(self.repo,self.ref,signed["commit"],self.public,None,None,scan,out)
            self.assertEqual(scan.call_count,1)
        self.assertEqual(report["commit"],signed["commit"])
        self.assertEqual(self.git("rev-parse","HEAD").decode().strip(),self.ref)
        with patch("gaming_manager_publish.check_origin"),patch("gaming_manager_publish.remote_head",return_value="a"*40),patch("gaming_manager_publish.git") as git:
            with self.assertRaisesRegex(ValueError,"REMOTE_HEAD_CHANGED"):publish(self.repo,report)
            git.assert_not_called()
