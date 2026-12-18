import hashlib
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
from urllib.error import HTTPError

from lib.gaming_cache import CacheSpaceError, GamingCache
from lib.gaming_inventory import InventoryJournal, RemoteProof
from lib.gaming_inventory_capture import InventoryCapture
from lib.gaming_reader import GraphReader, ReaderAccessDenied, ReaderGrant
from lib.gaming_resources import Resource
from lib.gaming_verifier import LaunchBudget, prepare_catalog_launch, prepare_cloud

LIBRARY = "11111111-2222-4333-8444-555555555555"
ROOT = "roms/psx/Lab discs/"


def disc_fixture(*, cue=None):
    payloads = {
        "disc-one": ("First Disc.cue", "disc", cue or b'FILE "./Shared Data.img" BINARY\n TRACK 01 MODE1/2352\n INDEX 01 00:00:00\nFILE "Guitar.wav" WAVE\n TRACK 02 AUDIO\n INDEX 01 00:00:00\n'),
        "disc-two": ("Second Disc.gdi", "disc", b'2\n1 0 4 2352 "Shared Data.img" 0\n2 300 0 2352 Track.bin 0\n'),
        "disc-three": ("Third Disc.chd", "disc", b"synthetic container"),
        "shared": ("Shared Data.img", "disc_file", b"shared fixture track"),
        "audio": ("Guitar.wav", "disc_file", b"audio fixture"),
        "track": ("Track.bin", "disc_file", b"binary fixture"),
        "sub": ("First Disc.sbi", "disc_file", b"synthetic subchannel"),
    }
    resources = {name: {"path": ROOT + path, "kind": kind, "bytes": len(raw),
                        "sha256": hashlib.sha256(raw).hexdigest()} for name, (path, kind, raw) in payloads.items()}
    launch = {"discs": ["disc-one", "disc-two", "disc-three"], "bios": [],
              "disc_files": {"disc-one": ["shared", "audio", "sub"], "disc-two": ["shared", "track"]}}
    return launch, resources, {ROOT + path: raw for path, _, raw in payloads.values()}


class DiscTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.cache = GamingCache(self.home, self.home / "personal", max_bytes=1024, reserve_bytes=0)
        self.catalog = Mock()
        launch, resources, self.payloads = disc_fixture()
        self.catalog.verified_selection.return_value = launch, resources
        self.fetch = Mock(side_effect=lambda path: [self.payloads[path]])
        self.args = dict(boot=LIBRARY, session="disc-test", system="psx", game_id="game")

    def prepare(self, generation="1" * 64, **options):
        return prepare_catalog_launch(self.catalog, self.cache, self.fetch,
                                      budget=LaunchBudget(max_files=12, max_bytes=1024, max_concurrent=1),
                                      generation=generation, **self.args, **options)

    def test_signed_descriptors_order_deduplication_and_pins(self):
        proof = self.prepare()
        self.assertEqual(["./" + ROOT + name for name in ("First Disc.cue", "Second Disc.gdi", "Third Disc.chd")],
                         (proof.tree / proof.entrypoint).read_text().splitlines())
        self.assertEqual(self.payloads[ROOT + "First Disc.sbi"], (proof.tree / ROOT / "First Disc.sbi").read_bytes())
        self.assertEqual(len(self.payloads), self.fetch.call_count)
        self.assertEqual(1, [call.args[0] for call in self.fetch.call_args_list].count(ROOT + "Shared Data.img"))
        self.cache.max_bytes = 1
        with self.assertRaises(CacheSpaceError):
            self.cache.clean()
        self.assertTrue(self.cache.release(LIBRARY, "disc-test"))

    def test_prepared_view_is_bound_to_boot_session_and_generation(self):
        proof = self.prepare()
        receipt_path = proof.tree.parent / "lease.json"
        initial = receipt_path.read_bytes()
        receipt = json.loads(initial)
        self.assertEqual(LIBRARY, receipt["boot"])
        self.assertEqual("disc-test", receipt["session"])
        self.assertEqual("1" * 64, receipt["generation"])
        self.assertEqual(proof, self.prepare())
        fetches = self.fetch.call_count

        with self.assertRaisesRegex(ValueError, "Gaming session collision"):
            self.prepare("2" * 64)
        self.assertEqual(initial, receipt_path.read_bytes())
        self.assertEqual(fetches, self.fetch.call_count)
        self.assertTrue(self.cache.release(LIBRARY, "disc-test"))

    def test_explicit_local_preparation_accepts_signed_multidisc_closure(self):
        _, resources = self.catalog.verified_selection.return_value
        for item in resources.values():
            item["strategy"] = "LOCAL_PREPARATION"
        proof = self.prepare(local_preparation=True, resource_ids=list(resources))
        self.assertEqual("launch.m3u", proof.entrypoint)
        self.assertEqual(len(resources), self.fetch.call_count)
        self.assertEqual("1" * 64, json.loads((proof.tree.parent / "lease.json").read_bytes())["generation"])

    def test_local_preparation_rejects_remote_or_incomplete_selection_before_read(self):
        _, resources = self.catalog.verified_selection.return_value
        for item in resources.values():
            item["strategy"] = "LOCAL_PREPARATION"
        with self.assertRaises(ValueError):
            self.prepare(local_preparation=True)
        with self.assertRaises(ValueError):
            self.prepare(local_preparation=True, resource_ids=list(resources)[1:])
        for strategy in ("REMOTE_READ", "FULL_LOCAL_FALLBACK", None):
            with self.subTest(strategy=strategy):
                resources["disc-one"]["strategy"] = strategy
                with self.assertRaisesRegex(ValueError, "CLOUD_RESOURCE_UNVERIFIED"):
                    self.prepare(local_preparation=True, resource_ids=list(resources))
        self.fetch.assert_not_called()
        self.assertFalse((self.cache.sessions / "disc-test").exists())

    def test_traversal_absolute_and_unsigned_descriptors_never_activate(self):
        for unsafe in (b"../Shared Data.img", b"/Shared Data.img", b"C:\\bad.img", b"Other.img",
                       b"Shared Data.img\rFILE hidden.img"):
            with self.subTest(reference=unsafe):
                launch, resources, self.payloads = disc_fixture(cue=b'FILE "' + unsafe + b'" BINARY\n')
                self.catalog.verified_selection.return_value = launch, resources
                with self.assertRaises(ValueError):
                    self.prepare()
                self.assertFalse((self.cache.sessions / "disc-test").exists())

    def test_missing_dependency_space_and_legacy_gate_precede_fetch(self):
        launch, resources = self.catalog.verified_selection.return_value
        prepare_args = dict(self.args, resource_ids=list(resources))
        with self.assertRaises(ValueError):
            prepare_cloud(self.catalog, self.cache, self.fetch, **prepare_args)
        self.cache.max_bytes = 1
        with self.assertRaises(CacheSpaceError):
            self.prepare()
        del launch["disc_files"]["disc-one"]
        with self.assertRaises(ValueError):
            self.prepare()
        self.fetch.assert_not_called()


