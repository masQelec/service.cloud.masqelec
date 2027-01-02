"""K2-B–K6: real dispatcher/framing with an isolated reservation fixture.

Kernel/device ownership remains covered separately by the privileged lab.
"""
import time
from types import SimpleNamespace
from threading import Event
from unittest import TestCase
from unittest.mock import patch, Mock

from lib import gaming_native_protocol as protocol, gaming_native_runtime as runtime
from lib import gaming_squashfs_runtime as sr, gaming_native_provider as provider
from lib import gaming_arcade_runtime as arcade, gaming_ipc as ipc
from lib import gaming_mixed as mixed, quiesce as q, native_port_manifest as native
import test_r26_native_owner as owner_fixture
import test_gaming_ipc as wire_fixture
from test_gaming_ipc import request


class Runtime(TestCase):
    def setUp(self):
        owner_fixture.OwnerTests.setUp(self)
        self.owner.profile = self.root
        self.request["extensions"] = list(protocol.SQUASH_EXTENSIONS)
        self.controller.require_native_view = True
        self.owner.pin.return_value["native_selection"] = self.request["native"]
        self.worker = arcade.Worker()
        self.addCleanup(self.worker.close)
        self.controller.worker = self.worker
        self.body = {"image": {"path": "ports/test.squashfs", "bytes": 4096},
                     "verity": {"tree_bytes": 4096}}
        binding = patch.object(sr, "bind", return_value=SimpleNamespace(
            body=native.canonical(self.body), descriptor=b"fixture"))
        binding.start()
        self.addCleanup(binding.stop)
        factory = patch.object(provider, "factory", return_value=self.controller)
        factory.start()
        self.addCleanup(factory.stop)
        self.dispatcher = ipc.native_dispatcher("2.3.43")
        self.addCleanup(self.dispatcher.arcade_worker.close)
        self.client = wire_fixture.TransportTests.pair(self)
        self.exchange(self.client, request())

    exchange = wire_fixture.TransportTests.exchange

    def rpc(self, op, **extra):
        data = dict(self.request, **extra)
        data.pop("operation")
        return self.exchange(self.client, request(protocol.VERSION, op, **data))["response"]

    def wait_worker(self):
        self.worker.thread.join(3)
        self.assertFalse(self.worker.busy())

    def test_wire_lifecycle_and_downgrade(self):
        result = self.exchange(self.client, request(protocol.VERSION, "capabilities",
                               version=protocol.VERSION, extensions=protocol.SQUASH_EXTENSIONS))["response"]
        self.assertEqual(result["native_limits"]["integrity"], ["DM_VERITY"])
        entered, unblock = Event(), Event()
        def start(rid, *, cancelled):
            state = q.read_state(self.root, mixed.GAME)
            sr.Progress(self.owner, state, 4096, 4096).publish(force=True, bytes_verified=1024)
            entered.set()
            if not unblock.wait(3):
                raise ValueError("fixture timeout")
            self.assertFalse(cancelled())
        self.projection.start.side_effect = start
        submit = self.worker.submit_job
        def submit_after_progress(job, fence):
            submit(job, fence)
            # Force worker progress before submit returns: the initial reply
            # must not reread it against a pre-binding descriptor snapshot.
            self.assertTrue(entered.wait(2))
        try:
            with patch.object(self.worker, "submit_job", side_effect=submit_after_progress):
                initial = self.rpc("prepare")
            self.assertEqual(initial["result"], "PREPARING", initial)
            self.assertEqual(initial["progress"]["phase"], "VALIDATING")
            self.assertTrue(entered.wait(2))
            self.assertEqual(self.rpc("status")["progress"]["bytes_verified"], 1024)
            self.assertEqual(self.rpc("handoff")["result"], "BLOCKED")
            self.assertEqual(self.rpc("status", extensions=[protocol.EXTENSION])["result"], "BLOCKED")
        finally:
            unblock.set()
        self.wait_worker()
        self.assertEqual(self.rpc("status")["result"], "PREPARED")
        self.assertEqual(self.rpc("handoff")["result"], "OFFERED")
        self.unit = ("RUNNING", "abc")
        self.assertEqual(self.rpc("attach")["result"], "RUNNING")
        self.assertEqual(self.rpc("release")["reason"], "GAME_EXIT_UNVERIFIED")
        self.unit = ("EXITED", "abc")
        self.assertEqual(self.rpc("release")["result"], "RELEASED")
        self.assertEqual(self.rpc("status")["result"], "RELEASED")

    def test_exit_proof_atomic_with_revocation_before_stop(self):
        self.assertEqual(self.rpc("prepare")["result"], "PREPARING")
        self.wait_worker()
        self.assertEqual(self.rpc("handoff")["result"], "OFFERED")
        self.unit = ("RUNNING", "a"*32)
        self.assertEqual(self.rpc("attach")["result"], "RUNNING")
        worker_state = q.read_state(self.root, mixed.GAME)
        self.assertEqual(self.rpc("release")["reason"], "GAME_EXIT_UNVERIFIED")
        self.assertNotIn("native_release_proof", q.read_state(self.root, mixed.GAME))
        self.unit = ("EXITED", "a"*32)
        def stop(rid):
            row = q.read_state(self.root, mixed.GAME)
            self.assertTrue(row["native_revoked"])
            self.assertEqual(row["native_release_proof"]["reservation"], rid)
            # The worker must not ask systemd for a second proof during stop.
            with patch.object(self.owner, "probe", side_effect=AssertionError("second probe")):
                for read in (False, True):
                    with self.assertRaises(runtime.OrderlyRelease):
                        runtime.guard(self.owner, worker_state, read=read)
            for changed in (
                dict(row, native_release_proof=None),
                dict(row, reservation="foreign"),
                dict(row, squashfs_digest="foreign"),
                dict(row, native_revoked=False),
                dict(row, native_release_proof=dict(row["native_release_proof"],
                                                     exit_invocation="b"*32)),
                dict(row, native_release_proof=dict(row["native_release_proof"],
                                                     verified_at=row["expires_at"])),
            ):
                self.assertFalse(runtime.release_proven(self.owner, changed, worker_state))
        self.projection.stop.side_effect = stop
        self.assertEqual(self.rpc("release")["result"], "RELEASED")

    def test_cancel_while_preparing(self):
        entered, unblock = Event(), Event()
        def start(rid, *, cancelled):
            entered.set()
            unblock.wait(3)
            if cancelled():
                raise ValueError("PREPARATION_CANCELLED")
        self.projection.start.side_effect = start
        try:
            self.assertEqual(self.rpc("prepare")["result"], "PREPARING")
            self.assertTrue(entered.wait(2))
            self.assertEqual(self.rpc("cancel")["reason"], "NATIVE_RECOVERY_PENDING")
            self.assertTrue(q.read_state(self.root, mixed.GAME)["native_revoked"])
        finally:
            unblock.set()
        self.wait_worker()
        result = self.rpc("status")
        self.assertEqual(result["result"], "CANCELLED")
        self.assertEqual(result["reason"], "PREPARATION_CANCELLED")

    def test_failure_retains_fence_on_uncertain_cleanup(self):
        self.projection.start.side_effect = ValueError("USB_REQUIRED")
        self.projection.absent.side_effect = [True, False]
        self.assertEqual(self.rpc("prepare")["result"], "PREPARING")
        self.wait_worker()
        self.assertTrue(q.read_state(self.root, mixed.GAME)["native_revoked"])
        self.assertEqual(self.rpc("status")["result"], "BLOCKED")

    def test_progress_does_not_repeat_disk_writes(self):
        state = dict(self.request, squashfs_digest="d"*64)
        clock = Mock(side_effect=[0, .1, .6, 1.2])
        p = sr.Progress(self.owner, state, 4096, 1024, clock=clock)
        with patch.object(q, "write_state") as write:
            p.publish(force=True)
            p.publish(bytes_verified=1024)
            p.publish()
            p.publish()
        self.assertEqual(write.call_count, 2)

    def test_vfs_profile_rejects_duplicate_and_wrong_cache(self):
        profile = dict(read_chunk_mib=4, read_streams=4, read_ahead_mib=16)
        argv = ["rclone", "--cache-dir=/cache", "--vfs-cache-mode=full",
                "--vfs-cache-max-size=6G", "--vfs-cache-min-free-space=4G",
                "--vfs-cache-max-age=720h", "--vfs-cache-poll-interval=10s",
                "--vfs-read-chunk-size=4M", "--vfs-read-chunk-streams=4",
                "--vfs-read-ahead=16M", "--buffer-size=8M"]
        sr.check_profile(argv, "/cache", profile)
        for args in (argv+["--vfs-cache-mode=full"], argv[:-1]):
            with self.assertRaisesRegex(ValueError, "VFS_PROFILE"):
                sr.check_profile(args, "/cache", profile)

    def test_media_unknown_pauses(self):
        with patch.object(sr.subprocess, "run", side_effect=OSError("unavailable")):
            self.assertFalse(sr.Activity().media_idle())

    def test_legacy_dispatch_cannot_grant_squashfs(self):
        # The unaffiliated legacy entrypoint is not the daemon.
        response = mixed.handle_request(dict(self.request, operation="capabilities"))
        self.assertEqual(response["result"], "BLOCKED")

    def test_historical_recovery_only_removes_matching_absent_lease(self):
        from contextlib import ExitStack
        from lib import gaming_squashfs_adaptive as adaptive
        self.owner.profile = self.root
        cache = self.root/sr.CACHE
        cache.mkdir(mode=0o700)
        ledger = cache/".masqelec-reservation"
        ledger.mkdir(mode=0o700)
        rid = self.request["reservation"]
        record = adaptive.reservation_record(sr.token(rid), "d"*64, 4096,
                                             8192, 0, "/remote/test")
        q.write_state(ledger, adaptive.RECORD, record)
        with patch.object(sr, "kernel_identity_absent", return_value=True), \
                patch.object(sr.volumes, "absent", return_value=False):
            with ExitStack() as stack, self.assertRaisesRegex(ValueError, "RECOVERY_REQUIRED"):
                sr.historical_clear(self.owner, rid, stack)
        self.assertEqual(q.read_state(ledger, adaptive.RECORD), record)
        with patch.object(sr, "kernel_identity_absent", return_value=True), \
                patch.object(sr.volumes, "absent", return_value=True):
            with ExitStack() as stack:
                sr.historical_clear(self.owner, rid, stack)
        self.assertIsNone(q.read_state(ledger, adaptive.RECORD))

    def test_media_gate_with_recording_and_idle(self):
        from lib import tvheadend_activity as tvh
        from lib import rclone_two_mount_early_boot_recovery as recovery
        status = SimpleNamespace(stdout="LoadState=loaded\nActiveState=inactive\nMainPID=0\nJob=0\n")
        with patch.object(sr.subprocess, "run", return_value=status), \
                patch.object(recovery, "kodi_process_absent", return_value=True), \
                patch.object(tvh, "check_tvh_activity", return_value=SimpleNamespace(allowed=False)):
            self.assertFalse(sr.Activity().media_idle())
        with patch.object(sr.subprocess, "run", return_value=status), \
                patch.object(recovery, "kodi_process_absent", return_value=True), \
                patch.object(tvh, "check_tvh_activity", return_value=SimpleNamespace(allowed=True)):
            self.assertTrue(sr.Activity().media_idle())

    def test_oversized_is_usb_required_without_worker_mount(self):
        binding = sr.bind
        self.body["image"]["bytes"] = sr.cache_policy.MAX + 4096
        binding.return_value.body = native.canonical(self.body)
        self.assertEqual(self.rpc("prepare")["result"], "PREPARING")
        self.wait_worker()
        self.assertEqual(self.rpc("status")["result"], "CANCELLED")
        self.assertEqual(self.rpc("status")["reason"], "USB_REQUIRED")
        self.projection.start.assert_not_called()
        self.assertIsNone(q.read_state(self.root, mixed.GAME))
