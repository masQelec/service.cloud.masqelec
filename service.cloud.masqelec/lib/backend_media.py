"""Bounded recovery of the committed shared NG multimedia runtime.

The daemon never initiates migration, rollback, binary installation or token
replacement. Existing Kodi maintenance still owns those operations. Use the
same scheduler task and writer fence so either frontend can safely recover.
"""
import subprocess

from . import constants, gaming, persistent_scheduler, quiesce
from . import rclone_runtime_update as runtime
from . import rclone_two_mount_rollout as rollout
from . import rclone_two_mount_writer_fence as fence
from . import tvheadend_activity


def absence_proven(process_absent=None):
    """Require systemd inactivity, no queued jobs and empty Kodi/game cgroups."""
    try:
        if process_absent is None:
            from .rclone_two_mount_early_boot_recovery import kodi_process_absent
            process_absent = kodi_process_absent
        if process_absent() is not True:
            return False
        snapshot = gaming._unit_states()
        if len(snapshot) != len(gaming.UNITS):
            return False
        for group, state in zip(gaming.GROUPS, snapshot):
            if (state.get("LoadState") not in ("loaded", "not-found")
                    or state.get("ActiveState") not in ("inactive", "failed")
                    or state.get("MainPID") != "0" or state.get("Job") not in gaming.NO_JOB
                    or state.get("ControlGroup") not in ("", group)):
                return False
        members = gaming._processes(gaming.GROUPS)
        return (set(members) == set(gaming.GROUPS) and not any(members.values())
                and gaming._unit_states() == snapshot
                and not quiesce.has_kodi_jobs(quiesce.ROOT)
                and process_absent() is True)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return False


class MediaMaintenance:
    def __init__(self, normal, link_available, *, absent=absence_proven, api_get=None):
        self.normal = normal
        self.link_available = link_available
        self.absent = absent
        if api_get is None:
            from .pvr_http import _tvh_api_get_json
            api_get = _tvh_api_get_json
        self.api_get = api_get

    def idle(self):
        return (self.normal() and self.absent() is True
                and tvheadend_activity.check_tvh_activity(self.api_get).allowed is True
                and self.normal() and self.absent() is True)

    def eligible(self):
        # Only the existing committed NG entry. No stage/update/rollback.
        return (getattr(constants, "RCLONE_TWO_MOUNT_FEATURE_ALLOWED", False) is True
                and self.normal() and self.link_available() and runtime.qualified_ng()
                and runtime.slot3_ready() and rollout.mode(True) == "active"
                and self.absent() is True)

    def _cycle(self):
        if not self.eligible():
            return persistent_scheduler.Deferred("media_runtime_unavailable")
        result = "DEFERRED_MAINTENANCE"

        def operate():
            nonlocal result
            if not self.eligible():
                return
            if any(runtime.active(unit) for unit in rollout.LEGACY_SERVICES):
                result = "DEFERRED_MEDIA_LAYOUT"
                return
            # This exact branch cannot stage a binary, switch runtime or stop
            # rclone roots. Deleted binds use the existing bounded repair.
            expected = runtime.ROOT / runtime.GENERATION / "rclone"
            result = runtime.maintain_committed_media(expected, self.idle)

        try:
            dispatch = fence.run_serialized(operate, feature_allowed=True)
            if dispatch != "EXECUTED":
                result = dispatch
        except (OSError, ValueError, RuntimeError, TypeError, KeyError, subprocess.SubprocessError):
            result = "BLOCKED_RUNTIME_MAINTENANCE"
        return (True if result in ("ACTIVE", "RECOVERED_ACTIVE", "RECOVERED_MEDIA_BINDS")
                else persistent_scheduler.Deferred(result.lower()))

    def tick(self, schedule, *, offline=False):
        if offline or schedule.path is None or not self.eligible():
            return
        # The Kodi runtime worker uses the same durable scheduler task.
        return schedule.run("rclone_runtime", 300, (runtime.CANDIDATE, "domain-v1"),
                            self._cycle, cooldown=0, independent=True)


class Maintenance:
    """One existing worker lane, with no second persistent daemon or process."""
    def __init__(self, slot, media, oauth=None):
        self.slot = slot
        self.media = media
        self.oauth = oauth

    def tick(self, schedule, *, offline=False):
        try:
            self.media.tick(schedule, offline=offline)
        finally:
            try:
                self.slot.tick(schedule, offline=offline)
            finally:
                if self.oauth is not None:
                    self.oauth.tick(schedule, offline=offline)

    def close(self):
        self.slot.close()