class RecoveryTests(unittest.TestCase):
    def test_exact_page_repeat_and_racing_live_observation(self):
        with tempfile.TemporaryDirectory() as root:
            journal = InventoryJournal(root)
            capture = InventoryCapture(journal, LIBRARY)
            resources = [Resource(f"roms/gba/{name}", 1, "a" * 64) for name in ("recovered", "waiting", "race")]
            calls = []

            def proof(path):
                calls.append(path)
                if path.endswith("race"):
                    journal.observe({path: "remove"})
                if path.endswith("waiting"):
                    return RemoteProof("absent")
                return RemoteProof("present", 1, "a" * 64)

            self.assertEqual({"pending": 3}, capture.recover_page(resources, proof, quiet=False))
            self.assertEqual([], calls)
            self.assertEqual({"confirmed": 1, "pending": 2}, capture.recover_page(resources, proof, quiet=True))
            self.assertEqual([item.path for item in resources], calls)
            self.assertEqual({"unchanged": 1, "pending": 1, "review": 1},
                             capture.recover_page(resources, proof, quiet=True))
            self.assertEqual(1, journal.confirmed_since(0)["revision"])
            with self.assertRaises(ValueError):
                capture.recover_page(resources, proof, quiet=True, limit=1)


def response(data, code=200, headers=None):
    result = BytesIO(data)
    result.code = code
    result.headers = headers or {}
    return result


class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.listing = json.dumps({"value": [{"id": "fixture", "size": 4, "file": {}}]}).encode()
        self.transport = Mock()
        self.grant = Mock(return_value=ReaderGrant("reader", frozenset(("Files.Read",)), "synthetic-token"))
        self.reader = GraphReader(account="reader", drive="storage", folder="fixture-folder",
                                  authorize=self.grant, opener=self.transport)

    def test_get_only_renewal_download_reconnect_and_revocation(self):
        self.transport.open.side_effect = [HTTPError("", 401, "", {}, None), response(self.listing),
                                           OSError("offline"), response(self.listing),
                                           response(b"", 302, {"Location": "https://example.files.1drv.com/synthetic"}),
                                           response(b"crypt"[:4]), HTTPError("", 403, "", {}, None)]
        self.assertEqual({"fixture": 4}, self.reader.list_authorized())
        self.grant.assert_any_call(force_refresh=True)
        with self.assertRaises(OSError):
            self.reader.list_authorized()
        self.assertEqual({"fixture": 4}, self.reader.list_authorized())
        self.assertEqual(b"cryp", self.reader.read_fixture("fixture", max_bytes=4))
        requests = [call.args[0] for call in self.transport.open.call_args_list]
        self.assertTrue(all(item.get_method() == "GET" for item in requests))
        self.assertIsNone(requests[-1].get_header("Authorization"))
        with self.assertRaises(ReaderAccessDenied):
            self.reader.list_authorized()
        with self.assertRaises(ValueError):
            self.reader.read_fixture("fixture", max_bytes=4)

    def test_write_scope_unlisted_id_and_untrusted_redirect_are_blocked(self):
        self.grant.return_value = ReaderGrant("reader", frozenset(("Files.ReadWrite",)), "synthetic-token")
        with self.assertRaises(PermissionError):
            self.reader.list_authorized()
        self.transport.open.assert_not_called()
        self.grant.return_value = ReaderGrant("reader", frozenset(("Files.Read",)), "synthetic-token")
        self.transport.open.side_effect = [response(self.listing),
                                          response(b"", 302, {"Location": "https://different.example/synthetic"})]
        self.reader.list_authorized()
        with self.assertRaises(ValueError):
            self.reader.read_fixture("outside", max_bytes=4)
        with self.assertRaises(ValueError):
            self.reader.read_fixture("fixture", max_bytes=4)
        self.assertEqual(2, self.transport.open.call_count)
