"""Synthetic crypt and genuine C13/R30 integration; no physical account."""
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock

from lib import gaming_catalog as c, gaming_navigation as nav, gaming_download_manifest as m
from lib import gaming_direct_policy as policy, gaming_github
from gaming_manager import (ImportRemote, direct_scan, build_candidate, require_stable_mount,
                            scraper_preview)
from gaming_import import plan
from gaming_import_transfer import execute, fingerprint
from gaming_remote_qualification import DirectRead, private_config
from gaming_ubuntu_download import Source, prepare, manifest_path, timestamp
import test_r26_ubuntu_stage as existing


class ManagerTests(unittest.TestCase):
    setUp = existing.StageTests.setUp
    git = existing.StageTests.git
    def scanner(self):
        versions = {}
        return nav.index(nav.walk_slot(self.mount, versions=versions), versions=versions, resolver=True)

    def test_incremental_C13(self):
        out = self.root / "manager"
        batches = list((self.base / "batches").iterdir())
        report = build_candidate(self.baseline, self.public, self.scanner, out, batches)
        self.assertEqual(report["editorial"], {"APPLIED": 1})
        self.assertEqual(report["new_media"], 1)
        self.assertEqual(report["candidate"]["revision"], 16)
        self.assertFalse(report["published"])
        index = nav.validate_index((out / nav.object_path(report["candidate"])).read_bytes())
        self.assertEqual(index["games"][self.gid]["title"], "New title")

    def test_catalogue_sealed_with_original_key(self):
        out = self.root / "sealed"
        report = build_candidate(self.baseline, self.public, self.scanner, out,
                                 list((self.base / "batches").iterdir()), key_directory=self.keys)
        self.assertTrue(report["signed"])
        candidate = nav.manifest((out / nav.MANIFEST).read_bytes())
        resolved = c.decode((out / nav.resolver_path(candidate)).read_bytes())
        nav.authenticate_binding(candidate, resolved,
            c.decode((out / nav.binding_path(candidate)).read_bytes()), public_key=self.public)

    def test_missing_blocks_before_output(self):
        (self.mount / "roms/gba/A.gba").unlink()
        out = self.root / "missing"
        with self.assertRaisesRegex(ValueError, "MISSING_GAMES"):
            build_candidate(self.baseline, self.public, self.scanner, out)
        self.assertFalse(out.exists())

    def test_new_platform_and_no_change(self):
        out = self.root / "unchanged"
        report = build_candidate(self.baseline, self.public, self.scanner, out)
        self.assertEqual(report["candidate"], self.old)
        other = self.mount / "roms/newplatform/B.gba"
        other.parent.mkdir()
        other.write_bytes(b"fixture")
        report = build_candidate(self.baseline, self.public, self.scanner, self.root / "new")
        self.assertEqual(report["counts"]["added"], 1)
        self.assertEqual(report["counts"]["unchanged"], 1)

    def test_sign_with_existing_contract(self):
        class Fixture:
            def identity(inner, path):
                s = (self.mount / path).stat()
                return s.st_dev,s.st_ino,s.st_size,s.st_ctime_ns,s.st_mtime_ns
            @contextmanager
            def open(inner, path, identity):
                with (self.mount / path).open("rb") as stream:
                    yield stream
        key = (self.keys / "navigation-signing.pem").read_bytes()
        out = self.root / "manifests"
        report = prepare(self.baseline, self.public, None, Fixture(), [self.gid], out, private=key)
        v = m.authenticate((out / manifest_path(self.gid)).read_bytes(), self.public)
        self.assertEqual(v.digest, report["games"][self.gid]["digest"])
        self.assertTrue(gaming_github.CONTENT_PATH.fullmatch(manifest_path(self.gid)))
        with self.assertRaises(ValueError):
            prepare(self.baseline, self.public, None, Fixture(), [self.gid]*2, self.root/"dup")

    def test_signed_policy_and_github_administrative_receive(self):
        from base64 import b64encode
        from gaming_ubuntu_download import verified_policy
        from lib import gaming_download_runtime as runtime
        policy_body = {"schema": policy.CAPABILITY, "library": nav.LIBRARY,
                       "revision": 1, "games": {}}
        key = self.keys / "navigation-signing.pem"
        message = self.root / "policy-message"
        message.write_bytes(policy.signed_bytes(policy_body))
        sig = subprocess.check_output(["openssl","pkeyutl","-sign","-rawin","-inkey",
                                       str(key),"-in",str(message)])
        raw = c.encode({"body":policy_body,"signature":b64encode(sig).decode()})
        self.assertEqual(verified_policy(raw,self.public)["body"],policy_body)
        with self.assertRaises(ValueError):
            verified_policy(c.encode({"body":dict(policy_body, revision=2),
                                      "signature":b64encode(sig).decode()}),self.public)
        ledger, store, transport = Mock(), Mock(), Mock()
        ledger.active.return_value = None
        transport.read.return_value = b"fixture"
        verified = SimpleNamespace(body={"game_id": self.gid})
        profile = self.root / "profile"
        profile.mkdir(mode=0o700)
        with patch.object(runtime.gaming_editorial,"role",return_value="MASTER"), \
             patch.object(nav,"PROFILE",profile), patch.object(nav,"navigation_key",return_value=self.public), \
             patch.object(runtime.d,"Ledger",return_value=ledger), \
             patch.object(runtime,"store",return_value=store), \
             patch.object(runtime,"authorized",return_value=False), \
             patch.object(gaming_github,"consumer_transport",return_value=transport), \
             patch.object(m,"authenticate",return_value=verified), \
             patch.object(runtime,"source",side_effect=AssertionError("legacy remote")):
            self.assertIs(runtime.receive(self.gid,github=True),verified)
            transport.read.assert_called_once_with(manifest_path(self.gid), m.MAX_MANIFEST)
            store.put.assert_called_once_with(verified)
            ledger.close.assert_called_once()

    def test_scraper_actual_planner(self):
        path = os.environ.get("R26_SKYSCRAPER_PLANNER")
        if not path:
            self.skipTest("Skyscraper planner source not supplied")
        out = self.root / "catalog"
        build_candidate(self.baseline, self.public, self.scanner, out)
        db = self.root / "baseline.sqlite"
        subprocess.run(["python3", path, "--mapping", str(out/"mapping.json"),
                        "--database", str(db)], check=True, stdout=subprocess.DEVNULL)
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("UPDATE jobs SET status='READY', processed_revision=resource_revision")
        before = db.read_bytes()
        other = self.mount / "roms/newplatform/B.gba"
        other.parent.mkdir(); other.write_bytes(b"fixture")
        out2 = self.root / "catalog2"
        build_candidate(self.baseline, self.public, self.scanner, out2)
        result = scraper_preview(Path(path), db, out2/"mapping.json", self.root/"preview")
        self.assertEqual(result["counts"], {"READY": 1, "NEW": 1})
        self.assertEqual(db.read_bytes(), before)
        self.assertEqual(result["scraper_requests"], 0)


