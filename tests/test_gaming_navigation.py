from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import subprocess
from unittest.mock import patch

from lib import gaming_catalog as c, gaming_navigation as nav
from test_gaming_catalog_v2 import GitHubSimulation


class NavigationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        master = home / "master"
        master.mkdir(mode=0o700)
        self.master = nav.Store(master)
        client = home / "client"
        client.mkdir(mode=0o700)
        self.client = nav.Store(client)
        self.remote = GitHubSimulation()
        key = self.master.directory / "navigation-signing.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "ED25519", "-out", str(key)], check=True)
        key.chmod(0o600)
        public = subprocess.check_output(["openssl", "pkey", "-in", str(key), "-pubout"])
        authority = patch.object(nav, "navigation_key", return_value=public)
        authority.start()
        self.addCleanup(authority.stop)
        images = patch.object(nav.Store, "image_root", lambda store: self.local_images(store))
        images.start()
        self.addCleanup(images.stop)

    @staticmethod
    def local_images(store):
        path = store.directory / "images"
        path.mkdir(mode=0o700, exist_ok=True)
        return path

    @staticmethod
    def inventory(paths, annotations=None):
        return nav.index(paths, annotations, versions={p: c.digest(p.encode()) for p in paths},
                         resolver=True)

    def test_inventory_contains_all_platforms_without_payloads_or_personal_data(self):
        slot = self.master.root / "slot"
        for root in nav.ROOTS:
            (slot / root).mkdir(parents=True)
        for word in ("roms/nes/Cart.nes", "roms/psx/Disc.cue", "roms/psx/Disc.bin", "roms/gba/Save.srm",
                     "roms/custom/Weird.rom", "ports_scripts/Example.sh", "bios/private.bin"):
            path = slot / word
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"metadata only")
            path.chmod(0)
        (slot / "roms/nes/Junction").symlink_to(slot / "bios", target_is_directory=True)
        result = nav.index(nav.walk_slot(slot))["games"]
        self.assertEqual(len(result), 4)
        self.assertEqual({row["platform"] for row in result.values()}, {"nes", "psx", "custom", "ports"})
        self.assertEqual(result[nav.game_id("roms/psx/Disc.cue")]["format"], "cue")
        self.assertNotIn("Disc.bin", str(result))
        self.assertNotIn("private.bin", str(result))
        self.assertEqual(result[nav.game_id("roms/nes/Cart.nes")]["availability"], "UNVERIFIED")
        (slot / "bios" / "private.bin").unlink()
        (slot / "bios").rmdir()
        with self.assertRaises(FileNotFoundError):
            nav.index(nav.walk_slot(slot))

    def test_atomic_visibility_and_offline_last_generation(self):
        first = self.inventory(["roms/gba/A.gba"])
        self.assertEqual(self.master.publish(self.remote, first), "PUBLISHED")
        self.assertEqual(self.client.sync(self.remote), "ACTIVATED")
        previous = self.client.read()
        second = self.inventory(["roms/gba/A.gba", "roms/nes/B.nes"])
        self.remote.fail_commit = True
        with self.assertRaises(OSError):
            self.master.publish(self.remote, second)
        self.assertEqual(self.client.sync(self.remote), "UNCHANGED")
        self.assertEqual(self.client.read(), previous)
        self.remote.fail_commit = False
        self.master.publish(self.remote, second)
        active = nav.manifest(self.remote.files[nav.MANIFEST])
        saved = self.remote.files.pop(nav.object_path(active))
        with self.assertRaisesRegex(ValueError, "Gaming object unavailable"):
            self.client.sync(self.remote)
        self.assertEqual(self.client.read(), previous)
        self.remote.files[nav.object_path(active)] = saved
        self.assertEqual(self.client.sync(self.remote), "ACTIVATED")
        self.assertEqual(self.client.read()["manifest"]["revision"], 2)

    def test_deletion_waits_for_a_second_complete_cut(self):
        both = self.inventory(["roms/gba/A.gba", "roms/nes/B.nes"])
        partial = self.inventory(["roms/gba/A.gba"])
        self.master.publish(self.remote, both)
        with self.assertRaisesRegex(nav.Deferred, "removal_pending"):
            self.master.publish(self.remote, partial, now=lambda: 10)
        with self.assertRaisesRegex(nav.Deferred, "removal_pending"):
            self.master.publish(self.remote, partial, now=lambda: 309)
        self.assertEqual(self.master.publish(self.remote, partial, now=lambda: 310), "PUBLISHED")
        with self.assertRaisesRegex(ValueError, "Empty"):
            self.master.publish(self.remote, nav.index([]))

    def test_editorial_cannot_grant_execution_or_publish_path(self):
        path = "roms/gba/A.gba"
        doc = self.inventory([path], {path: {"title": "Known title", "description": "Notes", "launch": "unsafe"}})
        self.master.publish(self.remote, doc)
        retained = self.inventory([path, "roms/nes/B.nes"])
        self.master.publish(self.remote, retained, preserve_metadata=True)
        self.client.sync(self.remote)
        row = self.client.read()["index"]["games"][nav.game_id(path)]
        self.assertEqual((row["title"], row["description"]), ("Known title", "Notes"))
        self.assertEqual(set(row), {"platform", "title", "format", "description", "images", "availability", "resource_revision"})
        row["path"] = path
        bad = {"schema": nav.VERSION, "library": nav.LIBRARY, "games": {nav.game_id(path): row}}
        with self.assertRaises(ValueError):
            nav.validate_index(c.encode(bad))

    def test_static_image_validated_before_local_activation(self):
        path = "roms/gba/A.gba"
        raw = b"\x89PNG\r\n\x1a\n" + b"Fixture"
        asset = {"type": "image/png", "bytes": len(raw), "sha256": c.digest(raw)}
        doc = self.inventory([path], {path: {"media": {"cover": asset}}})
        self.remote.files[c.media_path(asset)] = raw
        self.master.publish(self.remote, doc)
        self.remote.files[c.media_path(asset)] = b"tampered"
        with self.assertRaises(ValueError):
            self.client.sync(self.remote)
        self.assertIsNone(self.client.read())
        self.remote.files[c.media_path(asset)] = raw
        self.assertEqual(self.client.sync(self.remote), "ACTIVATED")
        self.assertEqual((self.client.image_root() / ("image-" + asset["sha256"])).read_bytes(), raw)

    def test_corrupt_local_view_does_not_allow_rollback(self):
        self.master.publish(self.remote, self.inventory(["roms/gba/A.gba"]))
        first = self.remote.files[nav.MANIFEST]
        self.client.sync(self.remote)
        self.master.publish(self.remote, self.inventory(["roms/gba/A.gba", "roms/nes/B.nes"]))
        self.client.sync(self.remote)
        latest = self.remote.files[nav.MANIFEST]
        self.client.path.write_bytes(b"corrupt")
        self.remote.files[nav.MANIFEST] = first
        with self.assertRaisesRegex(ValueError, "rollback"):
            self.client.sync(self.remote)
        self.remote.files[nav.MANIFEST] = latest
        self.assertEqual(self.client.sync(self.remote), "ACTIVATED")
        self.assertEqual(self.client.read()["manifest"]["revision"], 2)
