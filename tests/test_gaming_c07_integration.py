import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from lib.gaming_cache import CacheSpaceError, GamingCache
from lib.gaming_catalog import catalogs_and_media
from lib.gaming_github import API, LAB_BRANCH, https_contents_request, lab_transport
from lib.gaming_inventory import InventoryJournal, RemoteProof
from lib.gaming_inventory_capture import (
    InventoryCapture, LocalEvents, capture_tick, exact_proof, local_fingerprint, rc_snapshot,
)
from lib.gaming_verifier import LaunchBudget, prepare_catalog_launch, prepare_cloud

LIBRARY = "24613410-b70a-4176-9918-448ebf08e876"
ROM = "roms/gba/test"
SCRIPT = "ports_scripts/test.sh"
DATA = "ports/test/data"
BIOS = "bios/test"
PAYLOAD = b"synthetic"
SHA = hashlib.sha256(PAYLOAD).hexdigest()


class CaptureTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.file = self.root / ROM
        self.file.parent.mkdir(parents=True)
        self.journal = InventoryJournal(self.root)
        self.capture = InventoryCapture(self.journal, LIBRARY)

    def test_linux_watch_ticks_after_write_and_delete(self):
        remote = Mock(return_value=RemoteProof("present", len(PAYLOAD), SHA))
        rpc = Mock(side_effect={
            "vfs/stats": {"diskCache": dict(uploadsQueued=0, uploadsInProgress=0,
                                             erroredFiles=0, outOfSpace=False)},
            "core/stats": {"transferring": []},
            "core/transferred": {"transferred": []},
        }.__getitem__)
        with LocalEvents(self.root) as events:
            events.add("roms/gba")
            self.file.write_bytes(PAYLOAD)
            run = lambda: capture_tick(events, self.capture, rpc,
                                       lambda path: local_fingerprint(self.root, path), remote)
            self.assertEqual(({"confirmed": 1}, False), run())
            row, = self.journal.confirmed_since(0)["operations"]
            self.assertEqual(("add", "gba", ROM), (row["operation"], row["platform"], row["path"]))
            self.file.unlink()
            remote.return_value = RemoteProof("absent")
            self.assertEqual(({"confirmed": 1}, False), run())
            deletion, = self.journal.confirmed_since(1)["operations"]
            self.assertEqual((row["id"], "remove"), (deletion["id"], deletion["operation"]))

    def test_exact_remote_proof_checks_bytes_and_distinguishes_failures(self):
        reader = Mock(return_value=[PAYLOAD[:3], PAYLOAD[3:]])
        self.assertEqual(RemoteProof("present", len(PAYLOAD), SHA),
                         exact_proof(ROM, reader, max_bytes=len(PAYLOAD)))
        self.assertEqual(RemoteProof("unavailable"), exact_proof(ROM, reader, max_bytes=1))
        reader.return_value = None
        self.assertEqual(RemoteProof("absent"), exact_proof(ROM, reader, max_bytes=1))
        reader.side_effect = PermissionError()
        self.assertEqual(RemoteProof("unavailable"), exact_proof(ROM, reader, max_bytes=1))
        self.assertTrue(all(call.args == (ROM,) for call in reader.call_args_list))

    def test_loss_of_watch_and_local_symlinks_are_safe(self):
        self.file.symlink_to("/dev/null")
        with self.assertRaises(OSError):
            local_fingerprint(self.root, ROM)
        with LocalEvents(self.root) as events:
            events.add("roms/gba")
            (self.file.parent / "new-subdirectory").mkdir()
            self.assertEqual(({}, True), events.poll())

    def test_queue_and_recent_history_do_not_confirm_remote(self):
        rc_state = rc_snapshot({"transferring": [{"name": ROM}]}, {"transferred": [
            {"name": ROM, "checked": False, "error": ""},
            {"name": SCRIPT, "checked": False, "error": "failed"},
            {"name": DATA, "checked": False, "error": ""},
        ]})
        self.assertEqual({ROM: "active", SCRIPT: "failed", DATA: "awaiting_proof"}, rc_state)
        self.capture.ingest({ROM: "write"})
        reopened = InventoryCapture(InventoryJournal(self.root), LIBRARY)
        reader = Mock()
        self.assertEqual({"active": 1}, reopened.cycle(status=rc_state, quiet=False,
                                                       local_probe=reader, remote_probe=reader))
        reader.assert_not_called()
        self.assertIn(ROM, reopened.journal.read()["observed"])

    def test_observation_arriving_during_proof_remains_pending(self):
        self.capture.ingest({ROM: "write"})
        self.file.write_bytes(PAYLOAD)

        def probe(_):
            self.capture.ingest({ROM: "write"})
            return RemoteProof("present", len(PAYLOAD), SHA)

        self.assertEqual({}, self.capture.cycle(status={}, quiet=True,
                                                local_probe=lambda path: local_fingerprint(self.root, path),
                                                remote_probe=probe))
        self.assertEqual([], self.journal.confirmed_since(0)["operations"])
        self.assertIn(ROM, self.journal.read()["observed"])

    def test_reconciliation_of_known_paths_preserves_absent_or_offline_entries(self):
        self.file.write_bytes(PAYLOAD)
        self.capture.ingest({ROM: "write"})
        self.capture.cycle(status={}, quiet=True,
                           local_probe=lambda path: local_fingerprint(self.root, path),
                           remote_probe=lambda _: RemoteProof("present", len(PAYLOAD), SHA))
        self.assertEqual({ROM: "review", SCRIPT: "unknown"},
                         self.capture.reconcile([ROM, SCRIPT], lambda _: RemoteProof("absent")))
        self.assertEqual({ROM: "unavailable"},
                         self.capture.reconcile([ROM], lambda _: None))
        self.assertEqual(1, self.journal.confirmed_since(0)["revision"])


class VerifyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.personal = self.root / "private"
        self.cache = GamingCache(self.root, self.personal, max_bytes=1024, reserve_bytes=0)
        self.args = dict(boot=LIBRARY, session="test", system="gba", game_id="game")

    def selection(self):
        def descriptor(path):
            return {"path": path, "bytes": len(PAYLOAD), "sha256": SHA}
        return ({"port_script": "script", "dependencies": ["data"], "bios": ["bios"]},
                {key: descriptor(path) for key, path in zip(("script", "data", "bios"), (SCRIPT, DATA, BIOS))})

    def test_port_closure_is_cached_and_pins_protect_local_files(self):
        catalog = Mock()
        catalog.verified_selection.return_value = self.selection()
        fetch = Mock(return_value=[PAYLOAD])
        proof = prepare_cloud(catalog, self.cache, fetch, resource_ids=["bios", "script", "data"], **self.args)
        self.assertTrue(proof.port)
        self.assertEqual(SCRIPT, proof.entrypoint)
        self.assertTrue(all((proof.tree / path).read_bytes() == PAYLOAD for path in (SCRIPT, DATA, BIOS)))
        self.assertEqual([], self.cache.clean())
        self.assertEqual(1, fetch.call_count)  # content deduplicated
        saves = self.cache.port_workspace(self.personal / "test")
        (saves / "save.dat").write_bytes(PAYLOAD)
        self.cache.release(LIBRARY, "test")
        self.assertEqual(PAYLOAD, (saves / "save.dat").read_bytes())

    def test_missing_extra_and_unverified_dependencies_fail_before_launch(self):
        catalog = Mock()
        catalog.verified_selection.return_value = self.selection()
        fetch = Mock(return_value=[b"bad"])
        for ids in (["script"], ["script", "data", "bios", "extra"]):
            with self.assertRaises(ValueError):
                prepare_cloud(catalog, self.cache, fetch, resource_ids=ids, **self.args)
        fetch.assert_not_called()
        with self.assertRaises(ValueError):
            prepare_cloud(catalog, self.cache, fetch, resource_ids=["script", "data", "bios"], **self.args)
        self.assertFalse((self.cache.sessions / "test").exists())


class CatalogLaunchTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.cache = GamingCache(self.root, self.root / "personal", max_bytes=1024, reserve_bytes=0)
        self.catalog = Mock()
        self.fetch = Mock(return_value=[PAYLOAD])
        self.budget = LaunchBudget(max_files=30, max_bytes=1024, max_concurrent=1)
        self.ids = [f"disc-{number}" for number in range(18)]
        self.descriptors = {key: {"path": f"roms/psx/title/{key}.chd", "bytes": len(PAYLOAD), "sha256": SHA}
                            for key in self.ids}
        self.catalog.verified_selection.return_value = ({"discs": self.ids, "bios": []}, self.descriptors)

    def prepare(self):
        return prepare_catalog_launch(self.catalog, self.cache, self.fetch, budget=self.budget,
                                      boot=LIBRARY, session="test", generation=SHA, system="psx", game_id="game",
                                      resource_ids=self.ids[::-1])

    def test_large_closure_generates_ordered_local_playlist_and_holds_pins(self):
        result = self.prepare()
        self.assertEqual("launch.m3u", result.entrypoint)
        self.assertEqual(SHA, result.generation)
        self.catalog.verified_selection.assert_called_once_with("psx", "game", expected_generation=SHA)
        playlist = result.tree / result.entrypoint
        self.assertEqual(["./" + self.descriptors[key]["path"] for key in self.ids],
                         playlist.read_text().splitlines())
        self.assertEqual(result, self.prepare())
        self.fetch.assert_called_once()
        self.cache.max_bytes = len(PAYLOAD) - 1
        with self.assertRaises(CacheSpaceError):
            self.cache.clean()
        self.assertTrue(self.cache.release(LIBRARY, "test"))
        self.assertEqual([SHA], self.cache.clean())

    def test_file_byte_space_and_concurrency_limits(self):
        self.budget = LaunchBudget(max_files=17, max_bytes=1024, max_concurrent=1)
        with self.assertRaises(ValueError):
            self.prepare()
        self.budget = LaunchBudget(max_files=30, max_bytes=len(PAYLOAD) * 17, max_concurrent=1)
        with self.assertRaises(ValueError):
            self.prepare()
        self.budget = LaunchBudget(max_files=30, max_bytes=1024, max_concurrent=1)
        self.budget.slots.acquire()
        try:
            with self.assertRaises(ValueError):
                self.prepare()
        finally:
            self.budget.slots.release()
        self.cache.max_bytes = len(PAYLOAD) - 1
        with self.assertRaises(CacheSpaceError):
            self.prepare()
        self.fetch.assert_not_called()

    def test_unverified_sidecars_and_altered_playlist_fail_closed(self):
        disc = self.descriptors[self.ids[0]]
        original = disc["path"]
        disc["path"] = original.removesuffix(".chd") + ".cue"
        with self.assertRaises(ValueError):
            self.prepare()
        self.fetch.assert_not_called()
        disc["path"] = original
        result = self.prepare()
        playlist = result.tree / result.entrypoint
        playlist.chmod(0o600)
        playlist.write_text("./wrong.chd\n")
        with self.assertRaises(ValueError):
            self.prepare()


class DistributionTests(unittest.TestCase):
    def test_http_transport_restricts_credentials_and_rejects_redirects(self):
        with patch("urllib.request.OpenerDirector.open") as open_:
            open_.side_effect = HTTPError(API + "gaming/manifest.json", 302, "redirect", {}, None)
            request = https_contents_request(read_token="synthetic", publish_token=None)
            self.assertEqual((302, b""), request("GET", API + "gaming/manifest.json", {}, None, 1024))
            self.assertEqual("Bearer synthetic", open_.call_args.args[0].get_header("Authorization"))
            read_only = lab_transport(read_token="synthetic")
            self.assertEqual(LAB_BRANCH, read_only.branch)
            with self.assertRaises(PermissionError):
                read_only.put_immutable("gaming/catalogs/signatures/r1.json", b"x")
            with self.assertRaises(ValueError):
                request("GET", "https://example.invalid/", {}, None, 1024)
            self.assertEqual(1, open_.call_count)

    def test_media_deduplicated_without_accumulated_quota(self):
        manifest = {
            "systems": {
                "gba": {"state": "active", "package": "x"}
            }
        }

        contract = Mock()
        image = {"bytes": 8 * 1024 * 1024, "sha256": SHA}

        contract.platform.return_value = {
            "games": {
                "a": {"media": {"cover": image}},
                "b": {"media": {"cover": image}},
            }
        }

        _, media = catalogs_and_media(
            contract, manifest, lambda _: b"x"
        )

        self.assertEqual(1, len(media))

        for number in range(32):
            contract.platform.return_value["games"][str(number)] = {
                "media": {
                    "cover": {
                        "bytes": 8 * 1024 * 1024,
                        "sha256": format(number, "064x"),
                    }
                }
            }

        _, media = catalogs_and_media(
            contract, manifest, lambda _: b"x"
        )

        self.assertGreater(
            sum(item["bytes"] for item in media.values()),
            128 * 1024 * 1024,
        )