@unittest.skipUnless(shutil.which("rclone"), "rclone required")
class CryptTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.raw = self.root / "ciphertext"
        self.raw.mkdir()
        self.mount = self.root / "mock-mount"
        self.mount.mkdir()
        self.source = self.root / "source"
        self.source.mkdir()
        self.config = self.root / "rclone.conf"
        def obscure(value):
            return subprocess.check_output(["rclone","obscure",value]).decode().strip()
        self.config.write_text("[users_gaming_1]\ntype=crypt\nremote="+str(self.raw)+"\n"
            "filename_encryption=off\ndirectory_name_encryption=false\npassword="+obscure("fixture-key")+
            "\npassword2="+obscure("fixture-salt")+"\n")
        self.config.chmod(0o600)
        self.binding = SimpleNamespace(config=self.config, mount=self.mount, binary=shutil.which("rclone"),
            readonly=True, cache_mode="off", cache_dir=self.root/"cache", check=lambda:None)
        self.file = self.source / "Synthetic.gba"
        self.file.write_bytes(b"fixture" * 150000 + b"tail")
        self.doc = plan(self.source,self.mount,"gba")
        self.sha = fingerprint(self.doc)
        self.dest = self.doc["files"][0]["destination"]

    def adapter(self):
        return ImportRemote(self.binding, "a"*32, {self.dest:(self.sha,)}, True)

    def test_real_crypt_transfer_resume_manifest(self):
        remote = self.adapter()
        with patch("gaming_manager.qualified"):
            promote = remote.promote
            remote.promote = Mock(side_effect=InterruptedError)
            with self.assertRaises(InterruptedError):
                execute(self.doc,self.sha,self.root/"state",remote,authorized=True)
            remote.promote = promote
            receipt = execute(self.doc,self.sha,self.root/"state",remote,authorized=True)
            self.assertEqual(receipt["files"][self.dest]["status"],"VERIFIED")
            execute(self.doc,self.sha,self.root/"state",remote,authorized=True)
        ciphertext = (self.raw/(self.dest+".bin")).read_bytes()
        self.assertNotEqual(ciphertext,self.file.read_bytes())
        self.assertNotIn(b"fixture"*50,ciphertext)
        direct = DirectRead(self.binding)
        for root in nav.ROOTS:
            (self.raw/root).mkdir(exist_ok=True)
        inventory = direct_scan(direct)
        gid = nav.game_id(self.dest)
        source = Source(direct)
        self.assertEqual(inventory["games"][gid]["resource_revision"],
                         policy.revision(self.dest,source.identity(self.dest)))
        index, paths = nav.split_index(inventory)
        doc = {"index":index,"resolver":{"paths":paths},"binding":True}
        body = m.build(gid,m.closure(doc,gid,None),source)
        self.assertEqual(body["resources"][0]["sha256"],c.digest(self.file.read_bytes()))
        self.assertEqual(len(body["resources"][0]["range_integrity"]["digests"]),2)

    def test_writer_conditions_and_collision(self):
        self.binding.readonly=False
        self.binding.cache_mode="full"
        with patch("gaming_manager.cache_observation",return_value=("NO_DIRTY_METADATA_OBSERVED",0)):
            require_stable_mount(self.binding)
        with patch("gaming_manager.cache_observation",return_value=("DIRTY",1)):
            with self.assertRaisesRegex(ValueError,"VFS_WRITES_PENDING"):
                require_stable_mount(self.binding)
        self.binding.cache_mode="off"
        with self.assertRaises(ValueError):
            ImportRemote(self.binding,"a"*32,{self.dest:(self.sha,)},False)
        self.binding.readonly=True
        remote=self.adapter()
        with patch("gaming_manager.qualified"):
            execute(self.doc,self.sha,self.root/"state",remote,authorized=True)
            self.file.write_bytes(b"conflict")
            doc=plan(self.source,self.mount,"gba")
            sha=fingerprint(doc)
            with self.assertRaises(ValueError):
                execute(doc,sha,self.root/"state",
                        ImportRemote(self.binding,"a"*32,{self.dest:(sha,)},True),authorized=True)
        self.assertEqual(remote.digest(self.dest)[1],self.doc["files"][0]["sha256"])

    def test_crypt_account_fingerprint(self):
        # Fake binding only: never connect to OneDrive.
        self.config.write_text("[users_gaming_1]\ntype=crypt\nremote=inner:\nfilename_encryption=off\n"
            "directory_name_encryption=false\npassword=x\npassword2=y\n[inner]\ntype=onedrive\n"
            "drive_id=fixture\ntoken=one\n")
        first=private_config(self.config)
        self.config.write_text(self.config.read_text().replace("token=one","token=two"))
        self.assertEqual(first,private_config(self.config))
        self.config.write_text(self.config.read_text().replace("password=x","password=z"))
        self.assertNotEqual(first,private_config(self.config))

    def test_timestamp_exact(self):
        self.assertEqual(timestamp("1970-01-01T00:00:00.123456789Z"),123456789)
