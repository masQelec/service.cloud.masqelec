"""RC17: historical recovery is a proof, never a shortcut to Gaming."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from lib import gaming, gaming_ipc, gaming_local_pilot, gaming_media_pins, gaming_mixed as mixed
from lib import gaming_navigation as nav, gaming_projection_service as projection, quiesce as q
from lib.gaming_remote_direct import Direct
from lib.rclone_two_mount_journal import locked


class HistoricalRecoveryTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        self.root, self.profile, self.legacy = (home / name for name in ("runtime", "profile", "legacy"))
        for path in (self.root, self.profile, self.legacy):
            path.mkdir(mode=0o700)
        self.boot, self.old, self.sid, self.rid = [str(uuid4()) for _ in range(4)]
        self.bootfile = home / "boot"
        self.bootfile.write_text(self.boot)
        self.proof = "a" * 32
        self.game = ("EXITED", "")
        self.projector = SimpleNamespace(absent=lambda _: True)
        self.controller = object.__new__(Direct)
        mixed.Mixed.__init__(
            self.controller, self.root, self.profile, self.boot, None,
            personal=home / "personal", probe=lambda: self.game,
            recovery=lambda: self.proof, projector=self.projector,
            receipts=lambda: self.fail("No mount checks on the content origin"),
            online=lambda _: self.fail("Historical recovery must work offline"))
        self.addCleanup(patch.stopall)
        patch.object(gaming, "BOOT", self.bootfile).start()
        patch.object(gaming_local_pilot, "PROFILE", self.legacy).start()
        patch.object(mixed, "configured", return_value=self.controller).start()
        self.request = {"version": mixed.VERSION, "operation": "reconcile",
                        "extensions": [mixed.HISTORICAL_RECOVERY], "boot": self.boot,
                        "historical_boot": self.old, "session": self.sid, "reservation": self.rid}

    def call(self, **changes):
        return mixed.handle_request({**self.request, **changes})

    def blocked(self, reason, **changes):
        response = self.call(**changes)
        self.assertEqual(response, {"version": mixed.VERSION, "result": "BLOCKED", "reason": reason})

    def pin(self, key, boot):
        directory = self.profile / nav.DIRECTORY
        directory.mkdir(mode=0o700, exist_ok=True)
        pins = gaming_media_pins.Pins(directory)
        with pins.lock():
            pins.save({key: {"pin_id": "a" * 64, "generation": "b" * 64,
                             "boot_id": boot, "pid": 42, "starttime": 123}})
        return pins

    def test_exact_response_and_repeat_without_session_or_network(self):
        expected = {"version": mixed.VERSION, "result": "RECOVERED", "boot": self.boot,
                    "historical_boot": self.old, "session": self.sid, "reservation": self.rid,
                    "mode": "NORMAL", "resources": dict.fromkeys(
                        ("mixed_reservation", "mixed_view", "technical_pins",
                         "editorial_pins", "projection"), "ABSENT")}
        self.assertEqual(self.call(), expected)
        self.assertEqual(self.call(), expected)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["admission", "mixed-work"])
        self.assertEqual(list(self.profile.iterdir()), [])
        self.assertEqual(list(self.legacy.iterdir()), [])

    def test_explicit_negotiation_and_old_contract(self):
        caps = {"version": mixed.VERSION, "operation": "capabilities"}
        self.assertNotIn("extensions", mixed.handle_request(caps))
        self.assertEqual(mixed.handle_request({**caps, "extensions": ["direct-content/1"]})["extensions"],
                         ["direct-content/1"])
        self.assertEqual(mixed.handle_request({**caps, "extensions": [mixed.HISTORICAL_RECOVERY]})["extensions"],
                         [mixed.HISTORICAL_RECOVERY])
        with patch.object(mixed, "configured", return_value=None):
            self.assertEqual(mixed.handle_request({**caps, "extensions": [mixed.HISTORICAL_RECOVERY]})["reason"],
                             "EXTENSION_UNSUPPORTED")
        with patch.object(mixed, "configured", return_value=SimpleNamespace(source=object())):
            self.blocked("EXTENSION_UNSUPPORTED")
        old = {key: value for key, value in self.request.items()
               if key not in ("extensions", "historical_boot")}
        self.assertEqual(mixed.handle_request(old)["reason"], "INTERFACE_UNVERIFIED")

    def test_ipc_existing_envelope_unchanged(self):
        dispatcher = gaming_ipc.native_dispatcher("2.3.43")
        def frame(protocol, request):
            return {"transport": gaming_ipc.VERSION, "id": "test", "protocol": protocol, "request": request}
        _, negotiated = dispatcher.handle(frame("transport/1", {"operation": "capabilities"}), False)
        self.assertTrue(negotiated)
        result, _ = dispatcher.handle(frame(mixed.VERSION, self.request), negotiated)
        self.assertEqual(result["response"], self.call())

    def test_reject_same_boot_wrong_boot_and_malformed_requests(self):
        self.blocked("HISTORICAL_BOOT_INVALID", historical_boot=self.boot)
        self.blocked("BOOT_MISMATCH", boot=self.old)
        self.blocked("CONTROLLER_UNVERIFIED", reservation=self.sid)
        self.blocked("HISTORICAL_BOOT_INVALID", historical_boot="../bad")
        self.blocked("CONTROLLER_UNVERIFIED", operation="open")
        self.blocked("CONTROLLER_UNVERIFIED", extensions=[mixed.HISTORICAL_RECOVERY, "direct-content/1"])
        self.blocked("CONTROLLER_UNVERIFIED", surprise=True)
        self.bootfile.write_text(str(uuid4()))
        self.blocked("BOOT_MISMATCH")

    def test_no_live_or_residual_runtime_state_is_removed(self):
        for name, state, reason in (
                (gaming.SESSION, {"id": self.sid, "boot_id": self.old, "mode": "GAMING"}, "SESSION_ACTIVE"),
                (mixed.GAME, {"reservation": self.rid}, "RESERVATION_ACTIVE"),
                (mixed.VIEW, {"session": self.sid, "boot": self.old}, "RESERVATION_ACTIVE"),
                (mixed.VIEW, {}, "RESERVATION_ACTIVE")):
            with self.subTest(name=name):
                q.write_state(self.root, name, state)
                self.blocked(reason)
                self.assertEqual(q.read_state(self.root, name), state)
                (self.root / name).unlink()
        normal = {"id": str(uuid4()), "boot_id": self.boot, "mode": "NORMAL"}
        q.write_state(self.root, gaming.SESSION, normal)
        self.assertEqual(self.call()["result"], "RECOVERED")
        self.assertEqual(q.read_state(self.root, gaming.SESSION), normal)
        (self.root / "request").write_bytes(b"a" * 32)
        (self.root / "request").chmod(0o600)
        self.blocked("SESSION_ACTIVE")

    def test_proof_missing_running_or_changed(self):
        self.proof = None
        self.blocked("RECOVERY_UNVERIFIED")
        self.proof, self.game = "a" * 32, ("RUNNING", "b" * 32)
        self.blocked("RECOVERY_UNVERIFIED")
        self.game = ("EXITED", "")
        with patch.object(self.controller, "recovery", side_effect=["a" * 32, "b" * 32]):
            self.blocked("RECOVERY_UNVERIFIED")
        self.projector.absent = lambda _: False
        self.blocked("PROJECTION_UNVERIFIED")

    def test_persistent_technical_lease_in_either_profile_or_identifier(self):
        for profile in (self.profile, self.legacy):
            cache = profile / "gaming-resources-v1"
            sessions = cache / "sessions"
            cache.mkdir(mode=0o700)
            sessions.mkdir(mode=0o700)
            for identity in (self.sid, self.rid, ".stage-orphan"):
                lease = sessions / identity
                lease.mkdir(mode=0o700)
                (lease / "lease.json").write_text("unchanged")
                self.blocked("TECHNICAL_RESOURCES_UNVERIFIED")
                self.assertEqual((lease / "lease.json").read_text(), "unchanged")
                (lease / "lease.json").unlink()
                lease.rmdir()
        self.assertEqual(self.call()["result"], "RECOVERED")
        (sessions / self.rid).symlink_to(sessions / "absent")
        self.blocked("TECHNICAL_RESOURCES_UNVERIFIED")

    def test_editorial_pins_are_not_retired_by_request(self):
        # The independent maintenance reconciler already retires old boot
        # media pins. Even a differently named pin from that boot must block.
        for key, boot in ((self.sid, self.old), (self.rid, self.boot), ("frontend-other", self.old)):
            pins = self.pin(key, boot)
            before = pins.path.read_bytes()
            self.blocked("EDITORIAL_PINS_UNVERIFIED")
            self.assertEqual(pins.path.read_bytes(), before)
        pins = self.pin("unrelated-current", self.boot)
        before = pins.path.read_bytes()
        self.assertEqual(self.call()["result"], "RECOVERED")
        self.assertEqual(pins.path.read_bytes(), before)
        pins.path.write_text("invalid")
        self.blocked("EDITORIAL_PINS_UNVERIFIED")

    def test_busy_runtime_and_pin_locks(self):
        for name in ("mixed-work", "admission"):
            with q._lock(name, mixed.EXCLUSIVE, self.root):
                self.blocked("BUSY")
        pins = self.pin("unrelated", self.boot)
        with pins.lock():
            self.blocked("BUSY")
        root = self.profile / "gaming-resources-v1"
        root.mkdir(mode=0o700)
        with locked(str(root / "transaction")):
            self.blocked("BUSY")

    def test_no_success_when_lease_appears_during_proof(self):
        root = self.profile / "gaming-resources-v1"
        def second_proof():
            root.mkdir(mode=0o700)
            return self.proof
        calls = iter((lambda: self.proof, second_proof))
        with patch.object(self.controller, "recovery", side_effect=lambda: next(calls)()):
            self.blocked("TECHNICAL_RESOURCES_UNVERIFIED")


class ProjectionAbsenceTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.rid = str(uuid4())
        self.projector = projection.SystemProjection(self.root)
        self.mountinfo = self.root / "mountinfo"
        self.mountinfo.write_text("1 0 0:1 / / rw - rootfs rootfs rw\n")
        self.fields = {"LoadState": "not-found", "ActiveState": "inactive", "MainPID": "0",
                       "ControlGroup": "", "Job": ""}
        self.addCleanup(patch.stopall)
        patch.object(projection, "Path", return_value=self.mountinfo).start()
        patch.object(projection.subprocess, "run", side_effect=lambda *a, **k: SimpleNamespace(
            returncode=1, stdout="\n".join(f"{key}={value}" for key, value in self.fields.items()))).start()
        self.processes = patch.object(gaming, "_processes", side_effect=lambda groups: {group: [] for group in groups}).start()

    def test_absence_proof_rejects_projection_artifacts_and_cgroup(self):
        self.assertTrue(self.projector.absent(self.rid))
        target = self.projector.path(self.rid)
        target.symlink_to(self.root / "missing")
        self.assertFalse(self.projector.absent(self.rid))
        target.unlink()
        self.fields["Job"] = "queued"
        self.assertFalse(self.projector.absent(self.rid))
        self.fields["Job"] = ""
        self.processes.side_effect = lambda groups: {group: [(123, "python3")] for group in groups}
        self.assertFalse(self.projector.absent(self.rid))

    def test_mounted_source_alias_or_subtree_blocks(self):
        for target, source in ((self.projector.path(self.rid) / "child", "other"),
                               (self.root / "alias", self.projector.identity(self.rid))):
            self.mountinfo.write_text(f"1 0 0:1 / {target} ro - fuse.test {source} ro\n")
            self.assertFalse(self.projector.absent(self.rid))
        self.mountinfo.write_text("")
        with self.assertRaises(ValueError):
            self.projector.absent(self.rid)
