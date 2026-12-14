"""First C05-C recovery coordinator, callable only in an isolated laboratory.

Adapters do the domain-specific operations. No production recovery routes or
OAuth writers are registered by this module.
"""
from contextlib import ExitStack
from dataclasses import asdict
from pathlib import Path
from typing import Protocol

from . import backend_owner, gaming_storage, quiesce, storage_retry
from . import rclone_two_mount_writer_fence as writer_fence

RETRY = "gaming_recovery_retry"
STATUS = "gaming_storage"
PROBE_CODES = {"QUOTA_VERIFIED", "HTTP_429", "HTTP_503", "DNS_UNAVAILABLE",
               "HTTPS_UNAVAILABLE", "OAUTH_AUTH_FAILURE", "QUOTA_UNAVAILABLE"}
START_CODES = {"COMPLETE", "START_PENDING", "START_UNVERIFIED", "START_FAILED"}


def bounded_result(result, codes):
    if (not isinstance(result, storage_retry.Result) or result.code not in codes
            or type(result.retry_after) not in (int, float)
            or not 0 <= result.retry_after < float("inf")):
        return storage_retry.Result("RECOVERY_UNVERIFIED")
    return result


class GamingAdapter(Protocol):
    def observe(self) -> gaming_storage.MountState: ...
    def quota(self) -> tuple[storage_retry.Result, gaming_storage.Quota | None]: ...
    def start(self) -> storage_retry.Result: ...


class RecoveryGate:
    def __init__(self, backend, fence):
        if not isinstance(backend, backend_owner.DaemonLease) or not backend.owned():
            raise PermissionError("Recovery requires the current daemon owner")
        self.backend = backend
        self.fence = Path(fence).resolve()
        if (backend.root.resolve() == quiesce.ROOT or self.fence == Path(writer_fence.FENCE_PARENT)
                or any(path == Path("/storage") or Path("/storage") in path.parents
                       for path in (self.fence, backend.path.resolve(), backend.root.resolve()))):
            raise ValueError("C05-C accepts laboratory paths only")

    def execute(self, name, job):
        """Require admission and an exclusive writer lease through a complete job."""
        if not self.backend.owned() or backend_owner.selected(self.backend.path) != backend_owner.DAEMON:
            return storage_retry.Result("OWNER_UNVERIFIED")
        with ExitStack() as stack:
            try:
                stack.enter_context(quiesce.operation(self.backend.root, worker=name))
                writer = stack.enter_context(writer_fence.hold(str(self.fence)))
            except BlockingIOError:
                return storage_retry.Result("DEFERRED_ADMISSION_OR_WRITER")
            except (OSError, ValueError):
                return storage_retry.Result("BLOCKED_RECOVERY_GUARD")
            return job(writer)


class GamingRecovery:
    def __init__(self, schedule, gate, adapter: GamingAdapter, *, enabled=False, master=False):
        self.schedule = schedule
        self.gate = gate
        self.adapter = adapter
        self.authorized = enabled is True and master is True
        self.retry = storage_retry.Retry(clock=schedule.clock)
        saved = schedule.checkpoint(RETRY, independent=True)
        if saved:
            self.retry.restore(saved, same_boot=saved.get("boot") == schedule.boot,
                               age=schedule.elapsed(saved, across_boot=True))

    def tick(self, *, route):
        if not self.authorized:
            return "DISABLED"
        state = self.adapter.observe()
        if not isinstance(state, gaming_storage.MountState):
            raise ValueError("Unverified Gaming mount observation")
        self.schedule.checkpoint(STATUS, state.value)
        if state is not gaming_storage.MountState.ABSENT:
            return state.value
        self.retry.require_recovery()

        def recovery(writer):
            if not writer.owned() or self.adapter.observe() is not gaming_storage.MountState.ABSENT:
                return storage_retry.Result("MOUNT_STATE_CHANGED")
            # A native mount owns this lock for its whole OAuth lifetime. Probe
            # while there is no native writer, then leave the lock to the starter.
            try:
                with quiesce._lock(gaming_storage.NATIVE_LOCK, backend_owner.EXCLUSIVE, self.gate.backend.root):
                    result, quota = self.adapter.quota()
                    result = bounded_result(result, PROBE_CODES)
                    if result.code != "QUOTA_VERIFIED":
                        return result
                    if isinstance(quota, gaming_storage.Quota):
                        self.schedule.checkpoint("gaming_quota", asdict(quota))
            except BlockingIOError:
                return storage_retry.Result("NATIVE_WRITER_ACTIVE")
            except (OSError, ValueError, TypeError):
                return storage_retry.Result("QUOTA_UNAVAILABLE")
            if self.adapter.observe() is not gaming_storage.MountState.ABSENT:
                return storage_retry.Result("MOUNT_STATE_CHANGED")
            try:
                with quiesce.phase("gaming_mount_start", "CRITICAL_BLOCKER"):
                    result = bounded_result(self.adapter.start(), START_CODES)
            except (OSError, ValueError, TypeError):
                return storage_retry.Result("START_FAILED")
            if result.code == "COMPLETE" and self.adapter.observe() is not gaming_storage.MountState.ACTIVE:
                return storage_retry.Result("START_UNVERIFIED")
            return result

        return self.retry.tick(route is True, lambda: self.gate.execute("gaming_recovery", recovery),
                               checkpoint=lambda value: self.schedule.checkpoint(RETRY, value))
