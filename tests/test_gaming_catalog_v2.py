"""Simulated GitHub only. Reuse the earlier synthetic catalogues as inputs."""
import base64
from copy import deepcopy
from importlib.util import find_spec
from io import BytesIO
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from lib import gaming_catalog as catalog, persistent_scheduler
from lib.firmware_signature import FirmwareSignatureError

DOCS = Path(__file__).resolve().parents[1] / "service.cloud.masqelec/docs"
OLD = DOCS / "catalog-v1-draft/fixtures"
MANIFEST = catalog.MANIFEST


class GitHubSimulation:
    def __init__(self):
        self.files = {}
        self.reads = []
        self.puts = []
        self.commits = []
        self.grouped_commits = []
        self.grouped_calls = 0
        self.fail_commit = False
        self.fail_path = None

    def read(self, path, limit):
        self.reads.append(path)
        if path == self.fail_path:
            raise OSError("offline")
        data = self.files.get(path)
        if data and len(data) > limit:
            raise ValueError("provider object limit")
        return data

    def put_immutable(self, path, data):
        if path in self.files:
            if self.files[path] != data:
                raise ValueError("immutable conflict")
            return
        self.puts.append(path)
        self.files[path] = data

    def put_navigation_grouped(self, objects, guard=lambda: None):
        guard()
        for path, raw in objects.items():
            guard()
            self.put_immutable(path, raw)
        return len(objects)

    def put_media_grouped(self, descriptors, loader, guard=lambda: None):
        from lib import gaming_catalog as c

        self.grouped_calls += 1
        pending = {}
        existing = 0

        for digest, descriptor in sorted(descriptors.items()):
            guard()

            if digest != descriptor["sha256"]:
                raise ValueError("Invalid grouped descriptor")

            path = c.media_path(descriptor)
            raw = c.check_media(loader(descriptor), descriptor)

            if path == self.fail_path:
                raise OSError("offline during grouped publication")

            if path in self.files:
                if self.files[path] != raw:
                    raise ValueError("immutable conflict")
                existing += 1
            else:
                pending[path] = raw

        guard()

        if pending:
            self.files.update(pending)
            self.puts.extend(pending)
            self.grouped_commits.append(tuple(sorted(pending)))

        return {
            "existing": existing,
            "uploaded": len(pending),
            "commits": int(bool(pending)),
        }

    def compare_and_swap(self, path, previous, current):
        if self.fail_commit:
            raise OSError("offline before manifest")
        if self.files.get(path) != previous:
            return False
        self.commits.append(path)
        self.files[path] = current
        return True


