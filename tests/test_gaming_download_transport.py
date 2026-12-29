"""R30-C process, integrity and credential isolation tests (synthetic only)."""
from datetime import datetime, timezone, timedelta
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from lib import gaming_catalog as c, gaming_download as d, gaming_download_manifest as m
from lib import gaming_download_transport as t, gaming_download_runtime as r, quiesce as q


class TransportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ledger = d.Ledger(self.root / "ledger")
        self.addCleanup(self.ledger.close)
        self.binary = self.root / "fake-rclone"
        self.payload = self.root / "payload"
        self.data = b"a" * m.CHUNK + b"b" * m.CHUNK + b"last"
        self.payload.write_bytes(self.data)
        self.binary.write_text("""#!/usr/bin/python3
import os,sys,time
if os.getenv('SLOW'): time.sleep(20)
args=sys.argv
with open(os.environ['PAYLOAD'],'rb') as f:
    f.seek(int(args[args.index('--offset')+1]))
    sys.stdout.buffer.write(f.read(int(args[args.index('--count')+1])))
""")
        self.binary.chmod(0o700)
        self.calls = 0
        self.slow = False
        self.transport = t.Transport(self.binary, self.credentials, self.ledger.lock_fd,
            admission=lambda: q.operation(self.root / "quiesce", worker="test_download"), deadline=3)
        self.item = {"path": "roms/gba/synthetic.gba", "revision": "a"*64,
                     "bytes": len(self.data), "sha256": c.digest(self.data),
                     "range_integrity": {"digests": [c.digest(self.data[i:i+m.CHUNK])
                                      for i in range(0,len(self.data),m.CHUNK)]}}

    def credentials(self):
        self.calls += 1
        env = {"PAYLOAD": str(self.payload)}
        if self.slow:
            env["SLOW"] = "1"
        return env

    def test_verified_window_reuse_and_resume(self):
        self.transport.begin()
        self.assertEqual(self.transport.read(self.item, 0, m.CHUNK), self.data[:m.CHUNK])
        self.assertTrue(self.transport.idle())
        self.transport.begin()
        self.assertEqual(self.transport.read(self.item, m.CHUNK, m.CHUNK), self.data[m.CHUNK:2*m.CHUNK])
        self.assertEqual(self.calls, 1)
        self.transport.stop()
        self.transport.begin()
        self.assertEqual(self.transport.read(self.item, 2*m.CHUNK, 4), b"last")
        self.assertEqual(self.calls, 2)

    def test_corrupt_prefetched_block_rejects_even_first_block(self):
        self.payload.write_bytes(self.data[:-1] + b"x")
        with self.assertRaisesRegex(d.Denied, "INTEGRITY_FAILED"):
            self.transport.read(self.item, 0, m.CHUNK)
        self.assertIsNone(self.transport.cache)
        self.assertTrue(self.transport.idle())

    def test_short_read_never_caches(self):
        self.payload.write_bytes(b"a")
        with self.assertRaisesRegex(OSError, "SOURCE_SHORT_READ"):
            self.transport.read(self.item, 0, m.CHUNK)
        self.assertTrue(self.transport.idle())
        self.assertIsNone(self.transport.cache)

    def test_cancel_before_spawn(self):
        self.transport.begin()
        self.transport.stop()
        with self.assertRaises(OSError):
            self.transport.read(self.item, 0, m.CHUNK)
        self.assertEqual(self.calls, 0)

    def test_cancel_live_child_and_release_quiesce(self):
        self.slow = True
        errors = []
        def read():
            try:
                self.transport.read(self.item, 0, m.CHUNK)
            except Exception as exc:
                errors.append(exc)
        worker = threading.Thread(target=read)
        worker.start()
        self.addCleanup(worker.join, 5)
        self.addCleanup(self.transport.stop)
        end = time.monotonic() + 2
        while self.transport.process is None and time.monotonic() < end:
            time.sleep(.01)
        proc = self.transport.process
        self.assertIsNotNone(proc)
        self.assertFalse(self.transport.idle())
        self.assertFalse(q.drained(self.root / "quiesce"))
        self.transport.stop()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertTrue(errors)
        self.assertIsNotNone(proc.returncode)
        self.assertTrue(self.transport.idle())
        self.assertTrue(q.drained(self.root / "quiesce"))
        self.assertIsNone(self.transport.cache)

    def test_controller_pause_fences_real_child_and_frame(self):
        from types import SimpleNamespace
        gid, revision, digest = "gc-"+"a"*32, "b"*64, "c"*64
        resource = {**self.item, "id":"r-"+"a"*32}
        verified = SimpleNamespace(digest=digest, body={
            "resource_revision": revision, "total_bytes": len(self.data),
            "resources":[resource]})
        manifests = SimpleNamespace(get=lambda *args: verified)
        controller = d.Controller(self.ledger, manifests, self.transport, lambda: True)
        def call(op, **kw):
            return controller.handle_request({"operation": op, **kw})
        start = call("start", request_id="d"*32, game_id=gid,
                     resource_revision=revision, manifest_digest=digest)
        sid = start["transfer_id"]
        self.slow = True
        finished_read, finish_frame = threading.Event(), threading.Event()
        results = []
        def read():
            with controller.delivery():
                results.append(call("read", transfer_id=sid, epoch=start["epoch"],
                                    resource_id=resource["id"], offset=0,count=m.CHUNK))
                finished_read.set()
                finish_frame.wait(4)
        worker = threading.Thread(target=read)
        worker.start()
        self.addCleanup(worker.join, 5)
        self.addCleanup(finish_frame.set)
        self.addCleanup(self.transport.stop)
        end = time.monotonic() + 2
        while self.transport.process is None and time.monotonic() < end:
            time.sleep(.01)
        self.assertIsNotNone(self.transport.process)
        paused = call("pause", transfer_id=sid)
        self.assertEqual(paused["state"], "PAUSING")
        self.assertFalse(paused["source_quiescent"])
        self.assertTrue(finished_read.wait(2))
        self.assertTrue(self.transport.idle())
        self.assertFalse(call("status",transfer_id=sid)["source_quiescent"])
        with controller.gaming_admission() as ready:
            self.assertFalse(ready)
        finish_frame.set()
        worker.join(2)
        paused = call("status", transfer_id=sid)
        self.assertEqual(paused["state"],"PAUSED")
        self.assertTrue(paused["source_quiescent"])
        with controller.gaming_admission() as ready:
            self.assertTrue(ready)
        self.slow = False
        resumed = call("resume", transfer_id=sid, epoch=paused["epoch"])
        result = call("read", transfer_id=sid, epoch=resumed["epoch"],
                      resource_id=resource["id"], offset=0,count=m.CHUNK)
        self.assertEqual(result["result"],"OK")

    def test_reject_arbitrary_and_reserved_paths(self):
        for path in ("../../foo", "ports/test/file", t.MANIFEST_PREFIX+"x"):
            with self.assertRaises(ValueError):
                self.transport.read({**self.item,"path":path},0,m.CHUNK)
        self.assertEqual(self.calls,0)

    def test_manifest_delivery_fixed_path_and_bound(self):
        self.payload.write_bytes(b"signed synthetic manifest")
        gid = "gc-" + "0"*32
        self.assertEqual(self.transport.manifest(gid), b"signed synthetic manifest")
        with self.assertRaises(ValueError):
            self.transport.manifest("../etc/passwd")

    def test_timeout_reaps(self):
        self.slow = True
        self.transport.deadline = .1
        with self.assertRaises(OSError):
            self.transport.read(self.item, 0, m.CHUNK)
        self.assertTrue(self.transport.idle())
        self.assertTrue(q.drained(self.root / "quiesce"))

    def test_credentials_refresh_removed_and_environment_isolated(self):
        exp = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        token = json.dumps({"access_token":"synthetic", "token_type":"Bearer",
                           "refresh_token":"never-in-child", "expiry":exp})
        raw = ("[gaming_1]\ntype = onedrive\ntoken = "+token+
               "\n[users_gaming_1]\ntype = crypt\nremote = gaming_1:\n").encode()
        with patch.object(t.slot,"fingerprint",return_value="test"), patch.dict(os.environ, {"RCLONE_CONFIG_OTHER_TOKEN":"secret"}):
            env = t.restricted_environment(raw, ())
            self.assertNotIn("RCLONE_CONFIG_OTHER_TOKEN", env)
            self.assertNotIn("refresh_token", env["RCLONE_CONFIG_GAMING_1_TOKEN"])
            self.assertNotIn("never-in-child",repr(env))
            with self.assertRaisesRegex(ValueError,"GAMING_TOKEN_EXPIRING"):
                t.restricted_environment(raw, (), now=datetime.now(timezone.utc)+timedelta(hours=1))

    def test_default_no_pilot(self):
        self.assertIsNone(r.configured(self.root / "quiesce", self.root))
        self.assertFalse((self.root / r.producer.DIRECTORY).exists())

    def test_marker_role_gate(self):
        folder = self.root / r.producer.DIRECTORY
        folder.mkdir(mode=0o700)
        marker = folder / r.MARKER
        marker.write_bytes(r.AUTHORIZATION)
        marker.chmod(0o600)
        with patch.object(r.gaming_editorial, "role", return_value="CLIENT"):
            with self.assertRaisesRegex(ValueError, "MASTER_REQUIRED"):
                r.configured(self.root / "quiesce", self.root)
        self.assertFalse((folder / "ledger").exists())


if __name__ == "__main__":
    unittest.main()
