from base64 import b64decode
from copy import deepcopy
from threading import Event, Thread
from urllib.parse import urlsplit
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

import test_gaming_catalog_v2 as fixtures
from lib import gaming, gaming_catalog as catalog, gaming_mixed as mixed, persistent_scheduler, quiesce


class MixedTests(TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.CatalogV2Tests.setUpClass()
        cls.addClassCleanup(fixtures.CatalogV2Tests.doClassCleanups)

    def setUp(self):
        self.fixture = fixtures.CatalogV2Tests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root = self.fixture.home / "run"
        self.bootfile = self.fixture.home / "boot"
        self.boot, self.session, self.rid = (str(uuid4()) for _ in range(3))
        self.bootfile.write_text(self.boot)
        self.now = 10
        self.online = True
        self.unit = ("EXITED", "")
        self.restored = None
        self.mount = self.fixture.home / "slot"
        self.origin = self.mount / "roms/nes/test.nes"
        self.origin.parent.mkdir(parents=True)
        self.rom = b"synthetic R24 material"
        self.origin.write_bytes(self.rom)
        self.cover = b"\x89PNG\r\n\x1a\nSynthetic cover"
        self.image = {"bytes": len(self.cover), "sha256": catalog.digest(self.cover), "type": "image/png"}
        self.resource = {"kind": "rom", "path": "roms/nes/test.nes", "bytes": len(self.rom),
                         "sha256": catalog.digest(self.rom), "strategy": "LOCAL_PREPARATION"}
        self.catalog = self.fixture.client
        self.remote = self.fixture.remote
        self.publication = {"games": {"stable": {"title": "Original",
                                                  "launch": {"primary": "rom", "bios": []},
                                                  "media": {"cover": self.image}}},
                            "resources": {"rom": self.resource}, "retired_games": []}
        self.generation = self.publish(1, self.publication)
        self.service = mixed.Mixed(
            self.root, self.fixture.home, self.boot, self.catalog,
            personal=self.fixture.home / "personal", mount=self.mount, receipts=lambda: ("mount",),
            probe=lambda: self.unit, recovery=lambda: self.restored,
            online=lambda _: {"route": "AVAILABLE" if self.online else "UNAVAILABLE"},
            clock=lambda: self.now)
        self.activate()

    def publish(self, revision, platform):
        previous, current = catalog.read_publication(self.fixture.contract, self.remote)
        raw, objects = catalog.prepare_publication(
            self.fixture.contract, {"nes": platform}, revision=revision,
            updated_at=f"2026-12-{revision:02d}T12:00:00Z", key_id="synthetic-publisher",
            previous_manifest=previous, previous_catalogs=current)
        objects[catalog.media_path(self.image)] = self.cover
        raw = catalog.encode(raw)
        catalog.publish(self.fixture.contract, self.remote, raw, self.fixture.sign(raw), objects)
        self.catalog.sync(self.remote)
        return catalog.digest(raw)

    def v1(self, op, **fields):
        return gaming.command({"version": 1, "operation": op, "boot_id": self.boot,
                               "session_id": self.session, **fields},
                              self.root, self.bootfile, lambda: self.now,
                              lambda: self.restored, lambda: "old-kodi")

    def activate(self):
        with quiesce.service(self.root):
            self.assertEqual(self.v1("prepare_gaming", source="USB", resources=[])["result"], "READY")
            self.assertEqual(self.v1("confirm_gaming")["result"], "CONFIRMED")

    def call(self, operation, **fields):
        req = {"version": mixed.VERSION, "operation": operation, "boot": self.boot,
               "session": self.session, **fields}
        return mixed.command(req, self.service)

    def prepare(self):
        return self.call("prepare", reservation=self.rid, generation=self.generation,
                         library=self.fixture.contract.library_id, system="nes", game="stable")

    def finish(self):
        self.restored = "new-kodi"
        with patch.object(mixed, "game_unit", return_value=self.unit):
            return self.v1("release")

    def test_pins_signed_view_and_serves_images_offline(self):
        self.online = False
        reads = len(self.remote.reads)
        view = self.call("open")
        self.assertEqual(view["storage"], "OFFLINE")
        image = self.call("image", system="nes", game="stable", sha256=self.image["sha256"])
        self.assertEqual(b64decode(image["data"]), self.cover)
        self.assertEqual(len(self.remote.reads), reads)
        edited = deepcopy(self.publication)
        edited["games"]["stable"]["title"] = "New"
        second = self.publish(2, edited)
        self.assertNotEqual(second, self.generation)
        self.assertEqual(self.call("view")["digest"], view["digest"])
        self.assertEqual(self.call("view")["platforms"]["nes"]["stable"]["metadata"]["title"], "Original")
        with self.assertRaisesRegex(mixed.Denied, "OFFLINE"):
            self.prepare()
        self.assertEqual(self.call("status", reservation=self.rid)["result"], "CANCELLED")
        self.assertEqual(self.finish()["mode"], "NORMAL")
        self.session = str(uuid4())
        self.activate()
        self.assertEqual(self.call("open")["generation"], second)

    def test_two_games_in_one_interface_and_release_proof(self):
        self.call("open")
        for _ in range(2):
            self.rid = str(uuid4())
            self.assertEqual(self.prepare()["result"], "PREPARED")
            bind = self.call("handoff", reservation=self.rid)
            self.assertEqual(bind["sha256"], self.resource["sha256"])
            self.assertEqual(self.call("status", reservation=self.rid)["result"], "OFFERED")
            with self.assertRaisesRegex(mixed.Denied, "GAME_EXIT_UNVERIFIED"):
                self.call("cancel", reservation=self.rid)
            self.assertEqual(self.finish()["reason"], "GAME_RESERVATION_ACTIVE")
            self.restored = None
            self.unit = ("RUNNING", uuid4().hex)
            self.assertEqual(self.call("attach", reservation=self.rid)["result"], "RUNNING")
            with self.assertRaisesRegex(mixed.Denied, "GAME_EXIT_UNVERIFIED"):
                self.call("release", reservation=self.rid)
            self.unit = ("EXITED", self.unit[1])
            self.assertEqual(self.call("release", reservation=self.rid)["result"], "RELEASED")
            self.assertEqual(self.call("release", reservation=self.rid)["result"], "RELEASED")
            self.assertEqual(quiesce.read_state(self.root, gaming.SESSION)["mode"], "GAMING")
            self.online = False
        self.assertEqual(self.finish()["result"], "RELEASED")

    def test_expired_preparation_and_forged_or_retired_selection(self):
        self.call("open")
        self.assertEqual(self.prepare()["result"], "PREPARED")
        self.now += mixed.PREPARED_AGE
        self.assertEqual(self.call("status", reservation=self.rid)["result"], "EXPIRED")
        with self.assertRaisesRegex(mixed.Denied, "PREPARATION_EXPIRED"):
            self.call("handoff", reservation=self.rid)
        self.assertEqual(self.call("cancel", reservation=self.rid)["result"], "CANCELLED")
        self.assertEqual(self.call("cancel", reservation=self.rid)["result"], "CANCELLED")
        edited = deepcopy(self.publication)
        edited["games"]["stable"]["launch"] = {"primary": "other", "bios": []}
        edited["resources"]["other"] = {**self.resource, "sha256": "f" * 64}
        self.publish(2, edited)
        self.rid = str(uuid4())
        with self.assertRaisesRegex(mixed.Denied, "CLOUD_RESOURCE_UNVERIFIED"):
            self.prepare()
        self.now += mixed.VIEW_AGE
        with self.assertRaisesRegex(mixed.Denied, "CATALOG_EXPIRED"):
            self.call("view")

    def test_remote_strategy_and_catalog_damage_fail_closed(self):
        self.call("open")
        edited = deepcopy(self.publication)
        edited["resources"]["rom"].update(strategy="REMOTE_READ",
                                          range_integrity={"chunk_bytes": 65536,
                                                           "digests": [self.resource["sha256"]]})
        self.publish(2, edited)
        self.assertEqual(self.finish()["result"], "RELEASED")
        self.restored = None
        self.session = str(uuid4())
        self.activate()
        view = self.call("open")
        self.generation = view["generation"]
        descriptor = view["platforms"]["nes"]["stable"]
        self.assertEqual((descriptor["strategy"], descriptor["availability"]),
                         ("REMOTE_READ", "PROJECTION_UNAVAILABLE"))
        with self.assertRaisesRegex(mixed.Denied, "PROJECTION_UNAVAILABLE"):
            self.prepare()
        self.catalog.path("signature", self.generation).unlink()
        with self.assertRaisesRegex(mixed.Denied, "CATALOG_UNAVAILABLE"):
            self.call("view")
        self.assertEqual(self.finish()["result"], "RELEASED")

    def test_unattached_handoff_requires_final_reconciliation(self):
        self.call("open")
        self.prepare()
        self.call("handoff", reservation=self.rid)
        self.restored = "old-kodi"
        with self.assertRaisesRegex(mixed.Denied, "GAME_EXIT_UNVERIFIED"):
            self.call("reconcile", reservation=self.rid)
        self.restored = "new-kodi"
        self.assertEqual(self.call("reconcile", reservation=self.rid)["result"], "RELEASED")
        self.assertEqual(self.finish()["result"], "RELEASED")

    def projected_rom(self):
        # A signed conventional ROM with range integrity and content-set pin.
        edited = deepcopy(self.publication)
        edited["resources"]["rom"].update(strategy="REMOTE_READ",
            range_integrity={"chunk_bytes": 65536, "digests": [self.resource["sha256"]]})
        self.generation = self.publish(2, edited)
        self.service.can_project = lambda: True
        self.service.projector = Mock()
        self.service.projector.faulted.return_value = False
        self.service.projector.absent.return_value = True
        self.service.projector.path.return_value = self.root / "projection"
        self.service.projector.identity.return_value = "fixture"
        self.call("open", extensions=[mixed.content.CAPABILITY])

    def test_offered_projected_rom_cancel_requires_proved_empty_game_unit(self):
        self.projected_rom()
        self.assertEqual(self.prepare()["result"], "PREPARED")
        self.assertEqual(self.call("handoff", reservation=self.rid)["result"], "OFFERED")
        self.unit = ("RUNNING", uuid4().hex)
        with self.assertRaisesRegex(mixed.Denied, "GAME_EXIT_UNVERIFIED"):
            self.call("cancel", reservation=self.rid)
        self.service.projector.stop.assert_not_called()
        self.unit = ("EXITED", self.unit[1])
        self.assertEqual(self.call("cancel", reservation=self.rid)["result"], "CANCELLED")
        self.assertEqual(self.call("cancel", reservation=self.rid)["result"], "CANCELLED")
        self.service.projector.stop.assert_called_once_with(self.rid)
        self.assertEqual(self.finish()["result"], "RELEASED")

    def test_projected_rom_cancel_retains_fence_on_uncertain_cleanup(self):
        self.projected_rom()
        self.prepare()
        self.call("handoff", reservation=self.rid)
        self.service.projector.absent.return_value = False
        with self.assertRaisesRegex(mixed.Denied, "PROJECTION_IO_FAILED"):
            self.call("cancel", reservation=self.rid)
        self.assertTrue(quiesce.read_state(self.root, mixed.GAME)["cancel_requested"])
        self.assertEqual(self.call("status", reservation=self.rid)["result"], "CANCELLING")
        self.unit = ("RUNNING", uuid4().hex)
        with self.assertRaisesRegex(mixed.Denied, "PROJECTION_IO_FAILED"):
            self.call("attach", reservation=self.rid)

    def test_projected_rom_failure_does_not_prepare_or_offer(self):
        self.projected_rom()
        self.service.projector.faulted.return_value = True
        with self.assertRaisesRegex(mixed.Denied, "PROJECTION_IO_FAILED"):
            self.prepare()
        self.assertIsNone(quiesce.read_state(self.root, mixed.GAME))
        self.assertEqual(self.call("status", reservation=self.rid)["result"], "CANCELLED")
        self.service.projector.stop.assert_called_once_with(self.rid)

    def test_cancel_during_read_keeps_pin_until_preparer_exits(self):
        self.call("open")
        entered, proceed = Event(), Event()
        errors = []

        def delayed_receipt():
            entered.set()
            if not proceed.wait(5):
                raise TimeoutError("test did not release origin probe")
            return ("mount",)

        def worker():
            try:
                self.prepare()
            except mixed.Denied as error:
                errors.append(str(error))

        self.service.receipts = delayed_receipt
        job = Thread(target=worker)
        job.start()
        try:
            self.assertTrue(entered.wait(5))
            self.assertEqual(self.call("status", reservation=self.rid)["result"], "PREPARING")
            self.assertEqual(self.call("cancel", reservation=self.rid)["result"], "CANCELLING")
            self.assertEqual(self.finish()["reason"], "GAME_RESERVATION_ACTIVE")
        finally:
            proceed.set()
            job.join(5)
        self.assertFalse(job.is_alive())
        self.assertEqual(errors, ["PREPARATION_CANCELLED"])
        self.assertEqual(self.call("status", reservation=self.rid)["result"], "CANCELLED")
        self.assertEqual(self.finish()["result"], "RELEASED")

    def test_rejects_replaced_bind_object_and_corrupted_image(self):
        self.call("open")
        self.catalog.path("image", self.image["sha256"]).write_bytes(b"corrupted")
        with self.assertRaises(ValueError):
            self.call("image", system="nes", game="stable", sha256=self.image["sha256"])
        self.prepare()
        obj = self.service.cache().objects / self.resource["sha256"]
        obj.unlink()
        obj.write_bytes(self.rom)
        obj.chmod(0o444)
        with self.assertRaisesRegex(mixed.Denied, "CLOUD_RESOURCE_UNVERIFIED"):
            self.call("handoff", reservation=self.rid)
        self.assertEqual(self.call("cancel", reservation=self.rid)["result"], "CANCELLED")

    def test_existing_scheduler_refreshes_the_same_catalog_between_interfaces(self):
        edited = deepcopy(self.publication)
        edited["games"]["stable"]["title"] = "Updated"
        previous, current = catalog.read_publication(self.fixture.contract, self.remote)
        manifest, objects = catalog.prepare_publication(
            self.fixture.contract, {"nes": edited}, revision=2, updated_at="2026-12-02T12:00:00Z",
            key_id="synthetic-publisher", previous_manifest=previous, previous_catalogs=current)
        raw = catalog.encode(manifest)
        catalog.publish(self.fixture.contract, self.remote, raw, self.fixture.sign(raw), objects)
        self.remote.reads.clear()
        state = self.fixture.home / "schedule"
        state.mkdir(mode=0o700)
        schedule = persistent_scheduler.Schedule(
            state, self.boot, "mixed", "2.3.37", clock=lambda: self.now, wall=lambda: self.now)

        def request(method, url, headers, body, limit):
            self.assertEqual((method, body), ("GET", None))
            asset = urlsplit(url).path.split("/contents/", 1)[1]
            data = self.remote.read(asset, limit)
            return (200, data) if data is not None else (404, b"")

        def tick():
            self.now += 1000
            mixed.refresh(schedule, stopping=lambda: False, link_available=lambda: self.online,
                          request_factory=lambda: request)

        with patch.object(mixed, "legacy_configured", return_value=self.service):
            tick()
            self.assertEqual(self.remote.reads, [])
            self.assertEqual(self.catalog.state()["active"], self.generation)
            self.assertEqual(self.finish()["mode"], "NORMAL")
            self.online = False
            tick()
            self.assertEqual(self.remote.reads, [])
            self.online = True
            tick()
            self.assertEqual(self.catalog.state()["active"], catalog.digest(raw))
            self.assertEqual(self.remote.reads, [catalog.MANIFEST,
                                               "gaming/catalogs/signatures/r2.json",
                                               "gaming/catalogs/nes/nes_20261202_r002.zip"])