@unittest.skipUnless(find_spec("jsonschema") and shutil.which("openssl"), "lab schema and Ed25519 tools")
class CatalogV2Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from jsonschema import Draft202012Validator, FormatChecker
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.certdir = Path(folder.name)
        cls.private = cls.certdir / "synthetic.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "ED25519", "-out", str(cls.private)], check=True)
        cls.public = subprocess.check_output(["openssl", "pkey", "-in", str(cls.private), "-pubout"])
        cls.schema = {}
        for name in ("catalog", "manifest", "signature"):
            doc = json.loads((DOCS / f"catalog-v2-draft/{name}.schema.json").read_bytes())
            Draft202012Validator.check_schema(doc)
            cls.schema[name] = Draft202012Validator(doc, format_checker=FormatChecker())

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.remote = GitHubSimulation()
        self.artifacts = {}
        for revision in (1, 2):
            raw = (OLD / f"generations/r{revision:03d}/manifest.json").read_bytes()
            self.artifacts[revision] = self.prepare(raw)
        self.contract = catalog.Contract(self.artifacts[1][0]["library_id"], {"synthetic-publisher": self.public},
                                         lambda name, value: self.schema[name].validate(value))
        self.client = catalog.LocalCatalog(self.home, self.contract)

    def prepare(self, raw):
        manifest = catalog.decode(raw)
        manifest["schema"] = catalog.FORMAT
        objects = {}
        for entry in manifest["systems"].values():
            package = entry["package"]
            with zipfile.ZipFile(OLD / package["path"]) as archive:
                platform = catalog.decode(archive.read("catalog.json"))
            platform["schema"] = catalog.FORMAT
            data = catalog.build_zip(platform)
            package.update(path="gaming/" + package["path"], bytes=len(data), sha256=catalog.digest(data))
            objects[package["path"]] = data
            for game in platform["games"].values():
                for desc in game["media"].values():
                    path = catalog.media_path(desc)
                    objects[path] = (OLD / path.removeprefix("gaming/")).read_bytes()
        return manifest, objects

    def sign(self, raw):
        message = self.home / "message"
        message.write_bytes(catalog.DOMAIN + raw)
        sig = subprocess.check_output(["openssl", "pkeyutl", "-sign", "-rawin", "-inkey", str(self.private),
                                       "-in", str(message)])
        return catalog.encode({"schema": catalog.FORMAT, "key_id": "synthetic-publisher",
                               "algorithm": "Ed25519", "signature": base64.b64encode(sig).decode()})

    def push(self, revision):
        manifest, objects = self.artifacts[revision]
        raw = catalog.encode(manifest)
        return catalog.publish(self.contract, self.remote, raw, self.sign(raw), objects)

    def test_resource_selection_requires_intact_signed_local_generation(self):
        self.push(1)
        self.client.sync(self.remote)
        catalogs = self.client.local_view()
        system, platform = next(iter(catalogs.items()))
        game = next(iter(platform["games"]))
        self.remote.reads.clear()
        launch, resources = self.client.verified_selection(system, game)
        self.assertEqual(platform["games"][game]["launch"], launch)
        self.assertEqual(platform["resources"], resources)
        generation = self.client.state()["active"]
        self.assertEqual((launch, resources), self.client.verified_selection(system, game, expected_generation=generation))
        with self.assertRaisesRegex(ValueError, "generation changed"):
            self.client.verified_selection(system, game, expected_generation="0" * 64)
        self.assertEqual([], self.remote.reads)
        signature = self.client.path("signature", generation)
        signature.unlink()
        with self.assertRaises(FileNotFoundError):
            self.client.verified_selection(system, game)
        self.assertEqual("UNCHANGED", self.client.sync(self.remote))
        self.assertTrue(signature.exists())

    def test_signed_catalog_can_describe_more_than_64_required_resources(self):
        manifest, objects = self.artifacts[1]
        package = manifest["systems"]["psx"]["package"]
        with zipfile.ZipFile(BytesIO(objects[package["path"]])) as archive:
            platform = catalog.decode(archive.read("catalog.json"))
        selection = platform["games"]["two-disc"]["launch"]
        template = platform["resources"][selection["discs"][0]]
        for index in range(65):
            key = f"additional-{index}"
            selection["discs"].append(key)
            platform["resources"][key] = {**template, "path": f"roms/psx/demo/{key}.chd"}
        compressed = catalog.build_zip(platform)
        package.update(bytes=len(compressed), sha256=catalog.digest(compressed))
        objects[package["path"]] = compressed
        self.assertEqual(self.push(1), "PUBLISHED")
        self.assertEqual(self.client.sync(self.remote), "ACTIVATED")
        launch, _ = self.client.verified_selection("psx", "two-disc")
        self.assertEqual(67, len(launch["discs"]))

    def test_publisher_changes_only_nes_and_client_fetches_only_changed_objects(self):
        self.assertEqual(self.push(1), "PUBLISHED")
        self.assertEqual(self.client.sync(self.remote), "ACTIVATED")
        before = len(self.remote.puts)
        self.assertEqual(self.push(2), "PUBLISHED")
        self.assertEqual(self.remote.puts[before:], ["gaming/catalogs/nes/nes_20261214_r002.zip",
                                                    "gaming/catalogs/signatures/r2.json"])
        self.assertEqual(self.remote.commits, [MANIFEST, MANIFEST])
        self.remote.reads.clear()
        self.assertEqual(self.client.sync(self.remote), "ACTIVATED")
        self.assertEqual(self.remote.reads, [MANIFEST, "gaming/catalogs/signatures/r2.json",
                                             "gaming/catalogs/nes/nes_20261214_r002.zip"])
        self.remote.reads.clear()
        self.assertEqual(set(self.client.local_view()["nes"]["games"]), {"a", "c"})
        self.assertEqual(self.remote.reads, [])
        self.assertEqual(self.client.sync(self.remote), "UNCHANGED")
        self.assertEqual(self.remote.reads, [MANIFEST])
        manifest = self.client.state()["active"]
        stamp = self.client.path("version", manifest).read_text()
        self.assertTrue(stamp.startswith(manifest))
        self.assertIn("revision=2", stamp)

    def test_handoff_fixtures_verify_with_pinned_public_key(self):
        fixed = DOCS / "catalog-v2-draft/fixtures"
        contract = catalog.Contract(self.contract.library_id,
                                    {"synthetic-publisher": (fixed / "synthetic-publisher.pub.pem").read_bytes()},
                                    self.contract.validate)
        for revision in (1, 2):
            raw = (fixed / f"generations/r{revision:03d}/manifest.json").read_bytes()
            decoded = contract.manifest(raw)
            self.assertEqual(contract.authenticate(raw, (fixed / catalog.signature_path(decoded)).read_bytes()), decoded)
            _, media = catalog.catalogs_and_media(contract, decoded,
                                                   lambda package: (fixed / package["path"]).read_bytes())
            for path, descriptor in media.items():
                catalog.check_media((fixed / path).read_bytes(), descriptor)

    def test_builds_only_changed_platform_zip_from_completed_inventory(self):
        manifest, objects = self.artifacts[1]
        previous = catalog.catalogs_and_media(
            self.contract, manifest, lambda descriptor: objects[descriptor["path"]])[0]
        inventories = {system: {key: value[key] for key in ("games", "resources", "retired_games")}
                       for system, value in deepcopy(previous).items()}
        inventories["nes"]["games"]["a"]["title"] = "Updated synthetic game"
        options = {"revision": 2, "updated_at": "2026-12-15T00:50:00Z",
                   "key_id": "synthetic-publisher", "previous_manifest": manifest,
                   "previous_catalogs": previous}
        prepared, bundles = catalog.prepare_publication(self.contract, inventories, **options)
        self.assertEqual(prepared["systems"]["psx"], manifest["systems"]["psx"])
        self.assertEqual(list(bundles), ["gaming/catalogs/nes/nes_20261215_r002.zip"])
        self.assertEqual((prepared, bundles), catalog.prepare_publication(self.contract, inventories, **options))
        with self.assertRaisesRegex(ValueError, "missing"):
            catalog.prepare_publication(self.contract, {"nes": inventories["nes"]}, **options)

    def test_legacy_master_writer_entrypoint_is_retired(self):
        command = DOCS.parents[1] / "tools/cloud_gaming_master_activation.py"
        result = subprocess.run([sys.executable, str(command), "--remote"], capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)["reason"], "MASTER_READ_ONLY_POLICY")

    def test_port_scripts_are_separate_known_resources(self):
        platform = {
            "schema": catalog.FORMAT, "library_id": self.contract.library_id, "revision": 1, "system": "ports",
            "games": {"synthetic-port": {"title": "Synthetic", "media": {},
                                        "launch": {"port_script": "launch", "dependencies": ["data"], "bios": []}}},
            "resources": {
                "launch": {"kind": "port_script", "path": "ports_scripts/start.sh", "bytes": 1, "sha256": "a" * 64},
                "data": {"kind": "port_data", "path": "ports/demo/data.bin", "bytes": 1, "sha256": "b" * 64},
            },
            "retired_games": [],
        }
        self.assertEqual(self.contract.catalog(catalog.encode(platform), "ports", 1), platform)
        platform["resources"]["launch"]["path"] = "ports/start.sh"
        with self.assertRaisesRegex(ValueError, "Unsafe"):
            self.contract.catalog(catalog.encode(platform), "ports", 1)

    def test_interrupted_publication_commits_manifest_last_and_reuses_uploaded_objects(self):
        self.push(1)
        previous = self.remote.files[MANIFEST]
        self.remote.fail_commit = True
        with self.assertRaises(OSError):
            self.push(2)
        self.assertEqual(self.remote.files[MANIFEST], previous)
        after = self.remote.puts[:]
        self.remote.fail_commit = False
        self.assertEqual(self.push(2), "PUBLISHED")
        self.assertEqual(after, self.remote.puts)
        self.assertEqual(self.push(2), "UNCHANGED")

    def test_offline_or_bad_object_does_not_replace_local_generation(self):
        self.push(1)
        self.client.sync(self.remote)
        initial = self.client.state()
        self.push(2)
        path = self.artifacts[2][0]["systems"]["nes"]["package"]["path"]
        self.remote.fail_path = path
        with self.assertRaises(OSError):
            self.client.sync(self.remote)
        self.remote.fail_path = None
        original = self.remote.files[path]
        self.remote.files[path] = original[:-1] + bytes([original[-1] ^ 1])
        with self.assertRaisesRegex(ValueError, "integrity"):
            self.client.sync(self.remote)
        self.assertEqual(self.client.state(), initial)
        self.assertEqual(set(self.client.local_view()["nes"]["games"]), {"a", "b"})

    def test_rolls_back_locally_without_lowering_watermark_or_touching_personal(self):
        for folder in ("local", "usb", "saves"):
            path = self.home / folder
            path.mkdir()
            (path / "keep").write_text(folder)
        for revision in (1, 2):
            self.push(revision)
            self.client.sync(self.remote)
        accepted = self.client.state()["accepted"]
        self.assertTrue(self.client.rollback())
        self.assertEqual(self.client.state()["accepted"], accepted)
        self.assertEqual(set(self.client.local_view()["nes"]["games"]), {"a", "b"})
        self.assertEqual(self.client.sync(self.remote), "UNCHANGED")
        self.remote.files[MANIFEST] = catalog.encode(self.artifacts[1][0])
        with self.assertRaisesRegex(ValueError, "replay"):
            self.client.sync(self.remote)
        self.assertTrue(all((self.home / folder / "keep").read_text() == folder
                            for folder in ("local", "usb", "saves")))

    def test_untrusted_signature_and_no_space_keep_local_generation(self):
        self.push(1)
        self.client.sync(self.remote)
        initial = self.client.state()
        self.push(2)
        raw = self.remote.files[MANIFEST]
        self.remote.files[MANIFEST] = raw + b" "
        with self.assertRaises(FirmwareSignatureError):
            self.client.sync(self.remote)
        self.remote.files[MANIFEST] = raw
        with patch.object(catalog.shutil, "disk_usage", return_value=type("Disk", (), {"free": 0})()):
            with self.assertRaisesRegex(OSError, "space"):
                self.client.sync(self.remote)
        self.assertEqual(self.client.state(), initial)

    def test_video_rejected_by_schema_and_unknown_media_never_published(self):
        manifest, objects = self.artifacts[1]
        package = manifest["systems"]["nes"]["package"]
        from io import BytesIO
        with zipfile.ZipFile(BytesIO(objects[package["path"]])) as archive:
            value = catalog.decode(archive.read("catalog.json"))
        value["games"]["a"]["media"]["video"] = deepcopy(value["games"]["a"]["media"]["cover"])
        from jsonschema import ValidationError
        with self.assertRaises(ValidationError):
            self.contract.catalog(catalog.encode(value), "nes", 1)
        media = value["games"]["a"]["media"]["cover"]
        raw = catalog.encode(manifest)
        with self.assertRaises(ValueError):
            catalog.publish(self.contract, self.remote, raw, self.sign(raw),
                            {**objects, catalog.media_path(media): b"unexpected payload"})
        self.assertEqual(self.remote.puts, [])
        self.assertNotIn(MANIFEST, self.remote.files)

    def test_scheduler_records_offline_as_pending_and_resumes(self):
        clock = [100]
        scheduler = persistent_scheduler.Schedule(self.home / "state", "boot", "owner", "1",
                                                  clock=lambda: clock[0])
        self.remote.fail_path = MANIFEST
        self.assertEqual(catalog.scheduled_catalog(
            scheduler, "sync", 300, "library", lambda: self.client.sync(self.remote)), "PENDING")
        expected = scheduler.read()["tasks"]["gaming_catalog_sync"]
        self.assertEqual(expected["reason"], "gaming_transport_unavailable")
        self.remote.fail_path = None
        self.push(1)
        clock[0] += 60
        self.assertEqual(catalog.scheduled_catalog(
            scheduler, "sync", 300, "library", lambda: self.client.sync(self.remote)), "SUCCESS")

    def test_concurrent_commit_does_not_overwrite_selected_manifest(self):
        self.push(1)
        previous = self.remote.files[MANIFEST]
        with patch.object(self.remote, "compare_and_swap", return_value=False):
            with self.assertRaisesRegex(ValueError, "Concurrent"):
                self.push(2)
        self.assertEqual(self.remote.files[MANIFEST], previous)
