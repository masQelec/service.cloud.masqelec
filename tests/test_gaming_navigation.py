from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import subprocess
from unittest.mock import patch

from lib import gaming_catalog as c, gaming_navigation as nav, gaming_editorial as editorial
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

    def editorial_batch(self, generation, rows, assets=()):
        base = self.master.root / "gaming-runtime-v1"
        base.mkdir(mode=0o700, exist_ok=True)
        inbox = base / "inbox"
        inbox.mkdir(mode=0o700, exist_ok=True)
        raw = c.encode({"schema": 2, "library": nav.LIBRARY,
                        "inventory_generation": generation, "games": rows})
        digest = c.digest(raw)
        folder = inbox / "generations" / digest
        folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        (folder / "editorial.json").write_bytes(raw)
        for image, body in assets:
            target = folder / c.media_path(image)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(body)
        (inbox / editorial.READY).write_bytes(c.encode({"schema": 2, "sha256": digest}))
        return inbox, editorial.Batch.load(inbox)

    def test_c13_partial_merge_stale_and_invalid_rows(self):
        a, b, d = "roms/gba/A.gba", "roms/gba/B.gba", "roms/nes/D.nes"
        first = self.inventory([a, b, d], {a: {"title": "Original", "description": "Keep", "genre": "Strategy"},
                                           d: {"title": "Retain"}})
        self.master.publish(self.remote, first)
        before = self.master.read()
        ga, gb, gd = (nav.game_id(p) for p in (a, b, d))
        current = self.inventory([a, b, d, "roms/nes/New.nes"])
        current["games"][gb]["resource_revision"] = "f"*64
        rows = {ga: {"resource_revision": first["games"][ga]["resource_revision"],
                     "metadata": {"title": "Updated", "players": 2}, "images": {}},
                gb: {"resource_revision": first["games"][gb]["resource_revision"],
                     "metadata": {"title": "Stale"}, "images": {}},
                gd: {"resource_revision": first["games"][gd]["resource_revision"],
                     "metadata": {"relative_path": "private", "title": "Invalid"}, "images": {}}}
        inbox, batch = self.editorial_batch(before["manifest"]["generation"], rows)
        self.assertEqual(self.master.publish(self.remote, current, editorial_mode=True, batch=batch), "PUBLISHED")
        view = self.master.read()
        self.assertEqual(view["index"]["games"][ga]["title"], "Updated")
        self.assertEqual(view["index"]["games"][ga]["description"], "Keep")
        self.assertEqual(view["index"]["games"][ga]["genre"], "Strategy")
        self.assertEqual(view["index"]["games"][ga]["players"], 2)
        self.assertEqual(view["index"]["games"][gb]["title"], "B")
        self.assertEqual(view["index"]["games"][gd]["title"], "Retain")
        self.assertEqual(editorial.read_ack(inbox)["games"], {ga: "APPLIED", gb: "STALE", gd: "INVALID"})
        self.assertEqual(editorial.read_ack(inbox)["generation"], view["manifest"]["generation"])
        self.assertIsNone(editorial.Batch.load(inbox))
        self.client.sync(self.remote)
        self.assertEqual(self.client.read()["index"], view["index"])
        self.assertEqual(view["index"]["games"][ga]["availability"], "UNVERIFIED")
        self.assertNotIn("relative_path", view["index"]["games"][ga])
        self.assertIn(nav.game_id("roms/nes/New.nes"), view["index"]["games"])
        repeated = self.inventory([a, b, d, "roms/nes/New.nes"])
        repeated["games"][gb]["resource_revision"] = "f"*64
        self.assertEqual(self.master.publish(self.remote, repeated, editorial_mode=True), "UNCHANGED")
        self.assertEqual(self.master.read()["index"], view["index"])

    def test_c13_verified_images_deduplicated_and_bad_row_atomic(self):
        a, b, d = "roms/gba/A.gba", "roms/gba/B.gba", "roms/gba/D.gba"
        first = self.inventory([a, b, d])
        self.master.publish(self.remote, first)
        good = b"\x89PNG\r\n\x1a\nArtwork"
        image = {"sha256": c.digest(good), "type": "image/png", "bytes": len(good)}
        bad = {"sha256": "f"*64, "type": "image/png", "bytes": len(good)}
        rows = {}
        for path, desc in ((a, image), (b, image), (d, bad)):
            identity = nav.game_id(path)
            rows[identity] = {"resource_revision": first["games"][identity]["resource_revision"],
                              "metadata": {"title": "Edited"}, "images": {"cover": desc}}
        inbox, batch = self.editorial_batch(self.master.read()["manifest"]["generation"], rows,
                                              ((image, good), (bad, good)))
        self.master.publish(self.remote, self.inventory([a, b, d]), editorial_mode=True, batch=batch)
        self.assertEqual(self.remote.puts.count(c.media_path(image)), 1)
        self.assertEqual(self.remote.grouped_calls, 1)
        self.assertEqual(
            self.remote.grouped_commits,
            [(c.media_path(image),)],
        )
        self.assertNotIn(c.media_path(bad), self.remote.files)
        self.assertEqual(editorial.read_ack(inbox)["games"][nav.game_id(d)], "INVALID")
        self.assertEqual(self.master.read()["index"]["games"][nav.game_id(d)]["title"], "D")
        self.assertEqual(self.client.sync(self.remote), "ACTIVATED")
        self.assertEqual((self.client.image_root() / ("image-" + image["sha256"])).read_bytes(), good)

    def test_c13_retry_after_publication_before_ack_is_idempotent(self):
        path = "roms/gba/A.gba"
        initial = self.inventory([path])
        self.master.publish(self.remote, initial)
        identity = nav.game_id(path)
        row = {"resource_revision": initial["games"][identity]["resource_revision"],
               "metadata": {"title": "Changed"}, "images": {}}
        inbox, batch = self.editorial_batch(self.master.read()["manifest"]["generation"], {identity: row})
        with patch.object(editorial.Batch, "acknowledge", side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):
                self.master.publish(self.remote, self.inventory([path]), editorial_mode=True, batch=batch)
        self.assertIsNone(editorial.read_ack(inbox))
        revision = self.master.read()["manifest"]["revision"]
        batch = editorial.Batch.load(inbox)
        self.assertEqual(self.master.publish(self.remote, self.inventory([path]), editorial_mode=True, batch=batch),
                         "UNCHANGED")
        self.assertEqual(self.master.read()["manifest"]["revision"], revision)
        self.assertEqual(editorial.read_ack(inbox)["games"], {identity: "UNCHANGED"})
        before = (inbox / editorial.ACK).read_bytes()
        with self.assertRaisesRegex(nav.Deferred, "ack_occupied"):
            self.editorial_batch(self.master.read()["manifest"]["generation"],
                                 {identity: {**row, "metadata": {"title": "Another"}}})
        self.assertEqual((inbox / editorial.ACK).read_bytes(), before)

    def test_c13_unknown_generation_does_not_block_inventory(self):
        path = "roms/gba/A.gba"
        initial = self.inventory([path])
        self.master.publish(self.remote, initial)
        identity = nav.game_id(path)
        inbox, batch = self.editorial_batch("c"*64, {identity: {
            "resource_revision": initial["games"][identity]["resource_revision"],
            "metadata": {"title": "Rejected"}, "images": {}}})
        self.assertEqual(self.master.publish(self.remote, self.inventory([path, "roms/nes/N.nes"]),
                                            editorial_mode=True, batch=batch), "EDITORIAL_BATCH_PENDING")
        self.assertEqual(len(self.master.read()["index"]["games"]), 2)
        self.assertEqual(self.master.read()["index"]["games"][identity]["title"], "A")
        self.assertIsNone(editorial.read_ack(inbox))

    def test_c13_role_and_redistribution_gate(self):
        with patch.object(editorial, "role", return_value="MASTER"):
            self.assertFalse(editorial.authorized(self.master.directory))
            config = self.master.directory / "editorial-v2.json"
            config.write_bytes(c.encode({"schema": 2, "redistribution_authorized": True}))
            config.chmod(0o600)
            self.assertTrue(editorial.authorized(self.master.directory))
            self.assertEqual(editorial.capabilities()["editorial_protocols"], [editorial.PROTOCOL])
        with patch.object(editorial, "role", return_value="CLIENT"):
            self.assertFalse(editorial.authorized(self.master.directory))
            self.assertEqual(editorial.capabilities()["role"], "CLIENT")
        with patch.object(editorial, "role", return_value="UNKNOWN"):
            self.assertFalse(editorial.authorized(self.master.directory))
            self.assertEqual(editorial.capabilities()["result"], "BLOCKED")

    def test_c13_commit_failure_and_legacy_marker_preserved(self):
        path = "roms/gba/A.gba"
        initial = self.inventory([path])
        self.master.publish(self.remote, initial)
        identity = nav.game_id(path)
        before = self.master.read()
        inbox, batch = self.editorial_batch(before["manifest"]["generation"], {identity: {
            "resource_revision": initial["games"][identity]["resource_revision"],
            "metadata": {"title": "Changed"}, "images": {}}})
        legacy = inbox / "ready.json"
        legacy.write_bytes(b"untouched")
        self.remote.fail_commit = True
        with self.assertRaises(OSError):
            self.master.publish(self.remote, self.inventory([path]), editorial_mode=True, batch=batch)
        self.assertIsNone(editorial.read_ack(inbox))
        self.assertEqual(self.master.read(), before)
        self.assertEqual(legacy.read_bytes(), b"untouched")
        self.remote.fail_commit = False
        self.master.publish(self.remote, self.inventory([path]), editorial_mode=True, batch=batch)
        self.assertEqual(legacy.read_bytes(), b"untouched")
        self.assertEqual(editorial.read_ack(inbox)["games"][identity], "APPLIED")
