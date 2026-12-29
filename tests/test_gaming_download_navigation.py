"""R30-C-FIX1: real admission/lease files, synthetic payload and writer acknowledgements."""
from pathlib import Path
import tempfile
import threading
import unittest
import uuid
from types import SimpleNamespace

from lib import gaming_download as d, gaming_download_navigation as n
from lib import gaming_download_manifest as m, gaming_ipc as ipc, quiesce as q
from lib import gaming_catalog as c


class Source:
    def __init__(self, gate):
        self.gate = gate
        self.entered, self.release = threading.Event(), threading.Event()
        self.block = False
        self.running = False

    def idle(self):
        return not self.running

    def stop(self):
        self.release.set()

    def read(self, item, offset, count):
        with q.operation(self.gate.root, worker="gaming_download", fresh=True,
                         download=self.gate.ticket()):
            self.running = True
            try:
                self.entered.set()
                if self.block:
                    self.release.wait(3)
                return b"x" * count
            finally:
                self.running = False


class NavigationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.boot, self.sid = str(uuid.uuid4()), str(uuid.uuid4())
        self.bootfile = self.root / "boot"
        self.bootfile.write_text(self.boot)
        self.root_state = self.root / "quiesce"
        self.root_state.mkdir(mode=0o700)
        self.session = {"mode": "GAMING", "boot_id": self.boot, "id": self.sid,
                        "source": "USB", "kodi_invocation": "a"*32}
        q.write_state(self.root_state, "session-v1", self.session)
        self.game_state = "EXITED"
        self.gate = n.Navigation(self.root_state, boot=self.bootfile,
                                 game_probe=lambda: (self.game_state, ""))
        self.ledger = d.Ledger(self.root / "ledger")
        self.addCleanup(self.ledger.close)
        self.src = Source(self.gate)
        self.gid, self.rev, self.digest = "gc-"+"a"*32, "b"*64, "c"*64
        self.rid = "r-"+"f"*32
        self.manifest = SimpleNamespace(digest=self.digest, body={
            "resource_revision": self.rev, "total_bytes": 4,
            "resources": [{"id": self.rid, "bytes": 4,
                           "range_integrity": {"digests": [c.digest(b"xxxx")]}}]})
        self.ctl = d.Controller(self.ledger, SimpleNamespace(get=lambda *args: self.manifest),
                                self.src, self.gate.permitted, browse=self.gate)

    def call(self, operation, **kwargs):
        return self.ctl.handle_request({"operation": operation, **kwargs})

    def nav(self, operation, **kwargs):
        return self.call(operation, boot=self.boot, session=self.sid, **kwargs)

    def enter(self):
        out = self.nav("navigation-enter", frontend_ready=True)
        self.assertEqual(out["result"], "OK", out)
        self.assertTrue(out["navigation_authorized"])
        return out["token"]

    def start(self):
        return self.call("start", request_id="d"*32, game_id=self.gid,
                         resource_revision=self.rev, manifest_digest=self.digest)

    def read(self, row):
        return self.call("read", transfer_id=row["transfer_id"], epoch=row["epoch"],
                         resource_id=self.rid, offset=0, count=4)

    def pause(self, token, writer=True):
        return self.nav("launch-pause", token=token, writer_quiescent=writer)

    def test_inactive_gaming_without_negotiation_remains_closed(self):
        self.assertEqual(self.start()["reason"], "GAMING_ACTIVE")
        with self.assertRaises(BlockingIOError):
            with q.operation(self.root_state, worker="gaming_download", fresh=True):
                pass

    def test_browse_download_only_one_worker_admitted(self):
        tok = self.enter()
        self.assertTrue(q.closed(self.root_state))
        self.assertEqual(self.enter(), tok)
        with self.assertRaises(BlockingIOError):
            with q.operation(self.root_state, worker="other", download=self.gate.ticket()):
                pass
        with self.assertRaises(BlockingIOError):
            with q.operation(self.root_state, worker="gaming_download"):
                pass
        row = self.start()
        self.assertEqual(self.read(row)["result"], "OK")
        self.assertEqual(q.read_state(self.root_state, "session-v1")["mode"], "GAMING")

    def test_writer_ack_and_no_reads_until_return(self):
        tok = self.enter()
        row = self.start()
        self.assertEqual(self.pause(tok, False)["phase"], "PAUSING")
        self.assertFalse(q.download_launch_ready(self.root_state, self.boot, self.sid))
        self.assertEqual(self.read(row)["result"], "BLOCKED")
        self.assertEqual(self.pause(tok)["phase"], "LAUNCH_READY")
        self.assertTrue(q.download_launch_ready(self.root_state, self.boot, self.sid))
        paused = self.call("status", transfer_id=row["transfer_id"])
        self.assertEqual(self.call("resume", transfer_id=row["transfer_id"], epoch=paused["epoch"])["reason"], "GAMING_ACTIVE")
        self.game_state = "RUNNING"
        self.assertEqual(self.nav("navigation-return", token=tok, frontend_ready=True)["reason"], "GAME_EXIT_UNVERIFIED")
        self.game_state = "EXITED"
        returned = self.nav("navigation-return", token=tok, frontend_ready=True)
        self.assertEqual(returned["phase"], "BROWSING")
        self.assertNotEqual(returned["token"], tok)
        self.assertEqual(self.pause(tok)["reason"], "STALE_NAVIGATION")
        resumed = self.call("resume", transfer_id=row["transfer_id"], epoch=paused["epoch"])
        self.assertEqual(self.read(resumed)["result"], "OK")

    def test_launch_no_transfer_still_requires_writer_and_fences_new_start(self):
        tok = self.enter()
        self.assertEqual(self.pause(tok, False)["phase"], "PAUSING")
        self.assertEqual(self.start()["reason"], "GAMING_ACTIVE")
        self.assertEqual(self.pause(tok)["phase"], "LAUNCH_READY")

    def test_pause_fences_inflight_frame_even_after_source_exits(self):
        tok = self.enter()
        row = self.start()
        self.src.block = True
        read_done, frame_done = threading.Event(), threading.Event()
        result = []
        def read():
            with self.ctl.delivery():
                result.append(self.read(row))
                read_done.set()
                frame_done.wait(3)
        worker = threading.Thread(target=read)
        worker.start()
        try:
            self.assertTrue(self.src.entered.wait(2))
            self.assertEqual(self.pause(tok)["phase"], "PAUSING")
            self.assertTrue(read_done.wait(2))
            self.assertEqual(result[0]["result"], "BLOCKED")
            self.assertEqual(self.pause(tok)["phase"], "PAUSING")
        finally:
            frame_done.set()
            worker.join(4)
        self.assertEqual(self.pause(tok)["phase"], "LAUNCH_READY")

    def test_restart_requires_explicit_rearm_and_old_token_invalid(self):
        old = self.enter()
        gate = n.Navigation(self.root_state, boot=self.bootfile, game_probe=lambda: ("EXITED", ""))
        self.ctl.browse, self.ctl.normal = gate, gate.permitted
        self.assertFalse(gate.permitted())
        new = self.enter()
        self.assertNotEqual(new, old)
        self.assertEqual(self.pause(old)["reason"], "STALE_NAVIGATION")

    def test_restart_during_launch_cannot_reenter(self):
        tok = self.enter()
        self.assertEqual(self.pause(tok)["phase"], "LAUNCH_READY")
        gate = n.Navigation(self.root_state, boot=self.bootfile, game_probe=lambda: ("RUNNING", ""))
        self.ctl.browse, self.ctl.normal = gate, gate.permitted
        self.assertEqual(self.nav("navigation-enter", frontend_ready=True)["reason"], "LAUNCH_FENCE_ACTIVE")
        self.assertEqual(self.nav("navigation-return", token=tok, frontend_ready=True)["reason"], "GAME_EXIT_UNVERIFIED")
        self.assertFalse(gate.permitted())

    def test_mixed_reservation_prevents_return(self):
        tok = self.enter()
        self.assertEqual(self.pause(tok)["phase"], "LAUNCH_READY")
        q.write_state(self.root_state, "mixed-game-v1", {"session": self.sid})
        self.assertEqual(self.nav("navigation-return", token=tok, frontend_ready=True)["reason"], "GAME_RESERVATION_ACTIVE")
        self.assertFalse(self.gate.permitted())

    def test_boot_session_and_retirement_fence(self):
        tok = self.enter()
        self.assertEqual(self.call("launch-pause", boot=str(uuid.uuid4()), session=self.sid,
                                   token=tok, writer_quiescent=True)["reason"], "BOOT_MISMATCH")
        q.write_state(self.root_state, "retired-"+self.sid, {"result":"RELEASED"})
        self.assertFalse(self.gate.permitted())
        self.assertEqual(self.pause(tok)["reason"], "SESSION_UNVERIFIED")

    def test_legacy_token_and_mixed_reservation_prevent_ticket(self):
        self.enter()
        (self.root_state / "request").write_text("a"*32)
        (self.root_state / "request").chmod(0o600)
        self.assertFalse(self.gate.permitted())
        (self.root_state / "request").unlink()
        q.write_state(self.root_state, "mixed-game-v1", {"state":"PREPARING"})
        self.assertFalse(self.gate.permitted())

    def test_ticket_rechecked_under_admission_after_pause(self):
        tok = self.enter()
        ticket = self.gate.ticket()
        self.pause(tok)
        with self.assertRaises(BlockingIOError):
            with q.operation(self.root_state, worker="gaming_download", download=ticket):
                pass

    def test_legacy_and_direct_mixed_prepare_reject_unpaused_browser(self):
        from lib import gaming_mixed, gaming_remote_direct
        token = self.enter()
        for cls in (gaming_mixed.Mixed, gaming_remote_direct.Direct):
            mixed = object.__new__(cls)
            mixed.root, mixed.boot = self.root_state, self.boot
            mixed.interface = lambda session: self.session
            def pin(session):
                self.fail("Preparation proceeded past download fence")
            mixed.pin = pin
            with self.assertRaisesRegex(gaming_mixed.Denied, "DOWNLOAD_PAUSE_REQUIRED"):
                mixed._prepare(self.sid, {"reservation": str(uuid.uuid4())})
        self.assertEqual(self.pause(token)["phase"], "LAUNCH_READY")

    def test_ipc_advertises_extension(self):
        caps = self.call("capabilities")
        self.assertEqual(caps["extensions"], ["navigation-admission/1"])
        dispatcher = ipc.Dispatcher({}, "test", download=self.ctl)
        self.assertIn("launch-pause", dispatcher.capabilities()["protocols"]["gaming-download/1"])
        self.ctl.browse = None
        self.assertNotIn("launch-pause", dispatcher.capabilities()["protocols"]["gaming-download/1"])


if __name__ == "__main__":
    unittest.main()
