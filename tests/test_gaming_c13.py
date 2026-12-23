"""C13: exercise the exporter executable against the real C12 filesystem contract."""
from pathlib import Path
import os
import subprocess
import sys
import unittest
from xml.etree import ElementTree

import test_gaming_catalog_runtime as setup
from lib import cloud_daemon, gaming, gaming_catalog as catalog, persistent_scheduler, quiesce
from lib.gaming_catalog_runtime import MasterPublication
from lib.gaming_inventory import InventoryJournal, RemoteProof
from lib.gaming_inventory_baseline import generation_digest


class EditorialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        setup.RuntimeTests.setUpClass()
        cls.addClassCleanup(setup.RuntimeTests.doClassCleanups)

    def setUp(self):
        self.harness = setup.RuntimeTests()
        self.harness.setUp()
        self.addCleanup(self.harness.doCleanups)
        h = self.harness
        h.schedule.wall = lambda: h.now
        self.plan = h.home / "plan.json"
        self.scrapes = h.home / "scrapes"
        self.baseline = h.home / "baseline.json"
        cut = {"schema": 1, "captured_at": "2026-12-01T00:00:00Z", "journal_revision": 0,
               "excluded": 0, "entries": {}}
        cut["generation"] = generation_digest(cut)
        self.baseline.write_bytes(catalog.encode(cut))
        self.journal = InventoryJournal(h.home)
        h.runtime.publish = MasterPublication(h.contract, h.remote, h.inbox, h.spool, self.baseline,
                                              self.journal.confirmed_since)
        payload = b"C13 synthetic resource"
        self.desc = {"path": "roms/nes/test.nes", "bytes": len(payload), "sha256": catalog.digest(payload)}
        self.cut = cut
        self.worker = cloud_daemon.Daemon(h.path, h.root, "boot", "c13", log=lambda _: None,
                                         observe=lambda _: {"route": "AVAILABLE", "presence": "PRESENT"})
        self.worker.catalog, self.worker.schedule = h.runtime, h.schedule

    def prepare(self, revision, *, title="C13 first", marker="./stable.cloud", image="./cover.png",
                include=True):
        root = self.scrapes / "nes"
        root.mkdir(parents=True, exist_ok=True)
        xml = ElementTree.Element("gameList")
        if include:
            game = ElementTree.SubElement(xml, "game")
            for tag, text in (("path", marker), ("name", title), ("image", image)):
                ElementTree.SubElement(game, tag).text = text
        ElementTree.ElementTree(xml).write(root / "gamelist.xml")
        (root / "cover.png").write_bytes(b"\x89PNG\r\n\x1a\nC13 image")
        platform = {"games": {"stable": {"title": "Original", "launch": {"primary": "rom", "bios": []},
                                         "media": {}}},
                    "resources": {"rom": {**self.desc, "kind": "rom"}}, "retired_games": []}
        self.plan.write_bytes(catalog.encode({
            "schema": 1, "inventory_generation": self.cut["generation"], "inventory_revision": 1,
            "revision": revision, "updated_at": f"2026-12-{revision:02d}T12:00:00Z",
            "key_id": "synthetic-publisher", "platforms": {"nes": platform}, "retired_systems": [],
        }))

    def export(self, *, ok=True):
        h = self.harness
        root = Path(__file__).resolve().parents[1]
        result = subprocess.run(
            [sys.executable, "-m", "tools.gaming_emuelec_editorial", "--plan", str(self.plan),
             "--scrapes", str(self.scrapes), "--inbox", str(h.inbox), "--library-id", h.contract.library_id],
            cwd=root, env={**os.environ, "PYTHONPATH": str(root / "service.cloud.masqelec")}, capture_output=True)
        self.assertEqual(result.returncode == 0, ok, result.stderr.decode())
        return result.stdout.strip().decode()

    def tick(self):
        self.harness.now += 1000
        self.worker.tick()

    def prove(self):
        item = self.desc
        intent = self.journal.record("c13", "add", item["path"], size=item["bytes"], sha256=item["sha256"])
        self.assertTrue(self.journal.confirm("c13", intent, quiet=True, probe=lambda _: RemoteProof(
            "present", item["bytes"], item["sha256"])))

    @unittest.skip("Retired C13/1 publisher; superseded by navigation C13/2")
    def test_exporter_real_completion_and_incremental_consumer(self):
        h = self.harness
        self.prepare(1)
        first_editorial = self.export()
        marker = h.inbox / "ready.json"
        self.assertEqual(catalog.decode(marker.read_bytes()), {"schema": 1, "sha256": first_editorial})
        editorial_stat = marker.stat()
        self.assertEqual(self.export(), first_editorial)
        self.assertEqual(marker.stat().st_ino, editorial_stat.st_ino)
        self.tick()
        self.assertEqual(h.reason("publish"), "gaming_waiting_for_matching_inventory")
        self.prove()
        self.tick()
        first = h.sign_proposal(1)
        self.tick()
        self.assertEqual(h.fixture.client.verified_view()[0], first)
        self.assertEqual(h.remote.commits, [catalog.MANIFEST])

        self.prepare(2, title="C13 update")
        second_editorial = self.export()
        self.assertNotEqual(second_editorial, first_editorial)
        self.tick()
        second = h.sign_proposal(2)
        reads_before_session = len(h.remote.reads)
        quiesce.write_state(h.root, gaming.SESSION, {"mode": "GAMING", "boot_id": "boot"})
        self.tick()
        self.assertEqual(len(h.remote.reads), reads_before_session)
        self.assertEqual(h.fixture.client.verified_view()[0], first)
        (h.root / gaming.SESSION).unlink()
        h.remote.fail_commit = True
        self.tick()
        self.assertEqual(h.fixture.client.verified_view()[0], first)
        self.assertEqual(h.reason("publish"), "gaming_transport_unavailable")
        previous_puts = list(h.remote.puts)

        # Restart the daemon worker with the same durable scheduler directory.
        self.worker.schedule = persistent_scheduler.Schedule(
            h.path, "new-boot", "new-process", "c12", clock=lambda: h.now, wall=lambda: h.now, owner="daemon")
        self.worker.observe = lambda _: {"route": "UNAVAILABLE", "presence": "PRESENT"}
        self.tick()
        self.assertEqual(h.reason("publish"), "gaming_no_route")
        h.remote.fail_commit = False
        self.worker.observe = lambda _: {"route": "AVAILABLE", "presence": "PRESENT"}
        consumer_reads = []
        sync = h.runtime.local.sync

        def observe_sync(*args, **kwargs):
            start = len(h.remote.reads)
            output = sync(*args, **kwargs)
            consumer_reads.extend(h.remote.reads[start:])
            return output

        h.runtime.local.sync = observe_sync
        self.tick()
        self.assertEqual(consumer_reads, [catalog.MANIFEST, "gaming/catalogs/signatures/r2.json",
                                          "gaming/catalogs/nes/nes_20261202_r002.zip"])
        self.assertEqual(h.remote.puts, previous_puts)
        self.assertEqual(h.fixture.client.verified_view()[0], second)
        self.assertEqual(h.fixture.client.verified_game("nes", "stable")[0]["title"], "C13 update")
        self.tick()
        self.assertEqual(h.remote.commits, [catalog.MANIFEST, catalog.MANIFEST])
        self.assertTrue(h.fixture.client.path("manifest", first).is_file())

    @unittest.skip("Retired C13/1 publisher; superseded by navigation C13/2")
    def test_invalid_export_keeps_marker_and_missing_reused_image_blocks_publish(self):
        h = self.harness
        self.prove()
        self.prepare(1)
        first_editorial = self.export()
        self.tick()
        first = h.sign_proposal(1)
        self.tick()
        for options in ({"include": False}, {"marker": "./../stable.cloud"},
                        {"image": "../cover.png"}):
            self.prepare(2, **options)
            self.export(ok=False)
            self.assertEqual(catalog.decode((h.inbox / "ready.json").read_bytes())["sha256"], first_editorial)
        self.prepare(2, title="C13 metadata only")
        self.export()
        self.tick()
        h.sign_proposal(2)
        image, = (path for path in h.remote.files if path.startswith("gaming/media/"))
        del h.remote.files[image]
        self.tick()
        self.assertEqual(h.fixture.client.verified_view()[0], first)
        self.assertEqual(h.remote.commits, [catalog.MANIFEST])
        self.assertEqual(h.reason("publish"), "gaming_generation_rejected")

    def test_corrupted_completed_stage_cannot_replace_active_catalog(self):
        h = self.harness
        self.prove()
        self.prepare(1)
        first_editorial = self.export()
        staged = h.inbox / "generations" / first_editorial / "editorial.json"
        staged.write_bytes(b"{}")
        self.tick()
        self.assertFalse(h.remote.commits)
        self.assertEqual(h.reason("publish"), "gaming_generation_rejected")
