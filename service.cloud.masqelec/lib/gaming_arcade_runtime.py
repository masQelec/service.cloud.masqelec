"""One backend-owned asynchronous preparation lane, shared with mixed-work."""
from contextlib import contextmanager, ExitStack
import threading
import time
import errno
import json

from . import gaming_arcade_cache as cache, gaming_mixed as mixed, quiesce as q
from . import gaming_snapshot_cache, gaming_catalog as c

_scope = threading.local()


@contextmanager
def using(worker):
    previous = getattr(_scope, "worker", None)
    _scope.worker = worker
    try:
        yield
    finally:
        _scope.worker = previous


def active():
    return getattr(_scope, "worker", None)


class Worker:
    def __init__(self):
        self.lock = threading.Lock()
        self.thread = None
        self.stopping = threading.Event()

    def busy(self):
        with self.lock:
            return self.thread is not None and self.thread.is_alive()

    def submit(self, controller, state, pin, fence):
        """Transfer ownership of the already acquired flock to the worker."""
        return self.submit_job(lambda stopping: prepare(controller, state, pin, stopping), fence)

    def submit_job(self, job, fence):
        """One shared preparation lane, including native candidates."""
        with self.lock:
            if self.stopping.is_set() or (self.thread is not None and self.thread.is_alive()):
                raise BlockingIOError("Arcade worker busy")
            snapshot = gaming_snapshot_cache.active()

            def run():
                with fence, gaming_snapshot_cache.using(snapshot):
                    job(self.stopping.is_set)

            self.thread = threading.Thread(target=run, name="gaming-arcade-prepare")
            self.thread.start()

    def close(self):
        self.stopping.set()
        with self.lock:
            thread = self.thread
        if thread is not None:
            thread.join()


def same(state, request, session, boot):
    return (state.get("boot") == boot and state.get("session") == session
            and all(state.get(key) == request[key] for key in mixed.FIELDS["prepare"]))


def initial(state, now):
    state.update(state="PREPARING", direct=True, arcade_cache=True, strategy="REMOTE_READ",
                 started=now, activity=now,
                 progress={"phase": "VALIDATING", "files_total": None, "files_ready": 0,
                           "bytes_total": None, "bytes_ready": 0, "bytes_inflight": 0})
    return state


def timed_out(controller, state):
    now = controller.clock()
    return (now - state["started"] >= cache.PREPARE_TIMEOUT
            or (state["progress"]["phase"] == "FETCHING"
                and now - state["activity"] >= cache.STALL_TIMEOUT))


def expire(controller, state):
    """Call under admission. Timeout requests cancellation, not retirement."""
    if state.get("arcade_cache") and state["state"] == "PREPARING" and not state.get("cancel_requested"):
        if timed_out(controller, state):
            state.update(cancel_requested=True, failure_reason="CACHE_PREPARATION_TIMEOUT")
            q.write_state(controller.root, mixed.GAME, state)
    return state


class Job:
    def __init__(self, controller, state, stopping):
        self.controller, self.state, self.stopping = controller, state, stopping
        self.progress = dict(state["progress"])
        self.last = state["activity"]

    def current(self):
        state = q.read_state(self.controller.root, mixed.GAME)
        if not state or not same(state, self.state, self.state["session"], self.state["boot"]):
            raise mixed.Denied("PREPARATION_CANCELLED")
        return state

    def guard(self):
        state = self.current()
        if state.get("cancel_requested") or self.stopping():
            raise mixed.Denied(state.get("failure_reason", "PREPARATION_CANCELLED"))
        if timed_out(self.controller, state):
            raise mixed.Denied("CACHE_PREPARATION_TIMEOUT")

    def publish(self, *, force=False):
        self.guard()
        now = self.controller.clock()
        if not force and now - self.last < 0.5:
            return
        # STATUS/CANCEL use the same short fence. No I/O payload under admission.
        # Retry ordinary contention while retaining the outer mixed-work fence.
        while True:
            try:
                with q._lock("admission", mixed.EXCLUSIVE, self.controller.root):
                    self.guard()
                    state = self.current()
                    state.update(progress=dict(self.progress), activity=self.controller.clock())
                    q.write_state(self.controller.root, mixed.GAME, state)
                    self.last = state["activity"]
                    return
            except BlockingIOError:
                self.guard()
                time.sleep(0.01)

    def phase(self, phase):
        self.progress["phase"] = phase
        if phase != "FETCHING":
            self.progress["bytes_inflight"] = 0
        self.publish(force=True)

    def activity(self, total=None):
        if total is not None:
            self.progress["bytes_inflight"] = total
        self.publish()


