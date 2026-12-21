from contextlib import nullcontext
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from lib import backend_slot3 as b, backend_owner, cloud_daemon, gaming_slot3_runtime as slot
from lib import gaming_slot3_sync as sync, persistent_scheduler, quiesce, rclone_probe
from lib import rclone_runtime_update as runtime


class SlotTests(unittest.TestCase):
    def setUp(self):
        self.normal = Mock(return_value=True)
        self.role = Mock(return_value="MASTER")
        self.link = Mock(return_value=True)
        self.report = Mock()
        self.worker = b.SlotMaintenance(self.normal, self.role, self.link, self.report)

    def test_existing_worker_reused_under_fence(self):
        with patch.object(runtime, "slot3_ready", return_value=True), \
             patch.object(b.fence, "hold", return_value=nullcontext()) as fence, \
             patch.object(quiesce, "phase", return_value=nullcontext()), \
             patch.object(slot, "tick", return_value="GAMING_VIEW_RO") as tick:
            self.assertTrue(self.worker._cycle())
            fence.assert_called_once()
            tick.assert_called_once_with("MASTER", self.normal, self.link)
            self.report.assert_called_once_with("GAMING_VIEW_RO")

    def test_unknown_role_never_mutates(self):
        self.role.return_value = "UNKNOWN"
        with patch.object(runtime, "slot3_ready", return_value=True), \
             patch.object(b.fence, "hold", return_value=nullcontext()), \
             patch.object(slot, "tick") as tick:
            self.assertEqual(self.worker._cycle().reason, "gaming_role_unavailable")
            tick.assert_not_called()

    def test_busy_or_game_active_never_touches_mounts(self):
        with patch.object(runtime, "slot3_ready", return_value=True), \
             patch.object(b.fence, "hold", side_effect=BlockingIOError), \
             patch.object(slot, "tick") as tick, patch.object(sync, "close") as close:
            self.assertEqual(self.worker._cycle().reason, "deferred_writer_busy")
            self.normal.return_value = False
            self.assertEqual(self.worker._cycle().reason, "gaming_runtime_unavailable")
            tick.assert_not_called()
            close.assert_not_called()

    def test_client_provisions_only_through_existing_worker(self):
        self.role.return_value = "CLIENT"
        with patch.object(runtime, "slot3_ready", return_value=True), \
             patch.object(runtime, "read_flag", return_value=False), \
             patch.object(b.fence, "hold", return_value=nullcontext()), \
             patch.object(quiesce, "phase", return_value=nullcontext()), \
             patch.object(slot, "media_configs", return_value=("one", "two")), \
             patch.object(sync, "enable_client") as enable, \
             patch.object(slot, "tick", return_value="GAMING_VIEW_RO"):
            self.assertTrue(self.worker._cycle())
            enable.assert_called_once_with(slot.fingerprint, ("one", "two"))

    def test_dispatch_only_with_normal_route_and_supported_runtime(self):
        schedule = Mock()
        schedule.path = Path("/fixture")
        with patch.object(runtime, "qualified_ng", return_value=True):
            self.worker.tick(schedule, offline=True)
            self.normal.return_value = False
            self.worker.tick(schedule)
            schedule.run.assert_not_called()
            self.normal.return_value = True
            self.worker.tick(schedule)
            schedule.run.assert_called_once()
            self.assertEqual(schedule.run.call_args.args[0], "gaming_slot3")

    def test_first_eligible_cycle_after_reboot_ignores_previous_mount_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = backend_owner.schedule_path(Path(tmp) / "profile")
            mono, wall = [200.0], [1000.0]

            def schedule(boot, process):
                return persistent_scheduler.Schedule(
                    path, boot, process, "2.3.43", clock=lambda: mono[0],
                    wall=lambda: wall[0], owner="daemon")

            with patch.object(runtime, "qualified_ng", return_value=True), \
                    patch.object(self.worker, "_cycle", return_value=True) as cycle:
                previous = schedule("boot-1", "daemon-1")
                self.assertEqual(self.worker.tick(previous), "SUCCESS")
                mono[0] = 15.0
                wall[0] = 1030.0
                current = schedule("boot-2", "daemon-2")
                self.assertEqual(self.worker.tick(current), "SUCCESS")
                self.assertEqual(cycle.call_count, 2)
                mono[0] += 60
                wall[0] += 60
                attached = schedule("boot-2", "daemon-3")
                self.assertEqual(self.worker.tick(attached), "NOT_DUE")
                mono[0] += 240
                wall[0] += 240
                self.assertEqual(self.worker.tick(attached), "SUCCESS")
                self.assertEqual(cycle.call_count, 3)

    def test_new_boot_preserves_retry_backoff_within_that_boot(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = backend_owner.schedule_path(Path(tmp) / "profile")
            mono, wall = [200.0], [1000.0]

            def schedule(boot):
                return persistent_scheduler.Schedule(
                    path, boot, "p", "2.3.43", clock=lambda: mono[0],
                    wall=lambda: wall[0], owner="daemon")

            with patch.object(runtime, "qualified_ng", return_value=True), \
                    patch.object(self.worker, "_cycle", return_value=persistent_scheduler.Deferred(
                        "gaming_network_unavailable")) as cycle:
                self.assertEqual(self.worker.tick(schedule("boot-1")), "PENDING")
                mono[0], wall[0] = 5.0, 1001.0
                current = schedule("boot-2")
                self.assertEqual(self.worker.tick(current), "PENDING")
                self.assertEqual(self.worker.tick(current), "PENDING")
                self.assertEqual(cycle.call_count, 2)
                mono[0] += 60
                wall[0] += 60
                self.assertEqual(self.worker.tick(current), "PENDING")
                self.assertEqual(cycle.call_count, 3)

    def test_slot3_mount_uses_bounded_metadata_cache_without_payload_preload(self):
        args = slot.mount_args()
        self.assertIn("--read-only", args)
        self.assertEqual(args[args.index("--dir-cache-time") + 1], "5m")
        self.assertEqual(args[args.index("--poll-interval") + 1], "1m")
        self.assertNotIn("--vfs-cache-mode", args)
        self.assertNotIn("--rc", args)
        self.assertEqual(args[3], slot.plan.GAMING_ROOT)

    def test_shutdown_only_closes_publisher(self):
        with patch.object(sync, "close") as close, patch.object(slot, "stop") as stop:
            self.worker.close()
            close.assert_called_once()
            stop.assert_not_called()

    def test_pure_probe_reuses_committed_rclone_and_reports_only_code(self):
        for rc, stderr, expected in ((0, b"", "ok"), (1, b"HTTP 429", "rate_limited"),
                                      (1, b"unclassified", "unavailable")):
            with patch.object(rclone_probe.subprocess, "run",
                              return_value=subprocess.CompletedProcess([], rc, stderr=stderr)) as run:
                self.assertEqual(slot.probe(Path("/fixture/account")), expected)
                self.assertEqual(run.call_args.args[0][0], str(runtime.BINARY))
                self.assertIn("--config", run.call_args.args[0])
        with patch.object(rclone_probe.subprocess, "run") as run:
            self.assertEqual(rclone_probe.probe("../invalid", "/fixture", lambda: "rclone"), "unavailable")
            run.assert_not_called()

    def test_fresh_interpreter_imports_slot_without_kodi(self):
        source = "import sys; from lib import gaming_slot3_sync, backend_slot3; assert not any(n.startswith('xbmc') for n in sys.modules)"
        subprocess.run([sys.executable, "-c", source], check=True)

    def test_daemon_slot_dispatch_independent_of_catalog_and_skips_gaming(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "run"
            root.mkdir(mode=0o700)
            path = backend_owner.schedule_path(Path(tmp) / "profile")
            worker = cloud_daemon.Daemon(path, root, "boot", "fixture", observe=lambda _: {
                "route": "AVAILABLE", "presence": "PRESENT"}, log=Mock())
            worker.schedule = persistent_scheduler.Schedule(path, "boot", "p", "fixture")
            worker.slot = Mock()
            worker.slot_pool = Mock()
            worker.slot_pool.submit.return_value = Mock()
            worker.slot_pool.submit.return_value.done.return_value = False
            with patch.object(cloud_daemon, "operating_mode", return_value="GAMING"):
                worker.tick()
            worker.slot_pool.submit.assert_not_called()
            with patch.object(cloud_daemon, "operating_mode", return_value="NORMAL"):
                worker.tick()
                worker.tick()
            worker.slot_pool.submit.assert_called_once_with(worker.slot.tick, worker.schedule, offline=False)


if __name__ == "__main__":
    unittest.main()
