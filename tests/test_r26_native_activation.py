"""Atomic native navigation activation; no physical mounts or production key."""
import os
from unittest.mock import patch, Mock
import unittest

from lib import gaming_catalog as c, gaming_navigation as nav, native_port_manifest as native
from lib import gaming_native_navigation as nn, gaming_native_catalog as nc
from lib import gaming_direct_policy as policy, gaming_remote_direct as direct
from lib import gaming_download_manifest as downloads, gaming_inventory_export as inventory
from lib import gaming_mixed as mixed
from gaming_ubuntu_stage import GitBaseline
import test_r26_native_navigation as fixture


@unittest.skipUnless(os.environ.get("NATIVE_INVENTORY"), "accredited inventory required")
class NativeActivation(unittest.TestCase):
    setUp = fixture.NativeNavigation.setUp
    git = fixture.NativeNavigation.git
    prepare_library = fixture.NativeNavigation.prepare_library
    load = fixture.NativeNavigation.load
    scan = fixture.NativeNavigation.scan
    init = fixture.NativeNavigation.init
    candidate = fixture.NativeNavigation.candidate

    def setup_views(self):
        self.init()
        self.report = self.candidate()
        self.new = GitBaseline(self.repo, self.report["commit"])
        self.g6 = self.report["navigation"]
        self.profile = self.root / "profile"
        self.profile.mkdir(mode=0o700)
        authority = patch.object(nav, "navigation_key", return_value=self.public)
        authority.start()
        self.addCleanup(authority.stop)
        self.store = nav.Store(self.profile)
        self.assertEqual(self.store.sync(self.base), "ACTIVATED")
        self.before_view = self.store.read()

    def test_signed_atomic_activation_missing_or_forged_sidecar(self):
        self.setup_views()
        real_read = self.new.read
        target = nc.object_path(self.g6)
        for bad in (None, b"{}", self.base.read(nc.object_path(self.before_view["manifest"]), nc.LIMIT)):
            with patch.object(self.new, "read", side_effect=lambda p,n: bad if p==target else real_read(p,n)):
                with self.assertRaises((ValueError, KeyError, TypeError)):
                    self.store.sync(self.new)
            self.assertEqual(self.store.read(), self.before_view)
            self.assertEqual(self.store.revision_floor(), self.before_view["manifest"])
        self.assertEqual(self.store.sync(self.new), "ACTIVATED")
        active = self.store.read()
        self.assertEqual(active["manifest"], self.g6)
        self.assertEqual(active["index"]["games"][self.gid], self.before_view["index"]["games"][self.gid])
        self.assertNotIn(self.report["game"], active["resolver"]["paths"])
        self.assertEqual(nc.read_cached(self.store), real_read(target, nc.LIMIT))
        # Neither the old detached cache nor a network failure can replace the embedded object.
        (self.store.directory / nc.CACHE).write_bytes(b"{}")
        self.assertEqual(nc.read_cached(self.store), real_read(target, nc.LIMIT))
        with patch.object(self.new, "read", side_effect=AssertionError("unexpected network read")):
            self.assertEqual(nc.sync(self.store, self.new), "VERIFIED")
        self.assertEqual(self.store.sync(self.new), "UNCHANGED")
        with self.assertRaises(ValueError):
            self.store.sync(self.base)

    def test_r32_native_warm_ipc_does_not_reverify_index(self):
        self.setup_views()
        self.store.sync(self.new)
        from lib import gaming_snapshot_cache
        key = self.store.directory / "navigation-public.pem"
        key.write_bytes(self.public)
        key.chmod(0o600)
        with patch.object(nav, "PROFILE", self.profile), gaming_snapshot_cache.using(gaming_snapshot_cache.SnapshotCache()):
            active = self.store.read()
            request = {"operation": "manifest", "generation": active["manifest"]["generation"]}
            with patch.object(nn, "verify_parts", side_effect=AssertionError("warm authentication")):
                self.assertEqual(nc.handle_request(request)["catalog"], active["native"])
                self.assertEqual(nc.authenticated_embedded(active), native.canonical(active["native"]))
                self.assertEqual(nav.handle_request({"operation": "status"})["native_revision"],
                                 active["native"]["body"]["port"]["revision"])

    def test_recover_after_floor_commit_and_reject_corruption(self):
        self.setup_views()
        self.assertEqual(self.store.sync(self.new), "ACTIVATED")
        active = self.store.read()
        pending = self.store.directory / "view-pending.json"
        # Model interruption after durable floor and before atomic rename.
        self.store.path.write_bytes(c.encode(self.before_view))
        from lib.rclone_two_mount_journal import _replace_private
        _replace_private(pending, c.encode(active))
        self.assertTrue(self.store.recover_activation())
        self.assertEqual(self.store.read(), active)
        bad = dict(active, native={"body": {}, "signature": ""})
        _replace_private(pending, c.encode(bad))
        with self.assertRaises(ValueError):
            self.store.recover_activation()
        self.assertEqual(c.decode(self.store.path.read_bytes()), active)
        pending.unlink()
        self.assertEqual(self.store.read(), active)

    def test_old_rom_consumers_hide_native_and_cannot_launch(self):
        self.setup_views()
        self.store.sync(self.new)
        doc = self.store.read()
        gid = self.report["game"]
        mapped = inventory.build_mapping(doc)
        self.assertEqual(list(mapped["games"]), ["roms/gba/A.gba"])
        self.assertIsNone(policy.selection(doc, gid, None))
        with self.assertRaisesRegex(ValueError, "GAME_UNKNOWN"):
            downloads.closure(doc, gid, None)
        worker = object.__new__(direct.Direct)
        worker.root = self.root / "runtime"
        worker.root.mkdir(mode=0o700)
        worker.profile = self.profile
        worker.boot = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
        session = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
        worker.interface = Mock()
        worker.policy = Mock(return_value=None)
        worker.storage = Mock(return_value="UNVERIFIED")
        worker.clock = Mock(return_value=100.0)
        with patch.object(direct, "document", return_value=doc):
            view = worker.view(session, create=True, extended=policy.CAPABILITY)
            self.assertIn(self.gid, view["platforms"]["gba"])
            self.assertNotIn("ports", view["platforms"])
            from lib.gaming_native_runtime import NativeOwner
            candidate = NativeOwner(worker, document=lambda:doc).view_candidate(session)
            self.assertEqual(candidate["platforms"]["gba"],view["platforms"]["gba"])
            self.assertEqual(candidate["platforms"]["ports"][gid]["format"],"native")
            self.assertEqual(candidate["platforms"]["ports"][gid]["availability"],"UNVERIFIED")
            self.assertNotEqual(candidate["digest"],view["digest"])
            self.assertNotIn("ports",worker.view(session,extended=policy.CAPABILITY)["platforms"])
            request = {"library":nav.LIBRARY, "generation":self.g6["generation"], "system":"ports", "game":gid}
            with self.assertRaises(mixed.Denied):
                worker.row(request, doc, entry={"not":"authority"})
        # The old producer is fenced even when a new native view is cached.
        with self.assertRaisesRegex(nav.Deferred, "native_publication"):
            self.store.publish(self.new, self.scan())
        self.assertEqual(self.store.read(), doc)

    def test_native_row_cannot_exist_without_signed_envelope(self):
        self.setup_views()
        m, idx, resolver, _, _ = nn.verify(self.new, self.public)
        binding = c.decode(self.new.read(nav.binding_path(m), 4096))
        with self.assertRaisesRegex(ValueError, "NATIVE_CATALOG_REQUIRED"):
            self.store.activate(m, idx, resolver, binding)
        self.assertEqual(self.store.read(), self.before_view)
        self.assertEqual(self.store.revision_floor(), self.before_view["manifest"])

    def test_signed_but_mismatched_native_row_and_rom_path_rejected(self):
        self.setup_views()
        m, idx, resolver, port, _ = nn.verify(self.new, self.public)
        gid = self.report["game"]
        for error in ("wrong_identity", "fake_rom_path", "wrong_revision"):
            games = dict(idx["games"])
            paths = dict(resolver["paths"])
            if error == "wrong_identity":
                games["gc-"+"0"*32] = games.pop(gid)
            elif error == "fake_rom_path":
                paths[gid] = "ports_scripts/fake.sh"
            else:
                games[gid] = dict(games[gid], resource_revision="0"*64)
            modified = dict(idx, games=games)
            raw = c.encode(modified)
            candidate = dict(m, generation=c.digest(raw), bytes=len(raw))
            resolved = nav.resolver_object(candidate, paths)
            signature = nav.sign_binding(candidate, resolved, self.private.parent, public_key=self.public)
            envelope = c.decode(nc.sign(candidate, port, self.private, self.public))
            with self.assertRaises(ValueError):
                self.store.activate(candidate, modified, resolved, signature, native=envelope)
            self.assertEqual(self.store.read(), self.before_view)
            self.assertEqual(self.store.revision_floor(), self.before_view["manifest"])

    def test_runtime_hold_is_explicit(self):
        result = mixed.handle_request({"version":"gaming-mixed/1",
            "operation":"capabilities","extensions":["native-tree/1"]})
        self.assertEqual(result, {"version":"gaming-mixed/1", "result":"BLOCKED",
                                  "reason":"NATIVE_CAPABILITY_UNAVAILABLE"})

    def test_offline_probe_uses_temporary_profile_without_real_devices(self):
        import gaming_native_activation_probe as probe
        # The real probe pins the full count and exact candidate. The fixture
        # contains one ordinary game; exercise the same logic with test pins.
        self.setup_views()
        original_profile = nav.PROFILE
        with patch.object(probe, "PARENT", self.base.ref), \
             patch.object(probe, "CANDIDATE", self.new.ref), \
             patch.object(probe, "GENERATION", self.g6["generation"]), \
             patch.object(probe, "ORDINARY_COUNT", 1):
            result = probe.probe(self.repo, self.public)
        self.assertEqual(result["games"], 2)
        self.assertEqual(result["media_sync"], "NOT_RUN")
        self.assertEqual(nav.PROFILE, original_profile)

    def test_candidate_framed_socket_negotiation_and_shared_pin(self):
        import socket
        import struct
        import threading
        import time
        from uuid import uuid4
        from lib import gaming_ipc as ipc, quiesce as q
        from lib import gaming_native_protocol as protocol, gaming_native_runtime as runtime
        from lib import gaming_native_provider as provider
        from lib.gaming_arcade_runtime import Worker

        self.setup_views()
        self.store.sync(self.new)
        doc = self.store.read()
        selected = runtime.tree.Selection(nc.embedded(doc, self.public), doc["manifest"], self.public)
        owner = object.__new__(direct.Direct)
        owner.root = self.root / "runtime"
        owner.root.mkdir(mode=0o700)
        owner.profile = self.profile
        owner.source = None
        owner.boot, session, rid = [str(uuid4()) for _ in range(3)]
        owner.interface = Mock(return_value={"kodi_invocation": "old"})
        owner.clock = time.monotonic
        owner.policy = Mock(return_value=None)
        owner.storage = Mock(return_value="UNVERIFIED")
        owner.can_project = Mock(return_value=True)
        owner.online = lambda _: {"route": "AVAILABLE"}
        owner.receipts = lambda: [{"id": 1}, {"id": 2}]
        owner.probe = Mock(return_value=("EXITED", ""))
        owner.projector = Mock()
        owner.projector.absent.return_value = True
        entered, unblock = threading.Event(), threading.Event()

        def start(_):
            entered.set()
            if not unblock.wait(5):
                raise ValueError("fixture timeout")

        owner.projector.start.side_effect = start
        dispatcher = ipc.native_dispatcher("candidate")
        worker = dispatcher.arcade_worker
        self.addCleanup(worker.close)
        self.addCleanup(unblock.set)
        proof = {"root": "/projection", "mount_id": 42, "integrity": "FILE_SHA256"}
        controller = runtime.NativeOwner(owner, document=lambda: doc, worker=worker,
                                         require_native_view=True, mount_descriptor=lambda *_: proof,
                                         attach_proof=lambda *_: {"pid": 11, "namespace": "fixture"})
        owner.native_candidate = Mock(return_value=controller)
        client, server = socket.socketpair()

        def serve():
            with server:
                ipc.connection(server, dispatcher, lambda: False, authenticate=lambda _: True)

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(client.close)

        def exchange(req, domain=mixed.VERSION):
            obj = {"transport": ipc.VERSION, "id": uuid4().hex, "protocol": domain, "request": req}
            ipc.send(client, ipc.encode(obj))
            size, = struct.unpack("!I", ipc._read_exact(client, 4, time.monotonic()+5))
            response = ipc.decode(ipc._read_exact(client, size, time.monotonic()+5))
            self.assertIn("response", response, response)
            return response["response"]

        base = {"version": mixed.VERSION, "extensions": [protocol.EXTENSION]}
        view_req = dict(base, operation="view", boot=owner.boot, session=session)
        prepare = dict(view_req, operation="prepare", reservation=rid, library=nav.LIBRARY,
                       generation=self.g6["generation"], system="ports", game=self.report["game"],
                       native=selected.identity)
        boot_file = self.root / "boot-id"
        boot_file.write_text(owner.boot)
        with patch.object(direct, "document", return_value=doc), \
             patch.object(q, "ROOT", owner.root), \
             patch.object(provider, "enabled", return_value=True) as enabled, \
             patch.object(provider.gaming, "BOOT", boot_file), \
             patch.object(mixed, "configured", return_value=owner), \
             patch.object(mixed.projection, "SYSTEMD_RUN", __file__), \
             patch.object(direct.Direct, "__new__", return_value=owner), \
             patch.object(direct.Direct, "__init__", return_value=None), \
             patch.object(q, "download_launch_ready", return_value=True):
            exchange({"operation": "capabilities"}, "transport/1")
            cap = exchange(dict(base, operation="capabilities"))
            self.assertEqual(cap["native_limits"]["cache_bytes"], 512*1024*1024)
            self.assertIsNone(q.read_state(owner.root, mixed.VIEW))
            self.assertEqual(mixed.handle_request(dict(base, operation="capabilities"))["reason"],
                             "NATIVE_CAPABILITY_UNAVAILABLE")
            ordinary = dict(view_req, operation="open", extensions=["direct-content/1"])
            legacy = exchange(ordinary)
            self.assertNotIn("ports", legacy["platforms"])
            self.assertEqual(exchange(prepare)["reason"], "NATIVE_SELECTION_UNVERIFIED")
            native_view = exchange(view_req)
            self.assertEqual(native_view["platforms"]["ports"][self.report["game"]]["format"], "native")
            self.assertEqual(exchange(view_req), native_view)
            self.assertEqual(exchange(ordinary), legacy)
            self.assertEqual(q.read_state(owner.root, mixed.VIEW)["native_selection"], selected.identity)
            self.assertEqual(exchange(dict(prepare, boot=str(uuid4())))["reason"], "BOOT_MISMATCH")
            self.assertEqual(exchange(prepare)["result"], "PREPARING")
            self.assertTrue(entered.wait(2))
            self.assertEqual(exchange(dict(prepare, operation="status"))["result"], "PREPARING")
            wrong = dict(prepare, native=dict(selected.identity, manifest_digest="0"*64))
            denied = exchange(dict(wrong, operation="status"))
            self.assertEqual(denied["reason"], "NATIVE_SELECTION_UNVERIFIED")
            self.assertEqual(denied["native"], wrong["native"])
            unblock.set()
            deadline = time.monotonic()+5
            while time.monotonic() < deadline:
                status = exchange(dict(prepare, operation="status"))
                if status["result"] == "PREPARED":
                    break
                time.sleep(.02)
            self.assertEqual(status["result"], "PREPARED")
            state = q.read_state(owner.root, mixed.GAME)
            pin = q.read_state(owner.root, mixed.VIEW)
            runtime.guard(owner, state)
            q.write_state(owner.root, mixed.VIEW, dict(pin, native_selection=wrong["native"]))
            try:
                with self.assertRaisesRegex(mixed.Denied, "NATIVE_SELECTION_UNVERIFIED"):
                    runtime.guard(owner, state)
            finally:
                q.write_state(owner.root, mixed.VIEW, pin)
            self.assertEqual(exchange(dict(prepare, operation="handoff"))["result"], "OFFERED")
            owner.probe.return_value = ("RUNNING", uuid4().hex)
            self.assertEqual(exchange(dict(prepare, operation="attach"))["result"], "RUNNING")
            owner.probe.return_value = ("EXITED", owner.probe.return_value[1])
            enabled.return_value = False
            self.assertEqual(exchange(dict(base, operation="capabilities"))["reason"], "NATIVE_CAPABILITY_UNAVAILABLE")
            terminal = exchange(dict(prepare, operation="release"))
            self.assertEqual(terminal["result"], "RELEASED")
            self.assertEqual(exchange(dict(prepare, operation="release")), terminal)
            self.assertIsNone(q.read_state(owner.root, mixed.GAME))
