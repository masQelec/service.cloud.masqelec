"""Existing committed multimedia recovery with no real systemd or network."""
from contextlib import ExitStack, nullcontext
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from lib import backend_media as b, gaming, persistent_scheduler, quiesce
from lib import rclone_runtime_update as r, tvheadend_activity as tvh


class MediaTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.normal = Mock(return_value=True)
        self.absent = Mock(return_value=True)
        self.api = Mock()
        self.media = b.MediaMaintenance(self.normal, lambda: True,
                                         absent=self.absent, api_get=self.api)
        stack.enter_context(patch.object(r, "qualified_ng", return_value=True))
        stack.enter_context(patch.object(r, "slot3_ready", return_value=True))
        stack.enter_context(patch.object(b.rollout, "mode", return_value="active"))
        stack.enter_context(patch.object(r, "active", return_value=False))
        self.maintenance = stack.enter_context(patch.object(r, "maintain_committed_media",
                                                           return_value="RECOVERED_ACTIVE"))
        self.guard = stack.enter_context(patch.object(b.fence, "run_serialized",
                    side_effect=lambda fn, **kw: (fn(), "EXECUTED")[1]))

    def test_existing_repair_engine_under_common_writer(self):
        self.assertTrue(self.media._cycle())
        self.maintenance.assert_called_once_with(r.ROOT / r.GENERATION / "rclone",
                                                 self.media.idle)
        self.guard.assert_called_once()

    def test_normal_absence_and_committed_runtime_required(self):
        self.normal.return_value = False
        self.assertEqual(self.media._cycle().reason, "media_runtime_unavailable")
        self.normal.return_value = True
        self.absent.return_value = False
        self.assertEqual(self.media._cycle().reason, "media_runtime_unavailable")
        self.absent.return_value = True
        with patch.object(r, "slot3_ready", return_value=False):
            self.assertEqual(self.media._cycle().reason, "media_runtime_unavailable")
        self.maintenance.assert_not_called()
        self.guard.assert_not_called()

    def test_idle_uses_tvh_and_rechecks_kodi(self):
        with patch.object(tvh, "check_tvh_activity", return_value=tvh.ActivityDecision(tvh.IDLE)):
            self.assertTrue(self.media.idle())
            self.absent.side_effect = [True, False]
            self.assertFalse(self.media.idle())
        self.absent.side_effect = None
        with patch.object(tvh, "check_tvh_activity", return_value=tvh.ActivityDecision(tvh.DEFERRED_RECORDING)):
            self.assertFalse(self.media.idle())

    def test_legacy_or_busy_never_calls_engine(self):
        with patch.object(r, "active", return_value=True):
            self.assertEqual(self.media._cycle().reason, "deferred_media_layout")
        self.guard.side_effect = None
        self.guard.return_value = "BLOCKED_WRITER_FENCE"
        self.assertEqual(self.media._cycle().reason, "blocked_writer_fence")
        self.maintenance.assert_not_called()

    def test_schedule_key_shared_with_kodi(self):
        schedule = Mock(path=Path("/fixture"))
        self.media.tick(schedule, offline=True)
        schedule.run.assert_not_called()
        self.media.tick(schedule)
        schedule.run.assert_called_once_with("rclone_runtime", 300, (r.CANDIDATE, "domain-v1"),
                                            self.media._cycle, cooldown=0, independent=True)

    def test_absence_proof_rejects_job_and_unmanaged_process(self):
        states = [{"LoadState": "loaded", "ActiveState": "inactive",
                   "MainPID": "0", "Job": "0", "ControlGroup": ""} for _ in gaming.UNITS]
        scan = Mock(return_value=True)
        with patch.object(gaming, "_unit_states", return_value=states), \
             patch.object(gaming, "_processes", return_value={g: [] for g in gaming.GROUPS}), \
             patch.object(quiesce, "has_kodi_jobs", return_value=[]):
            self.assertTrue(b.absence_proven(scan))
            scan.return_value = False
            self.assertFalse(b.absence_proven(scan))
            scan.return_value = True
            states[0]["Job"] = "33"
            self.assertFalse(b.absence_proven(scan))

    def test_media_exception_cannot_prevent_slot_tick(self):
        slot = Mock()
        media = Mock()
        media.tick.side_effect = RuntimeError
        with self.assertRaises(RuntimeError):
            b.Maintenance(slot, media).tick(Mock())
        slot.tick.assert_called_once()


class EngineTests(unittest.TestCase):
    def test_healthy_does_not_mutate_or_query_idle(self):
        idle = Mock()
        with patch.object(r, "media_healthy", return_value=True), \
             patch.object(r, "start_media") as start, patch.object(r, "_repair_deleted_binds") as repair:
            self.assertEqual(r.maintain_committed_media(Path("/fixture"), idle), "ACTIVE")
            idle.assert_not_called()
            start.assert_not_called()
            repair.assert_not_called()

    def test_busy_mode_never_repairs(self):
        with patch.object(r, "media_healthy", return_value=False), \
             patch.object(r, "_repair_deleted_binds") as repair:
            self.assertEqual(r.maintain_committed_media(Path("/fixture"), lambda: False), "DEFERRED_ACTIVITY")
            repair.assert_not_called()

    def test_absent_mounts_only_and_recheck(self):
        with patch.object(r, "media_healthy", return_value=False), \
             patch.object(r, "_repair_deleted_binds", return_value=None), \
             patch.object(r.view, "read_mountinfo", return_value=""), \
             patch.object(r.health, "mount_entries", return_value={}), \
             patch.object(r, "active", return_value=False), \
             patch.object(r.account_systemd, "_writer_present", return_value=False), \
             patch.object(r, "start_media") as start, \
             patch.object(quiesce, "phase", return_value=nullcontext()):
            self.assertEqual(r.maintain_committed_media(Path("/fixture"), lambda: True), "RECOVERED_ACTIVE")
            start.assert_called_once_with(Path("/fixture"))
            start.reset_mock()
            self.assertEqual(r.maintain_committed_media(Path("/fixture"), Mock(side_effect=[True, False])),
                             "DEFERRED_ACTIVITY")
            start.assert_not_called()


if __name__ == "__main__":
    unittest.main()
