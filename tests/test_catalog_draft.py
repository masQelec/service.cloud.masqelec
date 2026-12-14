"""Contract examples and negative checks. No transport or consumer is implemented here."""
import base64
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess
import tempfile
import unittest
import zipfile

from jsonschema import Draft202012Validator, FormatChecker, ValidationError

ROOT = Path(__file__).resolve().parents[1] / "service.cloud.masqelec/docs/catalog-v1-draft"
FIXTURES = ROOT / "fixtures"
DOMAIN = b"masqelec-cloud-catalog-draft1\n"


def strict_json(data):
    def pairs(items):
        result = dict(items)
        if len(result) != len(items):
            raise ValueError("duplicate key")
        return result

    def reject_constant(_):
        raise ValueError("nonfinite JSON value")

    return json.loads(data.decode("utf-8"), object_pairs_hook=pairs, parse_constant=reject_constant)


def schema(name):
    model = json.loads((ROOT / (name + ".schema.json")).read_text())
    Draft202012Validator.check_schema(model)
    return Draft202012Validator(model, format_checker=FormatChecker())


def validate_package(content, descriptor):
    if len(content) != descriptor["bytes"] or hashlib.sha256(content).hexdigest() != descriptor["sha256"]:
        raise ValueError("package integrity")
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        members = archive.infolist()
        if (len(members) != 1 or members[0].filename != "catalog.json"
                or not stat.S_ISREG(members[0].external_attr >> 16)
                or members[0].file_size > 16 * 1024 * 1024
                or members[0].compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                or members[0].flag_bits & 1):
            raise ValueError("unsafe ZIP")
        return strict_json(archive.read(members[0]))


def verify_references(catalog):
    if set(catalog["retired_games"]) & catalog["games"].keys():
        raise ValueError("retired game still active")
    for item in catalog["resources"].values():
        parts = item["path"].split("/")
        prefix = {"bios": "bios", "port_data": "ports"}.get(item["kind"], "roms")
        if (parts[0] != prefix or len(parts) < 2 or any(p in ("", ".", "..") for p in parts)
                or item["path"] != PurePosixPath(item["path"]).as_posix()
                or (prefix == "roms" and (len(parts) < 3 or parts[1] != catalog["system"]))):
            raise ValueError("unsafe resource path")
    resources = catalog["resources"]
    for game in catalog["games"].values():
        launch = game["launch"]
        for identifier in launch["bios"]:
            if resources[identifier]["kind"] != "bios":
                raise ValueError("BIOS reference")
        if "discs" in launch:
            if any(resources[identifier]["kind"] != "disc" for identifier in launch["discs"]):
                raise ValueError("disc reference")
        elif resources[launch["primary"]]["kind"] not in ("rom", "disc", "port_data"):
            raise ValueError("launch reference")


@unittest.skipUnless(shutil.which("openssl"), "Ed25519 OpenSSL fixture verification")
class CatalogSignatureTests(unittest.TestCase):
    def signed(self, revision, byte_suffix=b""):
        manifest = (FIXTURES / f"generations/r{revision:03d}/manifest.json").read_bytes()
        parsed = strict_json(manifest)
        schema("manifest").validate(parsed)
        self.assertEqual(parsed["revision"], revision)
        signature = strict_json((FIXTURES / f"catalogs/signatures/r{revision}.json").read_bytes())
        schema("signature").validate(signature)
        self.assertEqual(parsed["key_id"], signature["key_id"])
        with tempfile.TemporaryDirectory() as directory:
            signed = Path(directory) / "manifest"
            sig = Path(directory) / "signature"
            signed.write_bytes(DOMAIN + manifest + byte_suffix)
            sig.write_bytes(base64.b64decode(signature["signature"], validate=True))
            result = subprocess.run(
                ["openssl", "pkeyutl", "-verify", "-rawin", "-pubin", "-inkey",
                 str(FIXTURES / "synthetic-publisher.pub.pem"),
                 "-in", str(signed), "-sigfile", str(sig)],
                capture_output=True, timeout=5,
            )
        return result.returncode, parsed

    def test_pinned_public_key_accepts_both_exact_generations(self):
        for revision in (1, 2):
            self.assertEqual(self.signed(revision)[0], 0)

    def test_byte_change_rejects_even_when_json_would_parse(self):
        self.assertNotEqual(self.signed(2, b" ")[0], 0)


