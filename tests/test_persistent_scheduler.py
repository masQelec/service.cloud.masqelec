"""Cloud schedule regressions. All state, clocks and operations are local fixtures."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

from lib import firmware_cycle, firmware_version, persistent_scheduler, storage_retry


class PersistentSchedulerTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / "schedule"
        self.now = 100
        self.utc = 10000
        self.state = self.root / "state.json"

    def schedule(self, process="1:100", boot="a", version="1", **options):
        return persistent_scheduler.Schedule(
            self.root, boot, process, version, clock=lambda: self.now,
            wall=lambda: self.utc, **options,
        )

    def already_done(self):
        raise AssertionError("unexpected duplicate operation")

    def test_same_boot_kodi_addon_and_daemon_restart(self):
        self.assertEqual(self.schedule().start, "boot")
        self.assertEqual(self.schedule().start, "addon_restart")
        self.assertEqual(self.schedule("2:101").start, "kodi_restart")
        self.assertEqual(self.schedule("3:102", owner="daemon").start, "daemon_restart")

    def test_expiry_and_clock_steps_in_same_boot(self):
        self.assertEqual(self.schedule().run("scan", 3600, {}, lambda: True), "SUCCESS")
        for clock in (42, 9_000_000_000):
            self.utc = clock
            self.assertEqual(self.schedule("2:100").run("scan", 3600, {}, self.already_done), "NOT_DUE")
        self.now += 3600
        self.assertEqual(self.schedule("3:100").run("scan", 3600, {}, lambda: True), "SUCCESS")

    def test_boot_bound_report_and_regular_interval_across_boot(self):
        schedule = self.schedule()
        schedule.run("scan", 300, {}, lambda: True)
        schedule.run("report", 0, {}, lambda: True, once_per_boot=True, cooldown=0)
        self.now = 5
        self.utc += 60
        schedule = self.schedule("2:2", boot="b")
        self.assertEqual(schedule.start, "boot")
        self.assertEqual(schedule.run("scan", 300, {}, self.already_done), "NOT_DUE")
        self.assertEqual(schedule.run("report", 0, {}, lambda: True, once_per_boot=True), "SUCCESS")

    def test_scope_config_and_version_invalidate_only_as_needed(self):
        schedule = self.schedule()
        schedule.run("a", 600, "MASTER", lambda: True)
        self.now += 10
        self.assertEqual(schedule.run("a", 600, "CLIENT", lambda: True), "SUCCESS")
        self.now += 10
        update = self.schedule(version="2")
        self.assertEqual(update.start, "update")
        self.assertEqual(update.run("a", 600, "CLIENT", lambda: True), "SUCCESS")

    def test_failure_retains_last_success_and_durable_pending(self):
        schedule = self.schedule()
        schedule.run("scan", 10, {}, lambda: True)
        self.now += 10
        defer = persistent_scheduler.Deferred("no_storage")
        schedule.run("scan", 10, {}, lambda: defer)
        task = json.loads(self.state.read_text())["tasks"]["scan"]
        self.assertEqual(task["status"], "pending")
        self.assertEqual(task["last_success"]["mono"], 100)
        self.assertEqual(task["reason"], "no_storage")
        self.assertEqual(self.schedule().run("scan", 10, {}, self.already_done), "PENDING")
        self.now += 30
        self.assertEqual(self.schedule().run("scan", 10, {}, lambda: True), "SUCCESS")

    def test_first_periodic_run_can_be_deferred_across_kodi_restart(self):
        options = dict(initial_delay=3600)
        status = self.schedule().run("scan", 3600, 1, self.already_done, **options)
        self.assertEqual(status, "NOT_DUE")
        self.now += 3599
        self.assertEqual(self.schedule("2:102").run("scan", 3600, 1, self.already_done, **options), "NOT_DUE")
        self.now += 1
        self.assertEqual(self.schedule().run("scan", 3600, 1, lambda: True, **options), "SUCCESS")

    def test_interruption_preserves_intent_without_permanent_dispatch_lock(self):
        self.schedule()
        code = ("from lib.persistent_scheduler import Schedule\n"
                "import os, sys\n"
                "Schedule(sys.argv[1], 'a', 'child', '1', clock=lambda: 100).run("
                "'scan', 3600, 1, lambda: os._exit(37))")
        completed = subprocess.run([sys.executable, "-c", code, str(self.root)], check=False)
        self.assertEqual(completed.returncode, 37)
        self.assertEqual(json.loads(self.state.read_text())["tasks"]["scan"]["status"], "running")
        self.assertEqual(self.schedule().run("scan", 3600, 1, lambda: True), "SUCCESS")

    def test_two_schedule_instances_dispatch_once_and_pace_pending(self):
        first = self.schedule()
        second = self.schedule("2:100")
        second_action = Mock(return_value=True)

        def action():
            self.assertEqual(second.run("other", 60, {}, second_action), "BUSY")
            return True

        first.run("scan", 3600, {}, action)
        self.assertEqual(second.run("other", 60, {}, second_action), "BUSY")
        second_action.assert_not_called()
        self.now += 10
        self.assertEqual(second.run("other", 60, {}, second_action), "SUCCESS")

    def test_corrupt_state_recovers_unknown_schema_is_preserved(self):
        self.schedule()
        self.state.write_text('{"schema":1,"tasks":')
        report = Mock()
        self.assertEqual(self.schedule(report=report).run("scan", 3600, 1, lambda: True), "SUCCESS")
        report.assert_called_once()
        future = '{"schema":2, "record":"future"}'
        self.state.write_text(future)
        with self.assertRaises(persistent_scheduler.StateError):
            self.schedule()
        self.assertEqual(self.state.read_text(), future)

    def test_failed_atomic_write_leaves_prior_state(self):
        schedule = self.schedule()
        data = self.state.read_bytes()
        with patch.object(persistent_scheduler, "_replace_private", side_effect=OSError), \
                self.assertRaises(persistent_scheduler.StateError):
            schedule.run("scan", 100, 1, self.already_done)
        self.assertEqual(self.state.read_bytes(), data)

    def test_identical_observations_and_unexpired_task_do_not_write(self):
        schedule = self.schedule()
        schedule.checkpoint("presence", "ABSENT")
        schedule.run("scan", 3600, 1, lambda: True)
        stamp = self.state.stat().st_mtime_ns
        self.now += 60
        schedule.checkpoint("presence", "ABSENT")
        self.assertEqual(schedule.run("scan", 3600, 1, self.already_done), "NOT_DUE")
        self.assertEqual(self.state.stat().st_mtime_ns, stamp)
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.root.stat().st_mode & 0o777, 0o700)

    def test_storage_retry_after_and_reconnect_survive_restart(self):
        first = self.schedule()
        worker = storage_retry.Retry(clock=lambda: self.now)
        checkpoint = lambda sample: first.checkpoint("storage_retry", sample)
        worker.tick(True, lambda: storage_retry.Result("HTTP_429", 47), checkpoint=checkpoint)
        self.now += 5
        worker.tick(False, self.already_done, checkpoint=checkpoint)
        current = self.schedule("2:101")
        saved = current.checkpoint("storage_retry", independent=True)
        worker = storage_retry.Retry(clock=lambda: self.now)
        worker.restore(saved, same_boot=True, age=current.elapsed(saved))
        self.assertEqual(worker.tick(True, self.already_done), "WAIT_RETRY")
        self.now += 42
        self.assertEqual(worker.tick(True, lambda: storage_retry.Result("COMPLETE")), "COMPLETE")

    def test_storage_retry_after_survives_reboot_and_clock_reversal(self):
        first = self.schedule()
        worker = storage_retry.Retry(clock=lambda: self.now)
        worker.tick(True, lambda: storage_retry.Result("HTTP_503", 60),
                    checkpoint=lambda sample: first.checkpoint("storage_retry", sample))
        self.now = 7
        self.utc -= 500
        current = self.schedule(boot="b", version="2")
        saved = current.checkpoint("storage_retry", independent=True)
        worker = storage_retry.Retry(clock=lambda: self.now)
        worker.restore(saved, same_boot=False, age=current.elapsed(saved, across_boot=True))
        self.assertEqual(worker.tick(True, self.already_done), "WAIT_RETRY")
        self.now += 60
        self.assertEqual(worker.tick(True, lambda: storage_retry.Result("COMPLETE")), "COMPLETE")

    def test_firmware_discovery_only_persists_verified_completion(self):
        def cycle(process):
            adapter = object.__new__(firmware_cycle.FirmwareCycle)
            adapter.next_discovery = 0
            adapter.now = lambda: self.now
            adapter.aborted = lambda: False
            adapter.local_context = lambda: (firmware_version.FirmwareIdentity("21.3.5"), "2.3.36")
            adapter.discovery_schedule = self.schedule(process).run
            adapter.discover_release = Mock(side_effect=[
                firmware_cycle.CycleResult(firmware_cycle.DEFERRED_REMOTE),
                firmware_cycle.CycleResult(firmware_version.UP_TO_DATE),
            ])
            return adapter

        adapter = cycle("1:100")
        self.assertEqual(adapter.discover().status, firmware_cycle.DEFERRED_REMOTE)
        self.now += firmware_cycle.REMOTE_RETRY_SECONDS
        self.assertEqual(adapter.discover().status, firmware_version.UP_TO_DATE)
        self.now += 10
        adapter = cycle("2:100")
        self.assertEqual(adapter.discover().status, firmware_cycle.DEFERRED_INTERVAL)
        adapter.discover_release.assert_not_called()
