"""C12 wiring with signed fixtures and isolated scheduler state."""
from copy import deepcopy
import threading
import unittest
from unittest.mock import patch

import test_gaming_catalog_v2 as fixtures
from lib import backend_owner, cloud_daemon, gaming_catalog as catalog, gaming_github
from lib import persistent_scheduler, quiesce
from lib.gaming_catalog_runtime import MasterPublication, Runtime, export_confirmed
from lib.gaming_inventory import InventoryJournal, RemoteProof
from lib.gaming_inventory_baseline import generation_digest


class RuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if getattr(fixtures.CatalogV2Tests, "__unittest_skip__", False):
            raise unittest.SkipTest("Lab Ed25519 and schema tools required")
        fixtures.CatalogV2Tests.setUpClass()
        cls.addClassCleanup(fixtures.CatalogV2Tests.doClassCleanups)

    def setUp(self):
        self.fixture = fixtures.CatalogV2Tests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.home = self.fixture.home
        self.contract = self.fixture.contract
        self.remote = self.fixture.remote
        self.remote.branch = gaming_github.LAB_BRANCH
        self.root = self.home / "run"
        self.path = backend_owner.schedule_path(self.home)
        backend_owner.select(self.path, backend_owner.DAEMON, self.root)
        self.now = 0
        self.schedule = persistent_scheduler.Schedule(
            self.path, "boot", "c12", "c12", clock=lambda: self.now, owner="daemon")
        self.runtime = Runtime(self.root, self.home, self.fixture.client, self.remote, interval=1)
        self.inbox = self.home / "inbox"
        self.inbox.mkdir(mode=0o700)
        self.spool = self.home / "spool"
        self.spool.mkdir(mode=0o700)

    def tick(self):
        self.now += 1000
        self.runtime.tick(self.schedule, offline=False)

    def reason(self, job):
        return self.schedule.read()["tasks"]["gaming_catalog_" + job].get("reason")

    def snapshot(self, revision, baseline, journal_revision, platforms, objects):
        raw = catalog.encode({"schema": 1, "inventory_generation": baseline["generation"],
                              "inventory_revision": journal_revision, "revision": revision,
                              "updated_at": f"2026-12-{revision:02d}T12:00:00Z",
                              "key_id": "synthetic-publisher", "platforms": platforms,
                              "retired_systems": []})
        sha = catalog.digest(raw)
        source = self.inbox / "generations" / sha
        source.mkdir(parents=True)
        for path, data in {"editorial.json": raw, **objects}.items():
            target = source / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        return sha

    def sign_proposal(self, revision):
        for candidate in self.spool.glob("*.json"):
            raw = candidate.read_bytes()
            if candidate.name.endswith(".sig.json"):
                continue
            if self.contract.manifest(raw)["revision"] == revision:
                candidate.with_suffix(".sig.json").write_bytes(self.fixture.sign(raw))
                return catalog.digest(raw)
        self.fail("No publication proposal")

    def test_master_completion_inventory_consumer_retry_and_rollback(self):
        baseline = {"schema": 1, "captured_at": "2026-12-01T00:00:00Z",
                    "journal_revision": 0, "excluded": 0, "entries": {}}
        baseline["generation"] = generation_digest(baseline)
        base = self.home / "baseline.json"
        base.write_bytes(catalog.encode(baseline))
        journal = InventoryJournal(self.home)
        export = self.home / "confirmed.json"

        def confirmed(cursor):
            export_confirmed(self.home, base, export)
            result = catalog.decode(export.read_bytes())
            self.assertEqual(result["from_revision"], cursor)
            return result["changes"]

        self.runtime.publish = MasterPublication(self.contract, self.remote, self.inbox,
                                                 self.spool, base, confirmed)
        manifest, fixture_objects = self.fixture.artifacts[1]
        platforms = {system: {key: value for key, value in self.contract.platform(
            fixture_objects[entry["package"]["path"]], manifest, system).items()
            if key in ("games", "resources", "retired_games")}
            for system, entry in manifest["systems"].items() if entry["state"] == "active"}
        resources = [resource for inventory in platforms.values() for resource in inventory["resources"].values()]
        sha = self.snapshot(1, baseline, len(resources), platforms, fixture_objects)
        self.tick()
        self.assertEqual(self.reason("publish"), "gaming_waiting_for_scrape")
        (self.inbox / "ready.json").write_bytes(catalog.encode({"schema": 1, "sha256": sha}))
        self.tick()
        self.assertEqual(self.reason("publish"), "gaming_waiting_for_matching_inventory")
        self.assertNotIn(catalog.MANIFEST, self.remote.files)
        for index, resource in enumerate(resources):
            name = f"receipt-{index}"
            intent = journal.record(name, "add", resource["path"],
                                    size=resource["bytes"], sha256=resource["sha256"])
            self.assertTrue(journal.confirm(name, intent, quiet=True, probe=lambda _: RemoteProof(
                "present", resource["bytes"], resource["sha256"])))
        self.tick()
        self.assertEqual(self.reason("publish"), "gaming_waiting_for_signature")
        self.assertNotIn(catalog.MANIFEST, self.remote.files)
        first = self.sign_proposal(1)
        self.tick()
        self.assertEqual(self.fixture.client.verified_view()[0], first)

        updated = deepcopy(platforms)
        system, changed_platform = next(iter(updated.items()))
        game = next(iter(changed_platform["games"].values()))
        image = b"\x89PNG\r\n\x1a\nC12 synthetic image"
        game["media"]["cover"] = {"bytes": len(image), "sha256": catalog.digest(image), "type": "image/png"}
        image_path = catalog.media_path(game["media"]["cover"])
        second_ready = self.snapshot(2, baseline, len(resources), updated, {image_path: image})
        (self.inbox / "ready.json").write_bytes(catalog.encode({"schema": 1, "sha256": second_ready}))
        self.tick()
        second = self.sign_proposal(2)
        self.runtime.publish()
        self.runtime.publish = None
        self.remote.fail_path = image_path
        self.tick()
        self.assertEqual(self.reason("sync"), "gaming_transport_unavailable")
        self.assertEqual(self.fixture.client.verified_view()[0], first)
        self.remote.fail_path = None
        self.remote.reads.clear()
        self.tick()
        self.assertEqual(self.fixture.client.verified_view()[0], second)
        self.assertEqual(self.remote.reads, [catalog.MANIFEST, "gaming/catalogs/signatures/r2.json", image_path])
        self.assertTrue(self.fixture.client.rollback(transport_ports=True))
        self.assertEqual(self.fixture.client.verified_view()[0], first)
        forged = self.contract.manifest(self.remote.files[catalog.MANIFEST])
        forged["updated_at"] = "2026-12-03T12:00:00Z"
        self.remote.files[catalog.MANIFEST] = catalog.encode(forged)
        self.tick()
        self.assertEqual(self.reason("sync"), "gaming_generation_rejected")
        self.assertEqual(self.fixture.client.verified_view()[0], first)

    def test_c05b_socket_stays_responsive_and_admission_tracks_work(self):
        entered, complete = threading.Event(), threading.Event()

        def catalog_tick(schedule, *, offline):
            with quiesce.operation(self.root, worker="gaming_catalog"):
                entered.set()
                complete.wait(4)

        self.runtime.tick = catalog_tick
        worker = cloud_daemon.Daemon(
            self.path, self.root, "boot", "c12", log=lambda _: None,
            observe=lambda _: {"route": "AVAILABLE", "presence": "PRESENT"},
            catalog_factory=lambda _: self.runtime)
        thread = threading.Thread(target=worker.serve)
        thread.start()
        try:
            self.assertTrue(entered.wait(2))
            self.assertNotEqual(cloud_daemon.status(self.root), None)
            self.assertFalse(quiesce.drained(self.root))
        finally:
            complete.set()
            worker.stopping = True
            cloud_daemon.status(self.root)
            thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertTrue(quiesce.drained(self.root))

    def test_admission_blocks_catalog_without_affecting_other_jobs(self):
        worker = cloud_daemon.Daemon(self.path, self.root, "boot", "c12",
                                    observe=lambda _: {"route": "AVAILABLE", "presence": "PRESENT"},
                                    log=lambda _: None)
        worker.schedule, worker.catalog = self.schedule, self.runtime
        with patch.object(cloud_daemon, "operating_mode", return_value="GAMING"):
            worker.tick()
        self.assertFalse(self.remote.reads)
        self.assertNotIn("gaming_catalog_sync", self.schedule.read().get("tasks", {}))
