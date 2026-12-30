"""Integration of the R46 worker with real scheduling and admission checks."""
import ast
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import time
from tempfile import TemporaryDirectory
from threading import Lock, Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from lib import backend_owner, cloud_daemon, constants, gaming, gaming_slot3_runtime, persistent_scheduler
from lib import gaming_mixed, pvr_http, quiesce, storage_retry
from lib import rclone_runtime_update as runtime
from lib import rclone_two_mount_boot_guard as guard
from lib import rclone_two_mount_journal as journal
from lib import rclone_two_mount_kodi_idle as kodi_idle
from lib import rclone_two_mount_rollout as rollout
from lib import rclone_two_mount_writer_fence as fence
from lib import tvheadend_activity as tvh
from lib import tvheadend_platform

ADDON = Path(__file__).resolve().parents[1] / "service.cloud.masqelec"
FUNCTIONS = {"_rclone_runtime_worker", "_plan", "_serialized_storage_worker", "_catalog_apply_idle"}


def load_worker(addon, *, kodi, schedule, log):
    """Load unchanged functions from service.py without booting Kodi."""
    source = addon / "service.py"
    tree = ast.parse(source.read_bytes(), filename=str(source))
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                 and node.name in FUNCTIONS]
    scope = {
        "_schedule": schedule, "_LIBRARY_LOCK": Lock(), "_PVR_LOCK": Lock(),
        "_backend": backend_owner.ADDON, "backend_owner": backend_owner,
        "xbmc": kodi, "log_utils": SimpleNamespace(state=log),
        "device_utils": SimpleNamespace(get_device_role=lambda: "MASTER"),
        "cloud_daemon": cloud_daemon, "constants": constants, "quiesce": quiesce,
        "persistent_scheduler": persistent_scheduler, "subprocess": subprocess, "storage_retry": storage_retry,
        "rclone_two_mount_kodi_idle": kodi_idle, "rclone_two_mount_writer_fence": fence,
        "rclone_two_mount_rollout": rollout,
    }
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(source), "exec"), scope)
    return scope["_rclone_runtime_worker"]


class Kodi:
    def __init__(self):
        self.playing = False
        self.scanning = False
        self.bad_rpc = False

    def abortRequested(self):
        return False

    def Monitor(self):
        return self

    def Player(self):
        return self

    def isPlaying(self):
        return self.playing

    def getCondVisibility(self, name):
        return ((name == "Player.Playing" and self.playing)
                or (name == "Library.IsScanningVideo" and self.scanning))

    def executeJSONRPC(self, raw):
        request = json.loads(raw)
        assert request["method"] == "Player.GetActivePlayers"
        if self.bad_rpc:
            return "{}"
        return json.dumps({"jsonrpc": "2.0", "id": request["id"],
                           "result": [{"playerid": 1}] if self.playing else []})


