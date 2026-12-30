"""RC18 synthetic provider fixtures; no ROM contents or physical mounts required."""
from contextlib import contextmanager
import hashlib
import shutil
from types import SimpleNamespace
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from lib import gaming_arcade_cache as cache, gaming_arcade_runtime as runtime
from lib import gaming_catalog as c, gaming_direct_policy as policy, gaming_ipc
from lib import gaming_mixed as mixed, gaming_navigation as nav, gaming_remote_direct as direct
from lib import quiesce as q


class ArcadeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        self.root, self.profile, self.mount = (home / value for value in ("runtime", "profile", "mount"))
        for path in (self.root, self.profile, self.mount):
            path.mkdir(mode=0o700)
        self.boot, self.sid, self.rid = [str(uuid4()) for _ in range(3)]
        self.generation = "c" * 64
        self.marker = {"revision": 1, "digest": "a" * 64}
        self.probe = ("EXITED", "")
        self.now = time.monotonic()
        self.controller = object.__new__(direct.Direct)
        mixed.Mixed.__init__(
            self.controller, self.root, self.profile, self.boot, None,
            personal=home / "personal", mount=self.mount,
            probe=lambda: self.probe, recovery=lambda: "b" * 32,
            receipts=lambda: [{"id": self.mid}, {"id": self.mid}],
            online=lambda _: {"route": "AVAILABLE"})
        self.mid = cache.directory_mount(self.mount)[0]
        self.controller.interface = lambda *args, **kwargs: {"kodi_invocation": "a" * 32}
        primary = self.resource("roms/mame/clone.zip", "primary", b"fixture1" * 1000)
        parent = self.resource("roms/mame/parent.zip", "parent", b"fixture2" * 1000)
        self.entry = {"system": "mame", "romset": "fbneo", "files": [primary, parent]}
        self.game = nav.game_id(primary["path"])
        policy.validate_entry(self.game, self.entry)
        self.doc = {"manifest": {"generation": self.generation},
                    "index": {"games": {self.game: {"platform": "mame", "format": "zip",
                                                   "resource_revision": primary["revision"]}}},
                    "resolver": {"paths": {self.game: primary["path"]}}, "binding": {}}
        self.controller.policy = lambda: {"marker": self.marker, "body": {"games": {self.game: self.entry}}}
        q.write_state(self.root, mixed.VIEW, {"boot": self.boot, "session": self.sid,
                     "generation": self.generation, "extended": cache.PIN_MODE, "policy": self.marker,
                     "expires_at": self.now + 3600})
        self.worker = runtime.Worker()
        self.addCleanup(patch.stopall)
        self.addCleanup(self.worker.close)
        patch.object(direct, "document", return_value=self.doc).start()
        self.fetches = []
        self.original_stream = self.controller.remote_stream

        @contextmanager
        def observed(source, mid, identity):
            self.fetches.append(source.name)
            with self.original_stream(source, mid, identity) as stream:
                yield stream

        self.controller.remote_stream = observed

    def resource(self, relative, kind, payload):
        path = self.mount / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        identity = self.controller.remote_identity(path, self.mid)
        return {"path": relative, "kind": kind, "bytes": len(payload),
                "revision": policy.revision(relative, identity), "sha256": None}

    def request(self, rid=None):
        return {"library": nav.LIBRARY, "generation": self.generation, "system": "mame",
                "game": self.game, "reservation": rid or self.rid}

    def prepare(self, rid=None):
        with runtime.using(self.worker):
            return self.controller.prepare(self.sid, self.request(rid))

    def status(self, rid=None):
        end = time.monotonic() + 5
        while time.monotonic() < end:
            try:
                return self.controller.control("status", self.sid, rid or self.rid)
            except BlockingIOError:
                time.sleep(0.01)
        self.fail("STATUS blocked")

    def ready(self, rid=None):
        end = time.monotonic() + 5
        while time.monotonic() < end:
            result = self.status(rid)
            if result["result"] not in ("PREPARING", "CANCELLING"):
                return result
            time.sleep(0.01)
        self.fail("Preparation did not finish")

    def finish(self, rid=None):
        rid = rid or self.rid
        offer = self.controller.control("handoff", self.sid, rid)
        self.probe = ("RUNNING", "c" * 32)
        attached = self.controller.control("attach", self.sid, rid)
        self.assertEqual(attached["cache_digest"], offer["cache_digest"])
        self.probe = ("EXITED", "c" * 32)
        self.assertEqual(self.controller.control("release", self.sid, rid)["result"], "RELEASED")
        self.probe = ("EXITED", "")
        return offer

    def delayed(self):
        entered, resume = threading.Event(), threading.Event()
        self.addCleanup(resume.set)
        orig = self.controller.remote_stream

        @contextmanager
        def blocked(*args):
            with orig(*args) as stream:
                entered.set()
                if not resume.wait(5):
                    raise RuntimeError("fixture timeout")
                yield stream
        self.controller.remote_stream = blocked
        return entered, resume

    def test_negotiation_is_explicit_and_native_only(self):
        request = {"version": mixed.VERSION, "operation": "capabilities", "extensions": cache.EXTENSIONS}
        with self.assertRaisesRegex(mixed.Denied, "EXTENSION_UNSUPPORTED"):
            mixed.command(request, self.controller)
        with runtime.using(self.worker):
            result = mixed.command(request, self.controller)
            self.assertEqual(result["extensions"], cache.EXTENSIONS)
            self.assertEqual(result["limits"]["prepare_timeout_seconds"], 900)
            old = mixed.command({**request, "extensions": [policy.CAPABILITY]}, self.controller)
            self.assertEqual(old["extensions"], [policy.CAPABILITY])
            self.assertNotIn("cache_root", old)
        with self.assertRaises(ValueError):
            mixed.validate({**request, "extensions": [cache.CAPABILITY]})

    def test_async_cold_warm_closure_and_pin_lifecycle(self):
        entered, resume = self.delayed()
        first = self.prepare()
        self.assertEqual(first["result"], "PREPARING")
        self.assertTrue(entered.wait(2))
        self.assertEqual(self.prepare()["result"], "PREPARING")
        self.assertEqual(self.status()["progress"]["files_total"], 2)
        with self.assertRaisesRegex(mixed.Denied, "RESERVATION_ACTIVE"):
            self.prepare(str(uuid4()))
        dispatcher = gaming_ipc.Dispatcher({}, "test")
        dispatcher.arcade_worker = self.worker
        self.assertFalse(dispatcher.begin_reload())
        resume.set()
        result = self.ready()
        self.assertEqual(result["result"], "PREPARED")
        self.worker.thread.join(2)
        self.assertTrue(dispatcher.begin_reload())
        self.assertEqual(result["cache_digest"], self.prepare()["cache_digest"])
        offer = self.finish()
        self.assertEqual(offer["mode"], "DIRECT_CONTENT")
        self.assertEqual(offer["source"], str(self.mount / self.entry["files"][0]["path"]))
        backing = [{"path": item["path"], "backing": item["backing"]} for item in offer["files"]]
        self.assertEqual(cache.cache_digest(offer, backing), result["cache_digest"])
        for item in offer["files"]:
            source = Path(item["backing"]["source"])
            self.assertEqual(source.stat().st_mode & 0o777, 0o444)
            self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), item["backing"]["sha256"])
            self.assertIsNone(item["sha256"])
        self.assertFalse(cache.lease_path(self.root, self.rid).exists())
        self.assertEqual(self.status()["result"], "RELEASED")
        self.assertEqual(len(self.fetches), 2)
        rid2 = str(uuid4())
        self.assertEqual(self.prepare(rid2)["result"], "PREPARING")
        warm = self.ready(rid2)
        self.assertEqual(warm["result"], "PREPARED")
        self.assertEqual(warm["content_digest"], result["content_digest"])
        self.assertNotEqual(warm["cache_digest"], result["cache_digest"])
        self.finish(rid2)
        self.assertEqual(len(self.fetches), 2, "Warm path must not read remote payload")

    def test_cancel_during_blocked_read_and_idempotent_terminal(self):
        entered, resume = self.delayed()
        self.prepare()
        self.assertTrue(entered.wait(2))
        self.assertEqual(self.controller.control("cancel", self.sid, self.rid)["result"], "CANCELLING")
        self.assertEqual(self.status()["result"], "CANCELLING")
        self.assertIsNotNone(q.read_state(self.root, mixed.GAME))
        resume.set()
        result = self.ready()
        self.assertEqual(result["result"], "CANCELLED")
        self.assertEqual(self.prepare(), result)
        self.assertIsNone(q.read_state(self.root, mixed.GAME))
        self.assertFalse(cache.lease_path(self.root, self.rid).exists())
        self.assertFalse(list((self.profile / cache.DIRECTORY / "objects").glob(".arcade-*")))

    def test_stall_is_cancelling_until_worker_returns(self):
        entered, resume = self.delayed()
        self.controller.clock = lambda: self.now
        self.prepare()
        self.assertTrue(entered.wait(2))
        self.now += cache.STALL_TIMEOUT + 1
        self.assertEqual(self.status()["result"], "CANCELLING")
        self.assertIsNotNone(q.read_state(self.root, mixed.GAME))
        resume.set()
        result = self.ready()
        self.assertEqual(result["result"], "FAILED")
        self.assertEqual(result["reason"], "CACHE_PREPARATION_TIMEOUT")

    def test_enospc_is_terminal_after_cleanup(self):
        with patch.object(cache.Cache, "space", side_effect=cache.CacheError("CACHE_ENOSPC")):
            self.prepare()
            result = self.ready()
        self.assertEqual(result["result"], "FAILED")
        self.assertEqual(result["reason"], "CACHE_ENOSPC")
        self.assertEqual(self.prepare(), result)
        self.assertFalse(cache.lease_path(self.root, self.rid).exists())

    def test_remote_mutation_blocks_offer(self):
        entered, resume = self.delayed()
        self.prepare()
        self.assertTrue(entered.wait(2))
        primary = self.mount / self.entry["files"][0]["path"]
        primary.write_bytes(b"changed" * 1000)
        resume.set()
        result = self.ready()
        self.assertEqual(result["result"], "FAILED")
        self.assertEqual(result["reason"], "MOUNT_CHANGED")
        self.assertFalse(cache.lease_path(self.root, self.rid).exists())

    def test_corruption_after_prepare_blocks_handoff(self):
        self.prepare()
        self.assertEqual(self.ready()["result"], "PREPARED")
        state = q.read_state(self.root, mixed.GAME)
        backing, _ = cache.load_lease(self.root, state)
        path = Path(backing[0]["backing"]["source"])
        path.chmod(0o644)
        path.write_bytes(b"x" * self.entry["files"][0]["bytes"])
        path.chmod(0o444)
        with self.assertRaisesRegex(mixed.Denied, "CACHE_INTEGRITY_FAILED"):
            self.controller.control("handoff", self.sid, self.rid)
        self.assertEqual(self.controller.control("cancel", self.sid, self.rid)["result"], "CANCELLED")
        rid2 = str(uuid4())
        self.prepare(rid2)
        self.assertEqual(self.ready(rid2)["result"], "PREPARED")
        self.finish(rid2)
        self.assertEqual(self.fetches.count("clone.zip"), 2)

    def test_size_limit_before_offered(self):
        with patch.object(gaming_ipc, "MAX_CONTROL", 100):
            self.prepare()
            result = self.ready()
        self.assertEqual(result["result"], "FAILED")
        self.assertEqual(result["reason"], "RESPONSE_LIMIT")
        self.assertFalse(cache.lease_path(self.root, self.rid).exists())

    def test_restart_same_boot_cancel_removes_incomplete_stage(self):
        state = runtime.initial({**self.request(), "boot": self.boot, "session": self.sid}, self.now)
        q.write_state(self.root, mixed.GAME, state)
        local = cache.Cache(self.profile)
        path = local.objects / (cache.staging_prefix(self.boot, self.rid) + "incomplete")
        path.write_bytes(b"partial")
        path.chmod(0o600)
        self.assertEqual(self.controller.control("cancel", self.sid, self.rid)["result"], "CANCELLED")
        self.assertFalse(path.exists())

    def test_historical_old_staging_is_inert_and_reclaimed_by_prepare(self):
        local = cache.Cache(self.profile)
        path = local.objects / (cache.staging_prefix(str(uuid4()), self.rid) + "incomplete")
        path.write_bytes(b"partial")
        path.chmod(0o600)
        cache.historical_clear(self.controller)
        self.assertTrue(path.exists(), "Historical absence proof is read-only")
        self.prepare()
        self.assertEqual(self.ready()["result"], "PREPARED")
        self.assertFalse(path.exists())
        with self.assertRaisesRegex(cache.CacheError, "TECHNICAL_RESOURCES_UNVERIFIED"):
            cache.historical_clear(self.controller)
        self.finish()
        cache.historical_clear(self.controller)

    def test_chd_and_technical_bios_remain_remote(self):
        bios = self.resource("bios/neogeo.zip", "bios", b"bios-fixture")
        bios["sha256"] = hashlib.sha256(b"bios-fixture").hexdigest()
        chd = self.resource("roms/mame/clone/disk.chd", "chd", b"chd-fixture")
        self.entry["files"].extend([bios, chd])
        policy.validate_entry(self.game, self.entry)
        self.prepare()
        self.assertEqual(self.ready()["result"], "PREPARED")
        offer = self.finish()
        self.assertEqual(self.fetches, ["clone.zip", "parent.zip"])
        self.assertEqual(offer["files"][2], {**bios, "strategy": "LOCAL_TECHNICAL"})
        self.assertEqual(offer["files"][3], {**chd, "strategy": "REMOTE_READ"})

    def test_revised_primary_reloads_but_parent_stays_cached(self):
        self.prepare()
        self.assertEqual(self.ready()["result"], "PREPARED")
        first = self.finish()
        primary = self.resource("roms/mame/clone.zip", "primary", b"new-fixture" * 1000)
        self.entry["files"][0] = primary
        self.doc["index"]["games"][self.game]["resource_revision"] = primary["revision"]
        self.marker = {"revision": 2, "digest": "b" * 64}
        self.sid = str(uuid4())
        q.write_state(self.root, mixed.VIEW, {"boot": self.boot, "session": self.sid,
                     "generation": self.generation, "extended": cache.PIN_MODE, "policy": self.marker,
                     "expires_at": self.now + 3600})
        second_rid = str(uuid4())
        self.prepare(second_rid)
        self.assertEqual(self.ready(second_rid)["result"], "PREPARED")
        second = self.finish(second_rid)
        self.assertNotEqual(first["files"][0]["backing"]["sha256"], second["files"][0]["backing"]["sha256"])
        self.assertEqual(first["files"][1]["backing"]["sha256"], second["files"][1]["backing"]["sha256"])
        self.assertEqual(self.fetches, ["clone.zip", "parent.zip", "clone.zip"])

    def test_no_stall_false_positive_during_verification_or_publication(self):
        # Exact threshold assertions need a deterministic representable clock.
        self.now = 1000.0
        state = runtime.initial({**self.request(), "boot": self.boot, "session": self.sid}, self.now)
        self.controller.clock = lambda: self.now + 121
        for phase in ("VALIDATING", "CHECKING_CACHE", "VERIFYING", "COMMITTING"):
            state["progress"]["phase"] = phase
            self.assertFalse(runtime.timed_out(self.controller, state), phase)
        state["progress"]["phase"] = "FETCHING"
        self.assertTrue(runtime.timed_out(self.controller, state))
        state["progress"]["phase"] = "VERIFYING"
        self.controller.clock = lambda: self.now + 900
        self.assertTrue(runtime.timed_out(self.controller, state))

    def test_eviction_never_discards_protected_objects(self):
        local = cache.Cache(self.profile, reserve=50)
        keep, drop = "a" * 64, "b" * 64
        for name in (keep, drop):
            path = local.objects / name
            path.write_bytes(b"x" * 100)
            path.chmod(0o444)
        def usage(_):
            return shutil._ntuple_diskusage(1000, 900, 0 if (local.objects / drop).exists() else 100)
        with patch.object(cache.shutil, "disk_usage", side_effect=usage):
            local.space(10, {keep})
            self.assertTrue((local.objects / keep).exists())
            self.assertFalse((local.objects / drop).exists())
            with self.assertRaisesRegex(cache.CacheError, "CACHE_ENOSPC"):
                local.space(1000, {keep})
        self.assertTrue((local.objects / keep).exists())

    def test_negotiated_non_arcade_retains_exact_direct_shape(self):
        relative = "roms/gba/cart.gba"
        item = self.resource(relative, "primary", b"cart")
        gid = nav.game_id(relative)
        self.doc["index"]["games"][gid] = {"platform": "gba", "format": "gba",
                                             "resource_revision": item["revision"]}
        self.doc["resolver"]["paths"][gid] = relative
        with runtime.using(self.worker):
            result = self.controller.prepare(self.sid, {**self.request(), "system": "gba", "game": gid})
        self.assertEqual(result["result"], "PREPARED")
        self.assertNotIn("cache_digest", result)
        self.assertEqual(self.controller.control("handoff", self.sid, self.rid)["source"],
                         str(self.mount / relative))
        self.assertFalse((self.profile / cache.DIRECTORY).exists())

    def test_dispatcher_envelope_uses_worker_and_negotiated_pin(self):
        from lib import gaming
        bootfile = self.root / "boot-test"
        bootfile.write_text(self.boot)
        dispatcher = gaming_ipc.native_dispatcher("2.3.43")
        self.addCleanup(dispatcher.arcade_worker.close)
        def dispatch(protocol, request, negotiated=True):
            obj = {"transport": gaming_ipc.VERSION, "id": "test", "protocol": protocol, "request": request}
            response, _ = dispatcher.handle(obj, negotiated)
            return response["response"]
        with patch.object(gaming, "BOOT", bootfile), patch.object(mixed, "configured", return_value=self.controller):
            self.assertEqual(dispatch("transport/1", {"operation": "capabilities"}, False)["result"], "OK")
            result = dispatch(mixed.VERSION, {"version": mixed.VERSION, "operation": "capabilities",
                                              "extensions": cache.EXTENSIONS})
            self.assertEqual(result["extensions"], cache.EXTENSIONS)
            result = dispatch(mixed.VERSION, {"version": mixed.VERSION, "operation": "prepare",
                                              "boot": self.boot, "session": self.sid, **self.request()})
            self.assertEqual(result["result"], "PREPARING")
            self.assertEqual(self.ready()["result"], "PREPARED")
            self.finish()

    def test_full_historical_proof_ignores_only_inert_objects(self):
        from lib import gaming, gaming_local_pilot, gaming_historical_recovery as historical
        self.prepare()
        self.assertEqual(self.ready()["result"], "PREPARED")
        self.finish()
        (self.root / mixed.VIEW).unlink()
        bootfile = self.root / "boot-test"
        bootfile.write_text(self.boot)
        self.controller.projector = SimpleNamespace(absent=lambda _: True)
        request = {"historical_boot": str(uuid4()), "session": self.sid, "reservation": self.rid}
        with patch.object(gaming, "BOOT", bootfile), patch.object(gaming_local_pilot, "PROFILE", self.profile / "absent"):
            response = historical.reconcile(self.controller, request)
            self.assertEqual(response["result"], "RECOVERED")
            self.assertEqual(set(response["resources"].values()), {"ABSENT"})
            lease = cache.lease_path(self.root, self.rid)
            lease.write_bytes(b"residual")
            with self.assertRaisesRegex(mixed.Denied, "TECHNICAL_RESOURCES_UNVERIFIED"):
                historical.reconcile(self.controller, request)
            self.assertTrue(lease.exists())
        self.assertEqual(len(list((self.profile / cache.DIRECTORY / "objects").iterdir())), 2)

    def test_open_view_echo_and_session_cannot_switch_extension(self):
        row = self.doc["index"]["games"][self.game]
        row.update(title="Fixture", description="", images={})
        self.controller.storage = lambda: {}
        request = {"version": mixed.VERSION, "operation": "open", "boot": self.boot,
                   "session": self.sid, "extensions": cache.EXTENSIONS}
        with runtime.using(self.worker):
            opened = mixed.command(request, self.controller)
            viewed = mixed.command({**request, "operation": "view"}, self.controller)
        self.assertEqual(opened["extensions"], cache.EXTENSIONS)
        self.assertEqual(opened["digest"], viewed["digest"])
        self.assertFalse("backing" in opened["platforms"]["mame"][self.game])
        with self.assertRaisesRegex(mixed.Denied, "CATALOG_PIN_CHANGED"):
            mixed.command({**request, "extensions": [policy.CAPABILITY]}, self.controller)

    def test_reconcile_lost_handoff_retires_lease_not_objects(self):
        self.prepare()
        self.assertEqual(self.ready()["result"], "PREPARED")
        self.controller.control("handoff", self.sid, self.rid)
        self.assertTrue(cache.lease_path(self.root, self.rid).exists())
        result = self.controller.control("reconcile", self.sid, self.rid)
        self.assertEqual(result["result"], "RELEASED")
        self.assertFalse(cache.lease_path(self.root, self.rid).exists())
        self.assertEqual(len(list((self.profile / cache.DIRECTORY / "objects").iterdir())), 2)


if __name__ == "__main__":
    unittest.main()
