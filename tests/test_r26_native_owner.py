"""Existing mixed journal lifecycle with a synthetic projection; no FUSE claim."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from lib import gaming_native_runtime as runtime, gaming_native_navigation as nn
from lib import gaming_navigation as nav, gaming_mixed as mixed, quiesce as q


class OwnerTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.boot, self.session, rid = [str(uuid4()) for _ in range(3)]
        self.now = 10
        self.unit = ("EXITED", "")
        self.request = dict(version=mixed.VERSION, operation="prepare", extensions=["native-tree/1"],
                            boot=self.boot, session=self.session, reservation=rid, library=nav.LIBRARY,
                            generation="a"*64, system="ports",
                            game=nn.game_id(nav.LIBRARY, "super-mario-galaxy", "RMGE01-r0-s1"),
                            native=dict(port_id="super-mario-galaxy", variant="RMGE01-r0-s1",
                                        resource_revision="b"*64, manifest_digest="c"*64))
        self.projection = Mock()
        self.projection.absent.return_value = True
        self.owner = SimpleNamespace(root=self.root, boot=self.boot, interface=Mock(return_value={"kodi_invocation":"old"}),
                                     pin=Mock(return_value={"generation":"a"*64}), can_project=lambda: True,
                                     projector=self.projection, clock=lambda:self.now, probe=lambda:self.unit,
                                     recovery=lambda:"new", receipts=lambda:[{"id":1},{"id":2}],
                                     online=lambda root:{"route":"AVAILABLE"})
        self.proof = dict(root="/projection", mount_id=42, integrity="FILE_SHA256")
        self.controller = runtime.NativeOwner(self.owner, document=lambda: {},
                        select=lambda *_: SimpleNamespace(port={"data_bytes":123}),
                        mount_descriptor=lambda *_: dict(self.proof),
                        attach_proof=lambda *_: {"pid":11,"start":"22","namespace":"mnt:[1]","lane":"/run/test"})
        pause = patch.object(q, "download_launch_ready", return_value=True)
        pause.start()
        self.addCleanup(pause.stop)

    def call(self, operation):
        req = dict(self.request, operation=operation)
        if operation=="prepare":
            return self.controller.prepare(req)
        return self.controller.control(req)

    def test_lifecycle_and_exact_retirement(self):
        self.assertEqual(self.call("prepare")["result"], "PREPARED")
        self.assertEqual(self.call("prepare")["result"], "PREPARED")
        self.projection.start.assert_called_once()
        self.assertEqual(self.call("handoff")["native_projection"], self.proof)
        with self.assertRaisesRegex(mixed.Denied, "GAME_INSTANCE_UNVERIFIED"):
            self.call("attach")
        self.unit=("RUNNING", uuid4().hex)
        self.assertEqual(self.call("attach")["result"], "RUNNING")
        self.now+=10
        self.assertEqual(self.call("status")["expires_at"], self.now+120)
        with self.assertRaisesRegex(mixed.Denied,"GAME_EXIT_UNVERIFIED"):
            self.call("release")
        self.unit=("EXITED",self.unit[1])
        done=self.call("release")
        self.assertEqual(done["result"],"RELEASED")
        self.assertEqual(done["native"],self.request["native"])
        self.assertEqual(self.call("release"),done)
        self.assertIsNone(q.read_state(self.root,mixed.GAME))
        self.projection.stop.assert_called_once()

    def test_cached_consumer_fault_requires_exit_before_retirement(self):
        self.call("prepare")
        self.call("handoff")
        self.unit=("RUNNING", uuid4().hex)
        self.call("attach")
        self.controller.descriptor = Mock(side_effect=mixed.Denied("NATIVE_PROJECTION_UNVERIFIED"))
        with self.assertRaisesRegex(mixed.Denied,"NATIVE_PROJECTION_UNVERIFIED"):
            self.call("status")
        with self.assertRaisesRegex(mixed.Denied,"GAME_EXIT_UNVERIFIED"):
            self.call("release")
        self.projection.stop.assert_not_called()
        self.assertIsNotNone(q.read_state(self.root,mixed.GAME))
        self.unit=("EXITED",self.unit[1])
        self.assertEqual(self.call("release")["result"],"RELEASED")
        self.projection.stop.assert_called_once()

    def test_failure_retains_fence_if_cleanup_uncertain(self):
        self.projection.start.side_effect=ValueError("START")
        self.projection.absent.side_effect=[True,False]
        with self.assertRaisesRegex(mixed.Denied,"NATIVE_RECOVERY_PENDING"):
            self.call("prepare")
        self.assertEqual(q.read_state(self.root,mixed.GAME)["state"],"PREPARING")

    def test_cancel_reconcile_and_mount_change(self):
        self.call("prepare")
        self.proof["mount_id"]+=1
        with self.assertRaisesRegex(mixed.Denied,"NATIVE_PROJECTION_UNVERIFIED"):
            self.call("handoff")
        self.assertEqual(self.call("reconcile")["result"],"CANCELLED")

    def test_offered_cancel_requires_exit_and_preserves_exact_identity(self):
        self.call("prepare")
        self.call("handoff")
        self.unit = ("RUNNING", uuid4().hex)
        with self.assertRaisesRegex(mixed.Denied, "GAME_EXIT_UNVERIFIED"):
            self.call("cancel")
        self.projection.stop.assert_not_called()
        self.unit = ("EXITED", self.unit[1])
        self.request["native"]["manifest_digest"] = "d" * 64
        with self.assertRaises(mixed.Denied):
            self.call("cancel")
        self.request["native"]["manifest_digest"] = "c" * 64
        done = self.call("cancel")
        self.assertEqual(done["result"], "CANCELLED")
        self.assertEqual(self.call("cancel"), done)
        self.projection.stop.assert_called_once()

    def test_offered_cancel_cleanup_failure_retains_fence(self):
        self.call("prepare")
        self.call("handoff")
        self.projection.absent.return_value = False
        with self.assertRaisesRegex(mixed.Denied, "NATIVE_RECOVERY_PENDING"):
            self.call("cancel")
        state = q.read_state(self.root, mixed.GAME)
        self.assertEqual(state["state"], "OFFERED")
        self.assertTrue(state["native_revoked"])

    def test_mount_dies_between_start_and_prepared(self):
        self.controller.descriptor = Mock(side_effect=[self.proof, mixed.Denied("NATIVE_PROJECTION_UNVERIFIED")])
        with self.assertRaisesRegex(mixed.Denied, "NATIVE_PROJECTION_UNVERIFIED"):
            self.call("prepare")
        self.assertIsNone(q.read_state(self.root, mixed.GAME))
        self.assertEqual(self.call("status")["result"], "CANCELLED")
        self.projection.stop.assert_called_once()

    def test_attached_game_cannot_cancel_even_after_exit(self):
        self.call("prepare")
        self.call("handoff")
        self.unit = ("RUNNING", uuid4().hex)
        self.call("attach")
        self.unit = ("EXITED", self.unit[1])
        with self.assertRaisesRegex(mixed.Denied, "GAME_EXIT_UNVERIFIED"):
            self.call("cancel")
        self.assertEqual(self.call("release")["result"], "RELEASED")

    def test_worker_guards_and_identity(self):
        self.call("prepare")
        state=q.read_state(self.root,mixed.GAME)
        runtime.guard(self.owner,state)
        with self.assertRaises(mixed.Denied): runtime.guard(self.owner,state,read=True)
        self.call("handoff")
        self.unit=("RUNNING",uuid4().hex)
        self.call("attach")
        runtime.guard(self.owner,state,read=True)
        self.now+=121
        with self.assertRaises(mixed.Denied): runtime.guard(self.owner,state,read=True)

    def test_foreign_request_and_download_pause(self):
        with patch.object(q,"download_launch_ready",return_value=False):
            with self.assertRaisesRegex(mixed.Denied,"DOWNLOAD_PAUSE_REQUIRED"):
                self.call("prepare")
        self.call("prepare")
        self.request["native"]["manifest_digest"]="d"*64
        with self.assertRaises(mixed.Denied): self.call("status")
        self.projection.stop.assert_not_called()

    def test_cleanup_failure_retains_revoked_state(self):
        self.call("prepare")
        self.projection.absent.return_value=False
        with self.assertRaisesRegex(mixed.Denied,"NATIVE_RECOVERY_PENDING"):
            self.call("cancel")
        self.assertTrue(q.read_state(self.root,mixed.GAME)["native_revoked"])

    def test_legacy_controller_cannot_cancel_or_retire_native(self):
        from lib.gaming_remote_direct import Direct
        self.call("prepare")
        direct = object.__new__(Direct)
        direct.root, direct.boot = self.root, self.boot
        direct.interface = self.owner.interface
        before=q.read_state(self.root,mixed.GAME)
        for op in ("status", "cancel", "handoff"):
            with self.assertRaisesRegex(mixed.Denied,"EXTENSION_UNSUPPORTED"):
                direct.control(op, self.session, self.request["reservation"])
        with self.assertRaisesRegex(mixed.Denied,"RESERVATION_ACTIVE"):
            direct.prepare(self.session,self.request)
        self.assertEqual(q.read_state(self.root,mixed.GAME),before)

    def test_async_prepare_status_cancel_and_terminal_replay(self):
        from lib.gaming_arcade_runtime import Worker
        worker=Worker()
        self.controller.worker=worker
        entered, unblock=Event(), Event()
        def start(_):
            entered.set()
            if not unblock.wait(3):
                raise ValueError("fixture timeout")
        self.projection.start.side_effect=start
        try:
            self.assertEqual(self.call("prepare")["result"],"PREPARING")
            self.assertTrue(entered.wait(2))
            self.assertEqual(self.call("status")["result"],"PREPARING")
            self.assertEqual(self.call("prepare")["result"],"PREPARING")
            self.assertEqual(self.call("cancel")["reason"],"NATIVE_RECOVERY_PENDING")
            self.assertTrue(q.read_state(self.root,mixed.GAME)["native_revoked"])
            self.assertEqual(self.call("status")["result"],"BLOCKED")
            self.projection.stop.assert_not_called()
        finally:
            unblock.set()
            worker.close()
        self.assertEqual(self.call("cancel")["result"],"CANCELLED")
        self.assertEqual(self.call("prepare")["result"],"CANCELLED")
        self.projection.start.assert_called_once()
        self.projection.stop.assert_called_once()

    def test_async_success(self):
        from lib.gaming_arcade_runtime import Worker
        worker=Worker()
        self.controller.worker=worker
        try:
            self.assertEqual(self.call("prepare")["result"],"PREPARING")
            worker.thread.join(3)
            self.assertFalse(worker.busy())
            self.assertEqual(self.call("status")["result"],"PREPARED")
            self.assertEqual(self.call("cancel")["result"],"CANCELLED")
        finally:
            worker.close()

    def test_async_deadline(self):
        from lib.gaming_arcade_runtime import Worker
        worker=Worker()
        self.controller.worker=worker
        entered, unblock=Event(), Event()
        self.projection.start.side_effect=lambda _: (entered.set(), unblock.wait(3))
        try:
            self.assertEqual(self.call("prepare")["result"],"PREPARING")
            self.assertTrue(entered.wait(2))
            self.now+=91
            self.assertEqual(self.call("status")["reason"],"NATIVE_RECOVERY_PENDING")
            self.assertTrue(q.read_state(self.root,mixed.GAME)["native_revoked"])
        finally:
            unblock.set()
            worker.close()
        self.assertEqual(self.call("status")["result"],"CANCELLED")

    def test_foreign_projection_is_never_stopped(self):
        self.projection.absent.return_value=False
        with self.assertRaisesRegex(mixed.Denied,"NATIVE_RECOVERY_PENDING"):
            self.call("prepare")
        with self.assertRaisesRegex(mixed.Denied,"NATIVE_RECOVERY_PENDING"):
            self.call("cancel")
        self.projection.start.assert_not_called()
        self.projection.stop.assert_not_called()

    def test_descriptor_rejects_alias_submount_rw_wrong_root(self):
        source="masqelec-cloud-projection-test"
        root="/run/test"
        line=f"42 1 0:57 / {root} ro,nosuid,nodev,noexec - fuse {source} ro"
        verify=lambda raw: runtime.descriptor_from_mountinfo(raw,root,source,self.request["native"])
        self.assertEqual(verify(line)["mount_id"],42)
        for bad in (line.replace("ro,nosuid","rw,nosuid"),
                    line.replace("0:57 / ","0:57 /alias "),
                    line+"\n"+line.replace(root,"/alias"),
                    line+"\n"+line.replace(root,root+"/child"),
                    line+"\n"+line):
            with self.assertRaises(mixed.Denied): verify(bad)
