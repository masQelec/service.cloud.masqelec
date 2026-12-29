import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, Mock
from contextlib import nullcontext
from urllib.error import HTTPError

from lib import gaming_catalog as c, gaming_navigation as nav, gaming_github as github
from lib import gaming_catalog_runtime as runtime
from lib import gaming_backend_preflight as preflight
import gaming_ubuntu_stage as stage

class ConsumerTests(unittest.TestCase):
    def test_both_roles_only_sync_even_with_old_write_token(self):
        for role in ("MASTER", "CLIENT"):
            with self.subTest(role=role), TemporaryDirectory() as home:
                schedule, store = Mock(), Mock()
                store.sync.return_value = "ACTIVATED"
                with patch.object(nav, "Store", return_value=store), \
                     patch.object(nav.q, "closed", return_value=False), \
                     patch.object(nav.q, "operation", return_value=nullcontext()), \
                     patch.object(nav.q, "read_state", return_value={"publish_token": "old-test"}), \
                     patch.object(nav.github, "consumer_transport") as transport, \
                     patch.object(nav, "direct_receipts", side_effect=AssertionError("producer scan")):
                    nav.tick(schedule, role, Path(home), True, lambda: False)
                    schedule.run.assert_called_once()
                    job, interval, config, action = schedule.run.call_args.args
                    self.assertEqual((job, interval), ("gaming_navigation_sync", 300))
                    self.assertTrue(action())
                    self.assertEqual(transport.call_args.kwargs["read_token"], None)
                    store.sync.assert_called_once()
                    store.publish.assert_not_called()

    def test_public_reader_bounded_path_no_credentials(self):
        reader = github.PublicGamingReader()
        response = Mock(status=200)
        response.read.return_value = b"abc"
        reader.opener = Mock()
        reader.opener.open.return_value.__enter__ = Mock(return_value=response)
        reader.opener.open.return_value.__exit__ = Mock(return_value=False)
        self.assertEqual(reader.read(nav.MANIFEST, 3), b"abc")
        req = reader.opener.open.call_args.args[0]
        self.assertEqual(req.full_url, "https://raw.githubusercontent.com/masQelec/cloud.masqelec/refs/heads/"
                         + github.LAB_BRANCH + "/" + nav.MANIFEST)
        self.assertIsNone(req.get_header("Authorization"))
        response.read.assert_called_once_with(4)
        with self.assertRaises(ValueError):
            reader.read("firmware/21/manifest.json", 10)
        response.read.return_value = b"abcd"
        with self.assertRaises(OSError):
            reader.read(nav.MANIFEST, 3)
        reader.opener.open.side_effect = HTTPError(req.full_url, 404, "missing", {}, None)
        self.assertIsNone(reader.read(nav.MANIFEST, 3))

    def test_read_token_cannot_write(self):
        with patch.object(github, "https_contents_request") as factory:
            reader = github.consumer_transport(read_token="fixture")
            factory.assert_called_once_with(read_token="fixture")
            with self.assertRaises(PermissionError):
                reader.put_immutable(nav.MANIFEST, b"x")

    def test_legacy_configured_never_reads_signer_or_inbox(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            conf = root / "config.json"
            conf.write_bytes(c.encode({"role": "MASTER", "branch": github.LAB_BRANCH,
                "library_id": "test", "public_keys": {"key": "public.pem"},
                "publish_token": "fixture", "signing_key": "missing.pem"}))
            conf.chmod(0o600)
            (root / "public.pem").write_bytes(b"fixture")
            with patch.object(runtime.catalog, "Contract"), patch.object(runtime.catalog, "LocalCatalog"), \
                 patch.object(runtime, "schema_validator"), patch.object(runtime, "local_signer") as signer, \
                 patch.object(runtime.gaming_github, "consumer_transport") as transport:
                configured = runtime.configured(root, root, conf, lambda: False)
                self.assertIsNone(configured.publish)
                signer.assert_not_called()
                self.assertIsNone(transport.call_args.kwargs["read_token"])

    def test_public_guard_before_http(self):
        reader = github.PublicGamingReader(guard=Mock(side_effect=BlockingIOError))
        reader.opener = Mock()
        with self.assertRaises(BlockingIOError):
            reader.read(nav.MANIFEST, 4096)
        reader.opener.open.assert_not_called()


class StageTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / "dist"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "user.email", "test@localhost")
        self.git("config", "user.name", "Test")
        keys = self.keys = self.root / "keys"
        keys.mkdir(mode=0o700)
        key = keys / "navigation-signing.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "ED25519", "-out", str(key)], check=True)
        key.chmod(0o600)
        self.public = subprocess.check_output(["openssl", "pkey", "-in", str(key), "-pubout"])
        p = patch.object(nav.r48, "KEY_SHA256", c.digest(self.public))
        p.start()
        self.addCleanup(p.stop)
        self.mount = self.root / "source"
        for name in nav.ROOTS:
            (self.mount / name).mkdir(parents=True)
        path = self.mount / "roms/gba/A.gba"
        path.parent.mkdir()
        path.write_bytes(b"synthetic data")
        versions = {}
        doc = nav.index(nav.walk_slot(self.mount, versions=versions), versions=versions, resolver=True)
        self.gid = nav.game_id("roms/gba/A.gba")
        indexed, paths = nav.split_index(doc)
        raw = c.encode(indexed)
        self.old = {"schema": nav.VERSION, "library": nav.LIBRARY, "revision": 15,
                    "generation": c.digest(raw), "bytes": len(raw)}
        resolver = nav.resolver_object(self.old, paths)
        binding = nav.sign_binding(self.old, resolver, keys, public_key=self.public)
        for name, payload in ((nav.MANIFEST, c.encode(self.old)), (nav.object_path(self.old), raw),
                              (nav.resolver_path(self.old), c.encode(resolver)),
                              (nav.binding_path(self.old), c.encode(binding))):
            stage.write_file(self.repo, name, payload)
        self.git("add", ".")
        self.git("commit", "-qm", "baseline")
        self.ref = self.git("rev-parse", "HEAD").decode().strip()
        self.baseline = stage.GitBaseline(self.repo, self.ref)
        self.base = self.root / "scraper"
        batches = self.base / "batches"
        self.image = b"\x89PNG\r\n\x1a\n" + b"synthetic"
        self.asset = {"type": "image/png", "bytes": len(self.image), "sha256": c.digest(self.image)}
        body = {"schema": 2, "library": nav.LIBRARY, "inventory_generation": self.old["generation"],
                "games": {self.gid: {"resource_revision": indexed["games"][self.gid]["resource_revision"],
                                     "metadata": {"title": "New title"}, "images": {"cover": self.asset}}}}
        raw = c.encode(body)
        digest = c.digest(raw)
        stage.write_file(batches / digest, "editorial.json", raw)
        stage.write_file(batches / digest, c.media_path(self.asset), self.image)
        summary = c.encode({"generation": self.old["generation"], "output": str(batches),
                            "batches": [{"sha256": digest, "games": 1}]})
        stage.write_file(self.base, "reports/r26n13e-consolidation.json", summary)
        indexed["games"][self.gid].update(title="New title", images={"cover": self.asset})
        candidate = c.encode(indexed)
        p = patch.multiple(stage, GENERATION=self.old["generation"], SUMMARY_SHA=c.digest(summary),
                           BATCHES=((digest, 1),), BASE_GAMES=1, EDITORIAL_GAMES=1,
                           MEDIA_OBJECTS=1, MEDIA_BYTES=len(self.image),
                           CANDIDATE=c.digest(candidate), CANDIDATE_BYTES=len(candidate))
        p.start()
        self.addCleanup(p.stop)
        self.output = self.root / "stage"
        self.output.mkdir(mode=0o700)

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args])

    def prepared(self):
        with patch.object(Path, "is_mount", return_value=True):
            return stage.prepare(self.baseline, self.public, self.mount, self.base, self.output)

    def test_real_git_baseline_and_merge_integrity_and_tamper(self):
        result = self.prepared()
        self.assertFalse(result["signed"])
        self.assertFalse(result["published"])
        result = stage.verify(self.baseline, self.public, self.output)
        self.assertEqual(result["new_media"], 1)
        self.assertEqual(self.git("status", "--porcelain"), b"")
        self.assertFalse((self.output / nav.MANIFEST).exists())
        self.assertFalse((self.output / nav.binding_path(result["candidate"])).exists())
        (self.output / c.media_path(self.asset)).write_bytes(b"corrupt")
        with self.assertRaises(ValueError):
            stage.verify(self.baseline, self.public, self.output)

    def test_seal_and_local_commit_preserve_parent_and_refs(self):
        self.prepared()
        sealed = self.root / "sealed"
        stage.seal(self.baseline, self.public, self.output, self.keys, sealed)
        commit = stage.local_commit(self.baseline, self.public, self.output, sealed)
        self.assertEqual(self.git("rev-parse", "HEAD").decode().strip(), self.ref)
        self.assertEqual(self.git("status", "--porcelain"), b"")
        self.assertEqual(commit["files_changed"], 4 + 1)
        self.assertEqual(self.git("show", commit["commit"] + ":" + nav.MANIFEST),
                         c.encode(commit["candidate"]))
        self.assertEqual(self.git("show", commit["commit"] + ":" + nav.binding_path(self.old)),
                         self.git("show", self.ref + ":" + nav.binding_path(self.old)))
        signed = stage.GitBaseline(self.repo, commit["commit"])
        m, indexed, _ = stage.validate_baseline(signed, self.public)
        self.assertEqual(m["revision"], 16)
        self.assertEqual(indexed["games"][self.gid]["title"], "New title")

    def test_cancelled_sync_keeps_old_view_and_resumes_cached_media(self):
        self.prepared()
        sealed = self.root / "sealed"
        stage.seal(self.baseline, self.public, self.output, self.keys, sealed)
        commit = stage.local_commit(self.baseline, self.public, self.output, sealed)
        signed = stage.GitBaseline(self.repo, commit["commit"])
        profile = self.root / "client"
        profile.mkdir(mode=0o700)
        store = nav.Store(profile)
        with patch.object(nav, "navigation_key", return_value=self.public):
            self.assertEqual(store.sync(self.baseline), "ACTIVATED")
            reads = []
            class Transport:
                def read(inner, path, limit):
                    reads.append(path)
                    return signed.read(path, limit)
            path = c.media_path(self.asset)
            def stop_after_image():
                if path in reads:
                    raise BlockingIOError("Gaming admission")
            with self.assertRaises(BlockingIOError):
                store.sync(Transport(), stop_after_image)
            self.assertEqual(store.read()["manifest"]["revision"], 15)
            self.assertIn(path, reads)
            reads.clear()
            self.assertEqual(store.sync(Transport()), "ACTIVATED")
            self.assertNotIn(path, reads)
            self.assertEqual(store.read()["manifest"]["revision"], 16)

    def test_untrusted_key_rejected(self):
        with self.assertRaisesRegex(ValueError, "Untrusted"):
            stage.validate_baseline(self.baseline, b"false key")

    def test_changed_inventory_blocks_stage(self):
        (self.mount / "roms/gba/A.gba").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "RESOURCE_CHANGED"):
            self.prepared()

    def test_extra_file_blocks_verification(self):
        self.prepared()
        (self.output / "extra").write_bytes(b"unexpected")
        with self.assertRaisesRegex(ValueError, "STAGE_UNEXPECTED_FILES"):
            stage.verify(self.baseline, self.public, self.output)


if __name__ == "__main__":
    unittest.main()
