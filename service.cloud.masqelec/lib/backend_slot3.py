"""One shared slot-3 maintenance worker; Kodi or native backend, never both."""
import subprocess

from . import persistent_scheduler, quiesce, rclone_runtime_update as runtime
from . import rclone_two_mount_writer_fence as fence

ERRORS = (OSError, ValueError, RuntimeError, TypeError, KeyError, subprocess.SubprocessError)


class SlotMaintenance:
    def __init__(self, normal, role_reader, link_available, report=lambda status: None):
        self.normal = normal
        self.role_reader = role_reader
        self.link_available = link_available
        self.report = report

    def _cycle(self):
        from . import gaming_slot3_runtime as slot, gaming_slot3_sync as sync
        if not self.normal() or not runtime.slot3_ready():
            return persistent_scheduler.Deferred("gaming_runtime_unavailable")
        try:
            with fence.hold():
                if not self.normal() or not runtime.slot3_ready():
                    return persistent_scheduler.Deferred("gaming_runtime_unavailable")
                if not self.link_available():
                    return persistent_scheduler.Deferred("gaming_network_unavailable")
                role = self.role_reader()
                if role not in ("MASTER", "CLIENT"):
                    return persistent_scheduler.Deferred("gaming_role_unavailable")
                with quiesce.phase("gaming-slot3", "CRITICAL_BLOCKER"):
                    if (role == "CLIENT" and not runtime.read_flag(slot.PROFILE / "disable", b"NG\n")
                            and not runtime.read_flag(slot.PROFILE / "enable", b"NG\n")):
                        sync.enable_client(slot.fingerprint, slot.media_configs())
                    status = slot.tick(role, self.normal, self.link_available)
        except BlockingIOError:
            status = "DEFERRED_WRITER_BUSY"
        except ERRORS:
            sync.close()
            status = "BLOCKED_GAMING_MAINTENANCE"
        self.report(status)
        if status.startswith(("DEFERRED", "BLOCKED")):
            return persistent_scheduler.Deferred(status.lower())
        return True

    def tick(self, schedule, *, offline=False):
        if offline or not self.normal() or not runtime.qualified_ng() or schedule.path is None:
            return
        # A previous boot's healthy mount is not evidence of this boot's
        # mount. Run at the first eligible cycle, then keep the normal interval
        # (including across daemon/Kodi restarts within the same boot).
        return schedule.run("gaming_slot3", 300, (runtime.CANDIDATE, "domain-v1"),
                            self._cycle, once_per_boot=True, cooldown=0, independent=True)

    def close(self):
        from . import gaming_slot3_sync
        # Closing the credential publisher never stops an existing mount.
        gaming_slot3_sync.close()
