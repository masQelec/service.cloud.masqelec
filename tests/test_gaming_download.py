"""R30-B: synthetic payloads only; no real ROM, mount, USB or network."""
import base64
from contextlib import contextmanager
import os
from pathlib import Path
import socket
import struct
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from lib import gaming_catalog as c, gaming_direct_policy as policy
from lib import gaming_download as d, gaming_download_manifest as m, gaming_ipc as ipc
from lib import gaming_navigation as nav
from lib.gaming_ranges import open_resource
from lib.gaming_resources import Resource

PATH = "roms/gba/Fixture.gba"
OTHER = "roms/mame/fixture.zip"


class Source:
    """Synchronous regular-file reader for tests; real payload bytes are synthetic."""
    def __init__(self, root):
        self.root = root
        self.calls = 0
        self.quiet = True
        self.block = None
        self.entered = threading.Event()
        self.corrupt = False

    def identity(self, path):
        st = (self.root / path).stat()
        return [st.st_dev, st.st_ino, st.st_size, st.st_ctime_ns, st.st_mtime_ns]

    @contextmanager
    def open(self, path, identity):
        with (self.root / path).open("rb") as stream:
            yield stream

    def idle(self):
        return self.quiet

    def read(self, item, offset, count):
        self.calls += 1
        self.entered.set()
        if self.block:
            if not self.block.wait(5):
                raise TimeoutError
        fd = open_resource(self.root, Resource(item["path"], item["bytes"], item["sha256"]))
        try:
            raw = os.pread(fd, count, offset)
        finally:
            os.close(fd)
        return b"x" * len(raw) if self.corrupt else raw


class DownloadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.keys = tempfile.TemporaryDirectory()
        key = Path(cls.keys.name) / "key.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "Ed25519", "-out", str(key)], check=True)
        cls.private = key.read_bytes()
        cls.public = subprocess.check_output(["openssl", "pkey", "-in", str(key), "-pubout"])

    @classmethod
    def tearDownClass(cls):
        cls.keys.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = Source(self.root)
        self.game = nav.game_id(PATH)
        self.data = b"a" * m.CHUNK + b"last block"
        self.write(PATH, self.data)
        self.revision = policy.revision(PATH, self.source.identity(PATH))
        self.doc = {"index": nav.index([PATH], versions={PATH: self.revision}),
                    "resolver": {"paths": {self.game: PATH}}, "binding": {}}
        self.rules = None
        self.normal = True
        directory = self.root / "manifests"
        directory.mkdir(mode=0o700)
        self.store = m.Store(directory, self.select, lambda: self.public)
        self.manifest = m.sign(m.build(self.game, self.select(self.game), self.source),
                               self.private, self.public)
        self.store.put(self.manifest)
        self.ledger = d.Ledger(self.root / "state")
        self.addCleanup(lambda: self.ledger.close())
        self.controller = d.Controller(self.ledger, self.store, self.source, lambda: self.normal)
        self.reqid = "a" * 32

    def select(self, game):
        return m.closure(self.doc, game, self.rules)

    def write(self, path, data):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)

    def call(self, operation, **kwargs):
        return self.controller.handle_request({"operation": operation, **kwargs})

    def start(self, reqid=None, **kw):
        req = {"request_id": reqid or self.reqid, "game_id": self.game,
               "resource_revision": self.revision, "manifest_digest": self.manifest.digest}
        req.update(kw)
        return self.call("start", **req)

    def read(self, sid, epoch=1, offset=0, count=m.CHUNK, **kw):
        args = {"transfer_id": sid, "epoch": epoch, "resource_id": m.resource_id(PATH),
                "offset": offset, "count": count}
        args.update(kw)
        return self.call("read", **args)

    def restart(self):
        self.ledger.close()
        self.ledger = d.Ledger(self.root / "state")
        self.controller = d.Controller(self.ledger, self.store, self.source, lambda: self.normal)

    def test_signed_manifest_full_and_exact_blocks(self):
        verified = m.authenticate(self.manifest.raw, self.public)
        entry = verified.body["resources"][0]
        self.assertEqual(entry["sha256"], c.digest(self.data))
        self.assertEqual(entry["range_integrity"]["digests"], [c.digest(self.data[:m.CHUNK]), c.digest(self.data[m.CHUNK:])])
        self.assertEqual(verified.body["total_bytes"], len(self.data))
        def page(offset, digest):
            return self.call("manifest", game_id=self.game, resource_revision=self.revision,
                             offset=offset, manifest_digest=digest)
        result = page(0, None)
        self.assertEqual(base64.b64decode(result["data"]), verified.raw)
        self.assertEqual(result["manifest_digest"], verified.digest)
        self.assertEqual(page(m.PAGE, None)["reason"], "INVALID_REQUEST")
        self.assertEqual(page(m.PAGE, verified.digest)["reason"], "INVALID_OFFSET")

    def test_manifest_signature_tamper_and_path_rejection(self):
        envelope = c.decode(self.manifest.raw)
        envelope["body"]["resources"][0]["sha256"] = "0"*64
        with self.assertRaises(ValueError):
            m.authenticate(c.encode(envelope), self.public)
        envelope["body"]["resources"][0]["path"] = "roms/gba/../escape.gba"
        with self.assertRaises(ValueError):
            m.validate(envelope["body"])
        with self.assertRaises(ValueError):
            m.authenticate(b" " + self.manifest.raw, self.public)

    def test_changed_revision_blocks_start_and_read(self):
        sid = self.start()["transfer_id"]
        self.doc["index"]["games"][self.game]["resource_revision"] = "e"*64
        self.assertEqual(self.read(sid)["reason"], "CONTENT_CHANGED")
        self.assertEqual(self.source.calls, 0)
        self.assertEqual(self.call("cancel", transfer_id=sid)["state"], "CANCELLED")
        self.assertEqual(self.start("b"*32)["reason"], "CONTENT_CHANGED")

    def test_idempotent_start_replay_range_and_complete(self):
        started = self.start()
        self.assertEqual(started["state"], "RUNNING")
        sid = started["transfer_id"]
        self.assertEqual(self.start()["transfer_id"], sid)
        self.assertEqual(self.start("b"*32)["reason"], "TRANSFER_ACTIVE")
        self.assertEqual(self.start(manifest_digest="f"*64)["reason"], "REQUEST_CONFLICT")
        for _ in range(2):
            block = self.read(sid)
            self.assertEqual(base64.b64decode(block["data"]), self.data[:m.CHUNK])
        self.assertEqual(self.call("status", transfer_id=sid)["verified_source_bytes"], m.CHUNK)
        self.assertEqual(self.call("complete", transfer_id=sid, manifest_digest=self.manifest.digest,
                                   verified=True)["reason"], "TRANSFER_INCOMPLETE")
        final = self.read(sid, offset=m.CHUNK, count=len(self.data)-m.CHUNK)
        self.assertEqual(base64.b64decode(final["data"]), b"last block")
        for _ in range(2):
            done = self.call("complete", transfer_id=sid, manifest_digest=self.manifest.digest, verified=True)
            self.assertEqual(done["state"], "COMPLETED")
        self.assertEqual(self.start()["state"], "COMPLETED")
        self.assertEqual(self.start("b"*32)["state"], "RUNNING")

    def test_no_arbitrary_path_or_invalid_range(self):
        sid = self.start()["transfer_id"]
        self.assertEqual(self.read(sid, offset=1)["reason"], "INVALID_REQUEST")
        self.assertEqual(self.read(sid, count=1)["reason"], "INVALID_RANGE")
        self.assertEqual(self.read(sid, resource_id="r-"+"f"*32)["reason"], "RESOURCE_UNKNOWN")
        self.assertEqual(self.read(sid, path="/etc/passwd")["reason"], "INVALID_REQUEST")
        self.assertEqual(self.source.calls, 0)

    def test_pause_fences_and_resume_idempotent(self):
        sid = self.start()["transfer_id"]
        paused = self.call("pause", transfer_id=sid)
        self.assertEqual(paused["state"], "PAUSED")
        self.assertTrue(paused["source_quiescent"])
        self.assertEqual(self.read(sid)["reason"], "TRANSFER_NOT_RUNNING")
        resumed = self.call("resume", transfer_id=sid, epoch=self.ledger.get(sid)["epoch"])
        self.assertEqual(resumed["state"], "RUNNING")
        self.assertEqual(self.call("resume", transfer_id=sid, epoch=paused["epoch"])["epoch"], resumed["epoch"])
        self.assertEqual(self.read(sid)["reason"], "STALE_EPOCH")
        self.assertEqual(self.read(sid, epoch=resumed["epoch"])["result"], "OK")

    def test_pause_does_not_claim_rclone_quiet_without_proof(self):
        sid = self.start()["transfer_id"]
        self.source.quiet = False
        for op in ("pause", "status", "reconcile"):
            row = self.call(op, transfer_id=sid)
            self.assertEqual(row["state"], "PAUSING")
            self.assertFalse(row["source_quiescent"])
        self.assertEqual(self.call("resume", transfer_id=sid, epoch=self.ledger.get(sid)["epoch"])["reason"], "RECONCILE_REQUIRED")
        self.source.quiet = True
        self.assertEqual(self.call("status", transfer_id=sid)["state"], "PAUSED")

    def test_pause_during_source_read_drops_inflight_payload(self):
        sid = self.start()["transfer_id"]
        event = self.source.block = threading.Event()
        result = []
        thread = threading.Thread(target=lambda: result.append(self.read(sid)))
        thread.start()
        try:
            self.assertTrue(self.source.entered.wait(2))
            self.assertEqual(self.read(sid)["reason"], "BUSY")
            pending = self.call("pause", transfer_id=sid)
            self.assertEqual(pending["state"], "PAUSING")
            self.assertFalse(pending["source_quiescent"])
        finally:
            event.set()
            thread.join(5)
        self.assertEqual(result[0]["reason"], "TRANSFER_INTERRUPTED")
        self.assertEqual(self.call("status", transfer_id=sid)["state"], "PAUSED")

    def test_paused_not_proven_while_frame_sending(self):
        sid = self.start()["transfer_id"]
        with self.controller.delivery():
            self.assertEqual(self.read(sid)["result"], "OK")
            row = self.call("pause", transfer_id=sid)
            self.assertEqual(row["state"], "PAUSING")
            self.assertFalse(row["source_quiescent"])
        self.assertTrue(self.call("status", transfer_id=sid)["source_quiescent"])

    def test_restart_reconcile_explicit_resume_and_persistent_id(self):
        sid = self.start()["transfer_id"]
        self.assertEqual(self.read(sid)["result"], "OK")
        self.restart()
        self.source.quiet = False
        self.assertEqual(self.call("reconcile", transfer_id=sid)["state"], "RECOVERING")
        self.assertEqual(self.read(sid)["reason"], "TRANSFER_NOT_RUNNING")
        self.assertEqual(self.start()["transfer_id"], sid)
        self.source.quiet = True
        self.assertEqual(self.call("reconcile", transfer_id=sid)["state"], "PAUSED")
        resumed = self.call("resume", transfer_id=sid, epoch=self.ledger.get(sid)["epoch"])
        self.assertGreater(resumed["epoch"], 1)
        self.assertEqual(resumed["verified_source_bytes"], m.CHUNK)
        self.assertEqual(self.read(sid, epoch=resumed["epoch"])["result"], "OK")
        self.assertEqual(self.call("status", transfer_id=sid)["verified_source_bytes"], m.CHUNK)

    def test_cancel_reboot_no_second_reservation_until_idle(self):
        sid = self.start()["transfer_id"]
        self.source.quiet = False
        self.assertEqual(self.call("cancel", transfer_id=sid)["state"], "CANCELLING")
        self.restart()
        self.assertEqual(self.call("reconcile", transfer_id=sid)["state"], "CANCELLING")
        self.assertEqual(self.start("b"*32)["reason"], "TRANSFER_ACTIVE")
        self.source.quiet = True
        self.assertEqual(self.call("reconcile", transfer_id=sid)["state"], "CANCELLED")
        self.assertEqual(self.call("cancel", transfer_id=sid)["state"], "CANCELLED")
        self.assertEqual(self.start("b"*32)["state"], "RUNNING")

    def test_corruption_and_symlink_block(self):
        sid = self.start()["transfer_id"]
        self.source.corrupt = True
        self.assertEqual(self.read(sid)["reason"], "INTEGRITY_FAILED")
        self.assertEqual(self.call("status", transfer_id=sid)["state"], "BLOCKED")
        self.assertEqual(self.call("cancel", transfer_id=sid)["state"], "CANCELLED")
        self.source.corrupt = False
        target = self.root / PATH
        target.unlink()
        (self.root / "other").write_bytes(self.data)
        target.symlink_to(self.root / "other")
        other = self.start("b"*32)["transfer_id"]
        self.assertEqual(self.read(other)["reason"], "SOURCE_UNAVAILABLE")

    def test_gaming_admission_blocks_start_resume_and_read(self):
        self.normal = False
        self.assertEqual(self.start()["reason"], "GAMING_ACTIVE")
        self.normal = True
        sid = self.start()["transfer_id"]
        self.normal = False
        self.assertEqual(self.read(sid)["reason"], "GAMING_ACTIVE")
        self.assertEqual(self.call("status", transfer_id=sid)["state"], "PAUSED")
        self.assertEqual(self.call("resume", transfer_id=sid, epoch=self.ledger.get(sid)["epoch"])["reason"], "GAMING_ACTIVE")
        self.assertEqual(self.source.calls, 0)

    def test_two_owners_refused(self):
        with self.assertRaises(BlockingIOError):
            d.Ledger(self.root / "state")

    def test_signed_arcade_parent_and_bios_exact_closure(self):
        gid = nav.game_id(OTHER)
        files = []
        for path, kind, payload in [(OTHER, "primary", b"rom"), ("roms/mame/parent.zip", "parent", b"parent"),
                                     ("bios/bios.zip", "bios", b"bios")]:
            self.write(path, payload)
            files.append({"path": path, "kind": kind, "bytes": len(payload),
                          "revision": policy.revision(path, self.source.identity(path)),
                          "sha256": c.digest(payload) if kind == "bios" else None})
        self.doc = {"index": nav.index([OTHER], versions={OTHER: files[0]["revision"]}),
                    "resolver": {"paths": {gid: OTHER}}, "binding": {}}
        with self.assertRaisesRegex(ValueError, "DEPENDENCIES_UNVERIFIED"):
            self.select(gid)
        self.rules = {"body": {"games": {gid: {"system": "mame", "romset": "fbneo", "files": files}}}}
        selected = self.select(gid)
        body = m.build(gid, selected, self.source)
        self.assertEqual([x["kind"] for x in body["resources"]], ["primary", "parent", "bios"])
        self.assertEqual(body["total_bytes"], 13)
        files.pop()
        with self.assertRaisesRegex(ValueError, "CONTENT_CHANGED"):
            m.matches(body, self.select(gid))

    def test_unknown_dependencies_not_inferred(self):
        path = "roms/psx/Fixture.chd"
        gid = nav.game_id(path)
        doc = {"index": nav.index([path], versions={path: "a"*64}),
               "resolver": {"paths": {gid: path}}, "binding": {}}
        # PSX without an explicit authenticated dependency closure is not admitted.
        with self.assertRaisesRegex(ValueError, "DEPENDENCIES_UNVERIFIED"):
            m.closure(doc, gid, None)

    def test_authenticated_manifest_paging_requires_digest(self):
        with patch.object(m, "PAGE", 64):
            pages, offset, digest = [], 0, None
            while offset < len(self.manifest.raw):
                result = self.call("manifest", game_id=self.game, resource_revision=self.revision,
                                   manifest_digest=digest, offset=offset)
                self.assertEqual(result["result"], "OK")
                digest = result["manifest_digest"]
                raw = base64.b64decode(result["data"])
                self.assertEqual(c.digest(raw), result["sha256"])
                pages.append(raw)
                offset += len(raw)
            self.assertEqual(b"".join(pages), self.manifest.raw)
            self.assertEqual(digest, self.manifest.digest)

    def test_pause_during_manifest_authentication_is_responsive(self):
        sid = self.start()["transfer_id"]
        entered, release = threading.Event(), threading.Event()
        get = self.store.get
        result = []
        def delayed(*args):
            entered.set()
            if not release.wait(5):
                raise TimeoutError
            return get(*args)
        with patch.object(self.store, "get", side_effect=delayed):
            thread = threading.Thread(target=lambda: result.append(self.read(sid)))
            thread.start()
            try:
                self.assertTrue(entered.wait(2))
                self.assertEqual(self.call("pause", transfer_id=sid)["state"], "PAUSING")
            finally:
                release.set()
                thread.join(5)
        self.assertEqual(result[0]["reason"], "TRANSFER_INTERRUPTED")
        self.assertEqual(self.source.calls, 0)
        self.assertTrue(self.call("status", transfer_id=sid)["source_quiescent"])

    def test_delayed_resume_cannot_undo_new_pause(self):
        sid = self.start()["transfer_id"]
        pause1 = self.call("pause", transfer_id=sid)
        self.assertEqual(self.call("resume", transfer_id=sid, epoch=pause1["epoch"])["state"], "RUNNING")
        pause2 = self.call("pause", transfer_id=sid)
        self.assertGreater(pause2["epoch"], pause1["epoch"])
        self.assertEqual(self.call("resume", transfer_id=sid, epoch=pause1["epoch"])["reason"], "STALE_EPOCH")
        self.assertEqual(self.call("status", transfer_id=sid)["state"], "PAUSED")

    def test_injected_gaming_prepare_requires_quiescence(self):
        calls = []
        dispatcher = ipc.Dispatcher({"gaming/1": lambda req: calls.append(req) or {"result": "OK"}},
                                    "2.3.43", download=self.controller)
        sid = self.start()["transfer_id"]
        req = {"transport": ipc.VERSION, "protocol": "gaming/1", "id": "test",
               "request": {"operation": "prepare_gaming"}}
        result, _ = dispatcher.handle(req, True)
        self.assertEqual(result["error"]["code"], "BUSY_NOT_DISPATCHED")
        self.assertFalse(calls)
        self.source.quiet = False
        self.call("pause", transfer_id=sid)
        result, _ = dispatcher.handle(req, True)
        self.assertEqual(result["error"]["code"], "BUSY_NOT_DISPATCHED")
        self.source.quiet = True
        self.call("status", transfer_id=sid)
        result, _ = dispatcher.handle(req, True)
        self.assertEqual(result["response"]["result"], "OK")
        self.assertEqual(len(calls), 1)

    def test_ipc_not_advertised_on_native_default(self):
        dispatcher = ipc.native_dispatcher("2.3.43")
        self.assertNotIn(d.VERSION, dispatcher.capabilities()["protocols"])
        dispatcher.arcade_worker.close()
        response, _ = dispatcher.handle({"transport": ipc.VERSION, "protocol": d.VERSION,
            "id": "test", "request": {"operation": "capabilities"}}, True)
        self.assertEqual(response["error"]["code"], "PROTOCOL_UNAVAILABLE")

    def test_ipc_real_framing_and_delivery_lease(self):
        dispatcher = ipc.Dispatcher({}, "2.3.43", download=self.controller)
        sid = self.start()["transfer_id"]
        client, server = socket.socketpair()
        client.settimeout(4)
        self.addCleanup(client.close)
        self.addCleanup(server.close)
        entered, release = threading.Event(), threading.Event()
        original_send = ipc.send
        def delayed_send(sock, raw):
            if b'"data":' in raw:
                entered.set()
                if not release.wait(5):
                    raise TimeoutError
            original_send(sock, raw)
        def req(protocol, op, **fields):
            return {"transport": ipc.VERSION, "protocol": protocol, "id": "test",
                    "request": {"operation": op, **fields}}
        def receive():
            size, = struct.unpack("!I", ipc._read_exact(client, 4, time.monotonic()+4))
            return ipc.decode(ipc._read_exact(client, size, time.monotonic()+4))
        with patch.object(ipc, "send", side_effect=delayed_send):
            thread = threading.Thread(target=ipc.connection, args=(server, dispatcher, lambda: False),
                                      kwargs={"authenticate": lambda _: True}, daemon=True)
            thread.start()
            try:
                original_send(client, ipc.encode(req("transport/1", "capabilities")))
                self.assertIn(d.VERSION, receive()["response"]["protocols"])
                original_send(client, ipc.encode(req(d.VERSION, "read", transfer_id=sid, epoch=1,
                                   resource_id=m.resource_id(PATH), offset=0, count=m.CHUNK)))
                self.assertTrue(entered.wait(4))
                self.assertFalse(dispatcher.begin_reload())
                reply, _ = dispatcher.handle(req(d.VERSION, "pause", transfer_id=sid), True)
                self.assertEqual(reply["response"]["state"], "PAUSING")
                release.set()
                self.assertEqual(base64.b64decode(receive()["response"]["data"]), self.data[:m.CHUNK])
                for _ in range(100):
                    row = self.call("status", transfer_id=sid)
                    if row["state"] == "PAUSED":
                        break
                    time.sleep(.01)
                self.assertTrue(row["source_quiescent"])
            finally:
                release.set()
                client.close()
                thread.join(5)


if __name__ == "__main__":
    unittest.main()