class CatalogExamplesTests(unittest.TestCase):
    @staticmethod
    def manifest(revision):
        return strict_json((FIXTURES / f"generations/r{revision:03d}/manifest.json").read_bytes())

    def catalog(self, manifest, system):
        entry = manifest["systems"][system]
        package = entry["package"]
        result = validate_package((FIXTURES / package["path"]).read_bytes(), package)
        schema("catalog").validate(result)
        self.assertEqual(result["system"], system)
        self.assertEqual(result["revision"], entry["revision"])
        self.assertEqual(result["library_id"], manifest["library_id"])
        verify_references(result)
        for game in result["games"].values():
            for asset in game["media"].values():
                digest = asset["sha256"]
                payload = (FIXTURES / "media/sha256" / digest[:2] / digest).read_bytes()
                self.assertEqual(len(payload), asset["bytes"])
                self.assertEqual(hashlib.sha256(payload).hexdigest(), digest)
        return result

    def test_valid_platform_zips_and_multidisc_bios(self):
        for revision in (1, 2):
            manifest = self.manifest(revision)
            schema("manifest").validate(manifest)
            self.catalog(manifest, "nes")
            psx = self.catalog(manifest, "psx")
            self.assertEqual(psx["games"]["two-disc"]["launch"], {
                "discs": ["disc-a", "disc-b"], "bios": ["bios-test"]})

    def test_only_changed_platform_and_explicit_editorial_changes(self):
        before, after = self.manifest(1), self.manifest(2)
        changed = [key for key, entry in after["systems"].items() if entry != before["systems"][key]]
        self.assertEqual(changed, ["nes"])
        old, new = self.catalog(before, "nes"), self.catalog(after, "nes")
        self.assertEqual(set(new["games"]) - set(old["games"]), {"c"})
        self.assertEqual(set(old["games"]) - set(new["games"]), set(new["retired_games"]))
        self.assertNotEqual(old["games"]["a"]["title"], new["games"]["a"]["title"])
        self.assertEqual(old["games"]["a"]["media"], new["games"]["a"]["media"])

    def test_rejects_unknown_schema_and_duplicate_json_keys(self):
        manifest = self.manifest(1)
        manifest["schema"] = "masqelec-catalog/2"
        with self.assertRaises(ValidationError):
            schema("manifest").validate(manifest)
        with self.assertRaises(ValueError):
            strict_json(b'{"revision":1,"revision":2}')

    def test_rejects_bad_hash_zip_traversal_and_symlink(self):
        package = self.manifest(1)["systems"]["nes"]["package"]
        with self.assertRaisesRegex(ValueError, "integrity"):
            validate_package((FIXTURES / package["path"]).read_bytes() + b"x", package)
        for name, mode in (("../catalog.json", stat.S_IFREG), ("catalog.json", stat.S_IFLNK)):
            with self.subTest(member=name, mode=mode):
                memory = io.BytesIO()
                entry = zipfile.ZipInfo(name)
                entry.create_system = 3
                entry.external_attr = (mode | 0o644) << 16
                with zipfile.ZipFile(memory, "w") as archive:
                    archive.writestr(entry, "{}")
                raw = memory.getvalue()
                with self.assertRaisesRegex(ValueError, "unsafe"):
                    validate_package(raw, {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()})

    def test_rejects_bad_resource_path_and_wrong_bios_kind(self):
        catalog = self.catalog(self.manifest(1), "psx")
        catalog["resources"]["bios-test"]["kind"] = "disc"
        catalog["resources"]["bios-test"]["path"] = "roms/psx/impostor.chd"
        with self.assertRaisesRegex(ValueError, "BIOS"):
            verify_references(catalog)
        catalog["resources"]["bios-test"]["path"] = "roms/psx/../../outside"
        with self.assertRaisesRegex(ValueError, "unsafe"):
            verify_references(catalog)

    def test_explicit_retirement_can_be_authenticated_in_next_schema(self):
        manifest = self.manifest(2)
        manifest["systems"]["psx"] = {"state": "retired", "revision": 2}
        schema("manifest").validate(manifest)
        manifest["systems"]["psx"]["package"] = self.manifest(1)["systems"]["psx"]["package"]
        with self.assertRaises(ValidationError):
            schema("manifest").validate(manifest)