def prepare(controller, state, pin, stopping):
    """Worker owns mixed-work until terminal publication or PREPARED."""
    job = Job(controller, state, stopping)
    root, session, rid = controller.root, state["session"], state["reservation"]
    try:
        job.guard()
        entry, digest, receipt = controller.content_resources(state, pin, activity=job.activity)
        items = cache.selected(entry)
        if not items:
            raise mixed.Denied("PREPARATION_UNSUPPORTED")
        job.progress.update(files_total=len(items), bytes_total=sum(item["bytes"] for item in items))
        job.publish(force=True)
        local = cache.Cache(controller.profile)
        local.discard_old_staging(state["boot"])
        backing, protected = [], set()
        for item in items:
            job.guard()
            source = controller.mount / item["path"]
            identity = controller.remote_identity(source, receipt[1]["id"])
            from . import gaming_direct_policy as policy
            if identity[2] != item["bytes"] or policy.revision(item["path"], identity) != item["revision"]:
                raise mixed.Denied("NAVIGATION_CHANGED")

            def remote_check():
                job.guard()
                if (controller.receipts() != receipt
                        or controller.remote_identity(source, receipt[1]["id"]) != identity
                        or controller.receipts() != receipt):
                    raise mixed.Denied("MOUNT_CHANGED")

            remote_check()
            info = local.get(state["library"], item, guard=job.guard, phase=job.phase,
                             activity=job.activity,
                             fetch=lambda: controller.remote_stream(source, receipt[1]["id"], identity),
                             remote_check=remote_check, protected=protected,
                             prefix=cache.staging_prefix(state["boot"], rid))
            backing.append({"path": item["path"], "backing": info})
            protected.add(info["sha256"])
            job.progress["files_ready"] += 1
            job.progress["bytes_ready"] += item["bytes"]
            job.progress["bytes_inflight"] = 0
            job.publish(force=True)
        job.phase("COMMITTING")
        entry_now, digest_now, _ = controller.content_resources(state, pin, verify_payload=False, expected=receipt, activity=job.activity)
        if entry_now != entry or digest_now != digest:
            raise mixed.Denied("NAVIGATION_CHANGED")
        candidate = {**state, "content_digest": digest, "content_set": True,
                     "receipt": receipt, "bytes": entry["files"][0]["bytes"]}
        candidate["cache_digest"] = cache.cache_digest(candidate, backing)
        # Exact response-size gate before the offer can mutate PREPARED to OFFERED.
        offer = controller.arcade_offer(candidate, entry, backing)
        controller.arcade_offer_limit(candidate, offer)
        cache.save_lease(root, candidate, backing, {item["path"]: item["bytes"] for item in items})
        job.guard()
        # PREPARED lifetime starts only after all durable local work is complete.
        while True:
            try:
                with q._lock("admission", mixed.EXCLUSIVE, root):
                    controller.interface(session)
                    if controller.pin(session) != pin:
                        raise mixed.Denied("NAVIGATION_CHANGED")
                    job.guard()
                    candidate.update(state="PREPARED", expires_at=controller.clock() + mixed.PREPARED_AGE)
                    for key in ("started", "activity", "progress"):
                        candidate.pop(key, None)
                    if len(json.dumps(candidate).encode("ascii")) > 8192:
                        raise mixed.Denied("RESPONSE_LIMIT")
                    q.write_state(root, mixed.GAME, candidate)
                    break
            except BlockingIOError:
                job.guard()
                time.sleep(0.01)
    except BaseException as error:
        # Never publish a terminal state if cleanup/identity is uncertain.
        # mixed-work stays held through this entire cleanup.
        try:
            current = job.current()
            controller.release_content(current)
            while True:
                try:
                    with q._lock("admission", mixed.EXCLUSIVE, root):
                        current = job.current()
                        reason = current.get("failure_reason")
                        cancelled = (current.get("cancel_requested") or stopping()
                                     or str(error) == "PREPARATION_CANCELLED")
                        if not reason and not cancelled:
                            if isinstance(error, OSError) and error.errno in (errno.ENOSPC, errno.EDQUOT):
                                reason = "CACHE_ENOSPC"
                            else:
                                reason = str(error) if isinstance(error, (mixed.Denied, cache.CacheError)) else "CACHE_IO_FAILED"
                        controller.retire(current, "FAILED" if reason else "CANCELLED", reason=reason)
                        break
                except BlockingIOError:
                    time.sleep(0.01)
        except Exception as cleanup:
            print("[GAMING ARCADE] Cleanup unverified: " + type(cleanup).__name__, flush=True)
