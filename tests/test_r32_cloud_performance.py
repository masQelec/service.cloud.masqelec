"""Authenticated warm-path, persistent delta and failure regression."""
import os
import unittest
from unittest.mock import patch

from lib import gaming_catalog as c, gaming_navigation as nav, gaming_media_pins as pins
from lib import gaming_media_store as media, gaming_ipc as ipc
from lib import gaming_snapshot_cache as cache
import test_gaming_navigation as fixture


class R32Performance(unittest.TestCase):
    setUp = fixture.NavigationTests.setUp
    inventory = staticmethod(fixture.NavigationTests.inventory)
    local_images = staticmethod(fixture.NavigationTests.local_images)

    def test_warm_status_view_pin_and_tamper(self):
        path = "roms/gba/A.gba"
        raw = b"\x89PNG\r\n\x1a\nfixture"
        image = {"sha256": c.digest(raw), "type": "image/png", "bytes": len(raw)}
        self.remote.files[c.media_path(image)] = raw
        self.master.publish(self.remote, self.inventory([path], {path: {"media": {"cover": image}}}))
        view = self.master.read()
        generation = view["manifest"]["generation"]
        key = self.master.directory / "navigation-public.pem"
        key.write_bytes(nav.navigation_key())
        key.chmod(0o600)
        dispatcher = ipc.native_dispatcher("2.3.43")
        owner = {"version": pins.VERSION, "session": "r32-test",
                 "boot_id": pins.BOOT.read_text().strip(), "pid": os.getpid(),
                 "starttime": pins.process_start(os.getpid()),
                 "operation": "pin", "generation": generation}
        with patch.object(nav, "PROFILE", self.master.root):
            self.assertEqual(dispatcher.dispatch(nav.VERSION, {"operation": "status"})["result"], "OK")
            with patch.object(nav.Store, "_read_uncached", side_effect=AssertionError("warm reauthentication")):
                self.assertEqual(dispatcher.dispatch(nav.VERSION, {"operation": "view", "generation": generation})["result"], "UNCHANGED")
                self.assertEqual(dispatcher.dispatch(pins.VERSION, owner, peer=(os.getpid(), 0, 0))["result"], "OK")
                with patch.object(media, "read_private_document", wraps=media.read_private_document) as reads:
                    self.assertEqual(dispatcher.dispatch(pins.VERSION, dict(owner, session="second"), peer=(os.getpid(), 0, 0))["result"], "OK")
                    self.assertFalse(any("media-receipt" in str(call.args[0]) for call in reads.call_args_list))
                media.object_path(self.master.image_root(), image["sha256"]).write_bytes(raw[:-1] + b"X")
                self.assertEqual(dispatcher.dispatch(pins.VERSION, dict(owner, session="third"), peer=(os.getpid(), 0, 0))["result"], "NOT_READY")
            self.assertGreater(dispatcher.cache.snapshot()["hits"], 2)

    def test_delta_persisted_and_reconstructs_exact_generation(self):
        a, b = "roms/gba/A.gba", "roms/gba/B.gba"
        self.master.publish(self.remote, self.inventory([a]))
        before = self.master.read()
        self.master.publish(self.remote, self.inventory([a, b]))
        after = self.master.read()
        restarted = nav.Store(self.master.root)
        generation = before["manifest"]["generation"]
        changes = restarted.changes(generation)
        self.assertEqual(changes["result"], "OK")
        self.assertEqual(len(changes["upsert"]), 1)
        self.assertEqual(changes["removed"], [])
        reconstructed = dict(before["index"], games=dict(before["index"]["games"]))
        for gid in changes["removed"]:
            reconstructed["games"].pop(gid)
        reconstructed["games"].update(changes["upsert"])
        self.assertEqual(reconstructed, after["index"])
        self.assertEqual(c.digest(c.encode(reconstructed)), after["manifest"]["generation"])
        self.assertEqual(restarted.changes(after["manifest"]["generation"])["result"], "UNCHANGED")
        self.assertEqual(restarted.changes("f" * 64)["result"], "SNAPSHOT_REQUIRED")
        (restarted.directory / "changes-v1.json").write_text("{}")
        self.assertEqual(restarted.changes(generation)["result"], "SNAPSHOT_REQUIRED")
        self.assertEqual(restarted.read(), after)

    def test_delta_rejects_uncommitted_transition(self):
        a, b = "roms/gba/A.gba", "roms/gba/B.gba"
        self.master.publish(self.remote, self.inventory([a]))
        before = self.master.read()
        from lib.rclone_two_mount_journal import _replace_private
        _replace_private(self.master.directory / "changes-v1.json", c.encode({
            "from": "f" * 64, "to": "e" * 64,
            "upsert": [], "removed": []}))
        self.assertEqual(self.master.changes("f" * 64)["result"], "SNAPSHOT_REQUIRED")
        self.assertEqual(self.master.read(), before)

    def test_delta_modified_and_removed_only(self):
        a,b,d = ("roms/gba/A.gba","roms/gba/B.gba","roms/gba/D.gba")
        self.master.publish(self.remote, self.inventory([a,b,d]))
        previous = self.master.read()
        changed = self.inventory([a,d], {a: {"title": "Changed"}})
        with self.assertRaises(nav.Deferred):
            self.master.publish(self.remote, changed, now=lambda: 10)
        self.master.publish(self.remote, changed, now=lambda: 310)
        delta = self.master.changes(previous["manifest"]["generation"])
        self.assertEqual(list(delta["upsert"]), [nav.game_id(a)])
        self.assertEqual(delta["removed"], [nav.game_id(b)])
        self.assertEqual(delta["upsert"][nav.game_id(a)]["title"], "Changed")