class RuntimeWorkerTest(unittest.TestCase):
    def apply_patch(self, module, name, value):
        patcher = patch.object(module, name, value)
        self.addCleanup(patcher.stop)
        patcher.start()

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.admission = self.root / "quiesce"
        self.admission.mkdir(mode=0o700)
        self.runtime = self.root / "runtime"
        self.runtime.mkdir(mode=0o700)
        # Exercise the interrupted cutover path, which uses the same idle gate
        # as first activation. Intercept only the destructive rollback boundary.
        journal._replace_private(self.runtime / "state", b"switching\n")
        runtime.install_entry(self.runtime / "previous", content=b"#!/bin/sh\nexit 0\n")
        self.boot = "fixture-boot"
        self.schedule = persistent_scheduler.Schedule(self.root / "schedule", self.boot, "test", "2.3.37")
        self.kodi = Kodi()
        self.logs = []
        self.after_gate = []
        self.tvh_reads = []
        self.during_tvh = lambda: None
        self.tvh_response = {"current_time": 1000, "subscription_count": 0, "connection_count": 0,
                             "activities": {key: 0 for key in ("dvr", *tvh.BACKGROUND_KEYS)}}
        test = self

        class Tvheadend(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                test.tvh_reads.append(self.path)
                test.during_tvh()
                if self.path != "/api/status/activity":
                    self.send_error(404)
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(test.tvh_response).encode())

        server = ThreadingHTTPServer(("127.0.0.1", 0), Tvheadend)
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.apply_patch(pvr_http, "TVH_HTTP_PORT", server.server_port)
        self.apply_patch(pvr_http, "TVH_AUTH_FILE", self.root / "no-auth")
        self.apply_patch(pvr_http, "_TVH_HTTP_AUTH_CACHE", None)
        self.apply_patch(quiesce, "ROOT", self.admission)
        self.apply_patch(quiesce.operation.__wrapped__, "__defaults__", (self.admission,))
        self.apply_patch(fence, "FENCE_PARENT", str(self.root / "writers"))
        txn = self.root / "txn" / rollout.CANDIDATE_ID
        txn.mkdir(mode=0o700, parents=True)
        journal._replace_private(txn / "phase.json", journal._state_bytes("active"))
        state = self.root / "mode.json"
        state.write_text(json.dumps({"schema": 1, "layout": rollout.LAYOUT, "state": "active",
                                     "candidate_id": rollout.CANDIDATE_ID}))
        self.apply_patch(guard, "TXN_PARENT", str(txn.parent))
        self.apply_patch(guard, "CLIENT_TXN_PARENT", str(self.root / "client-txn"))
        self.apply_patch(guard, "LEGACY_TXN_PARENT", str(self.root / "legacy-txn"))
        self.apply_patch(guard.recovery_required, "__kwdefaults__",
                         dict(guard.recovery_required.__kwdefaults__, parent=str(txn.parent), state_path=str(state)))
        self.apply_patch(rollout.mode, "__defaults__", (False, str(state)))
        self.apply_patch(rollout, "STATE_PATH", str(state))
        # Catalog refresh has its own integration tests; do not touch the real
        # catalog, network or credentials from the runtime-worker fixture.
        self.apply_patch(gaming_mixed, "refresh", lambda *args, **kwargs: None)
        self.apply_patch(runtime, "ROOT", self.runtime)
        self.apply_patch(storage_retry, "link_available", lambda: True)
        self.apply_patch(runtime, "BINARY", self.root / "rclone")
        self.apply_patch(gaming_slot3_runtime, "PROFILE", self.runtime / "gaming")
        self.apply_patch(runtime, "tick", partial(runtime.tick, root=self.runtime, binary=self.root / "rclone"))
        self.apply_patch(tvheadend_platform, "detect", lambda: tvheadend_platform.detect_from_text(
            'ID=coreelec\nVERSION_ID=21.3.5\nCOREELEC_ARCH=Amlogic-ng.arm\n'))
        def legacy_unit_active(unit):
            self.assertIn(unit, rollout.LEGACY_SERVICES)
            return False

        self.apply_patch(runtime, "active", legacy_unit_active)
        self.apply_patch(runtime, "restore", self.record_cut_boundary)

    def record_cut_boundary(self, binary, backup, receipt, stop_gaming):
        self.assertTrue(quiesce.active_work(self.admission, time.monotonic()))
        self.after_gate.append(receipt)
        return "ROLLED_BACK"

    def run_worker(self):
        worker = load_worker(ADDON, kodi=self.kodi, schedule=self.schedule,
                             log=lambda *args, **kwargs: self.logs.append(args))
        worker(self.kodi)
        with self.schedule.edit() as state:
            return state.get("tasks", {}).get("rclone_runtime")

    def assert_blocked(self, reason="deferred_activity"):
        self.assertEqual(self.run_worker()["reason"], reason)
        self.assertEqual(self.after_gate, [])
        self.assertEqual(runtime.state(self.runtime), "switching")

    def test_idle_reaches_transaction_boundary_under_fence(self):
        self.assertEqual(self.run_worker()["status"], "success")
        self.assertEqual(self.tvh_reads, ["/api/status/activity"])
        self.assertEqual(self.after_gate, [self.runtime / "state"])

    def test_missing_rollback_blocks_recovery(self):
        (self.runtime / "previous").unlink()
        self.assert_blocked("blocked_rollback_unavailable")
        self.assertEqual(self.tvh_reads, [])

    def test_kodi_playback_blocks(self):
        self.kodi.playing = True
        self.assert_blocked()
        self.assertEqual(self.tvh_reads, [])

    def test_kodi_scan_blocks(self):
        self.kodi.scanning = True
        self.assert_blocked()

    def test_kodi_job_started_during_recording_check_blocks(self):
        self.during_tvh = lambda: quiesce.kodi_job("scan", self.admission)
        self.assert_blocked()
        self.assertTrue(quiesce.has_kodi_jobs(self.admission))

    def test_upcoming_recording_blocks(self):
        self.tvh_response["activities"]["dvr"] = 1100
        self.assert_blocked()
        self.assertEqual(self.tvh_reads, ["/api/status/activity"])

    def test_active_recording_blocks(self):
        self.tvh_response["activities"]["dvr"] = 999
        self.assert_blocked()

    def test_active_game_blocks_at_admission(self):
        quiesce.write_state(self.admission, gaming.SESSION, {"mode": "GAMING", "boot_id": self.boot})
        self.assertEqual(cloud_daemon.operating_mode(self.admission, self.boot), "GAMING")
        self.assert_blocked("deferred_writer_busy")

    def test_quiesce_blocks_at_admission(self):
        token = "1" * 32
        with quiesce.service(self.admission):
            quiesce.request(token, self.admission)
            self.assert_blocked("deferred_writer_busy")

    def test_quiesce_requested_during_tvheadend_check_blocks(self):
        token = "2" * 32
        self.during_tvh = lambda: quiesce.request(token, self.admission)
        with quiesce.service(self.admission):
            self.assert_blocked()

    def test_incomplete_tvheadend_response_blocks(self):
        self.tvh_response = {}
        self.assert_blocked()

    def test_invalid_kodi_response_blocks(self):
        self.kodi.bad_rpc = True
        self.assert_blocked()

    def test_corrupt_kodi_job_blocks(self):
        journal._replace_private(self.admission / "kodi-job-bad", b"invalid")
        self.assert_blocked("blocked_runtime_maintenance")

    def test_memory_scheduler_blocks(self):
        self.schedule = persistent_scheduler.Schedule(None, self.boot, "test", "2.3.37")
        self.assertIsNone(self.run_worker())
        self.assertIn("planificador persistente", self.logs[-1][1])
        self.assertEqual(self.after_gate, [])

    def test_writer_fence_contention_blocks(self):
        with fence.hold():
            self.assert_blocked("deferred_writer_busy")

    def test_pending_storage_recovery_blocks(self):
        archive = Path(guard.TXN_PARENT) / guard.ARCHIVE_PENDING
        journal._replace_private(archive, b"pending")
        self.assert_blocked("blocked_normalization_pending")

    def test_active_runtime_dispatches_real_slot_maintenance(self):
        journal._replace_private(self.runtime / "state", b"active\n")
        journal._replace_private(self.runtime / "enable", b"NG\n")
        generation = self.runtime / runtime.GENERATION
        generation.mkdir(mode=0o700)
        for name in runtime.NAMES:
            runtime.install_entry(generation / name, content=b"#!/bin/sh\nexit 0\n")
        # This test checks slot dispatch, not the physical multimedia FUSE health.
        self.apply_patch(runtime, "media_healthy", lambda expected: expected == generation / "rclone")
        runtime.install_entry(self.root / "rclone", content=runtime.launcher(generation))
        self.assertEqual(self.run_worker()["status"], "success")
        self.assertIn("GamingCloud desactivado", self.logs[-1][1])
        with self.schedule.edit() as state:
            self.assertEqual(state["tasks"]["gaming_slot3"]["status"], "success")
        self.assertEqual(self.after_gate, [])

    def test_slot3_independent_of_library_pvr_and_media_mounts(self):
        journal._replace_private(self.runtime / "state", b"active\n")
        journal._replace_private(self.runtime / "enable", b"NG\n")
        generation = self.runtime / runtime.GENERATION
        generation.mkdir(mode=0o700)
        for name in runtime.NAMES:
            runtime.install_entry(generation / name, content=b"#!/bin/sh\nexit 0\n")
        runtime.install_entry(self.root / "rclone", content=runtime.launcher(generation))
        self.apply_patch(runtime, "media_healthy", lambda *a: False)
        calls = []
        def slot_tick(role, idle, link):
            self.assertTrue(idle())
            self.assertTrue(quiesce.active_work(self.admission, time.monotonic()))
            calls.append(role)
            return "GAMING_VIEW_RO"
        self.apply_patch(gaming_slot3_runtime, "tick", slot_tick)
        worker = load_worker(ADDON, kodi=self.kodi, schedule=self.schedule,
                             log=lambda *args, **kwargs: self.logs.append(args))
        # Even pending multimedia migration cannot block the independent account.
        journal._replace_private(Path(guard.TXN_PARENT) / guard.ARCHIVE_PENDING, b"pending")
        with worker.__globals__["_LIBRARY_LOCK"], worker.__globals__["_PVR_LOCK"]:
            worker(self.kodi)
        self.assertEqual(calls, ["MASTER"])
        self.assertEqual(self.tvh_reads, [])
        with self.schedule.edit() as state:
            self.assertEqual(state["tasks"]["gaming_slot3"]["status"], "success")
