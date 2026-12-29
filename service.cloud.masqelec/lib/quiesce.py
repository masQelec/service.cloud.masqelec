"""Cloud admission gate shared by Kodi and the independent recuperator."""

import argparse
from contextlib import ExitStack, contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import threading
import time
import uuid

from lib import rclone_two_mount_journal as journal

ROOT = Path("/run/masqelec-cloud-quiesce")
_owner = threading.local()


@contextmanager
def _lock(name, flags, root):
    root.mkdir(mode=0o700, exist_ok=True)
    metadata = root.lstat()
    if not stat.S_ISDIR(metadata.st_mode) or metadata.st_uid != os.geteuid() or metadata.st_mode & 0o077:
        raise ValueError("Unsafe Cloud quiesce directory")
    fd = os.open(root / name, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o600:
            raise ValueError("Unsafe Cloud quiesce lock")
        fcntl.flock(fd, flags)
        yield fd
    finally:
        os.close(fd)


def _token(root):
    path = root / "request"
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)) as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o600:
                raise ValueError("Unsafe Cloud quiesce request")
            value = stream.read(33)
    except FileNotFoundError:
        return None
    if not re.fullmatch(r"[a-f0-9]{32}", value):
        raise ValueError("Invalid Cloud quiesce request")
    return value


def read_state(root, name):
    try:
        fd = os.open(root / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 8192):
            raise ValueError("Unsafe Cloud state")
        record = json.loads(stream.read(8193))
        if not isinstance(record, dict):
            raise ValueError("Unsafe Cloud state")
        return record


def write_state(root, name, record):
    journal._replace_private(str(root / name), json.dumps(record).encode("ascii"))


def closed(root):
    session = read_state(root, "session-v1")
    return _token(root) is not None or (session is not None and session["mode"] != "NORMAL")


DOWNLOAD_NAVIGATION = "download-navigation-v1"


def download_ticket(root):
    """Disk admission for a negotiated GAMING browse lease only."""
    session = read_state(root, "session-v1")
    nav = read_state(root, DOWNLOAD_NAVIGATION)
    if (not session or session.get("mode") != "GAMING"
            or session.get("source") not in ("LOCAL", "USB")
            or not session.get("kodi_invocation") or not nav
            or nav.get("boot") != session.get("boot_id")
            or nav.get("session") != session.get("id")
            or nav.get("phase") != "BROWSING"
            or _token(root) is not None
            or read_state(root, "mixed-game-v1") is not None
            or read_state(root, "retired-" + session["id"]) is not None):
        return None
    token = nav.get("token")
    if not isinstance(token, str) or not re.fullmatch(r"[a-f0-9]{32}", token):
        return None
    return (nav["boot"], nav["session"], token)


def download_launch_ready(root, boot, session):
    """Called under admission before creating a mixed reservation."""
    nav = read_state(root, DOWNLOAD_NAVIGATION)
    if nav is None or (nav.get("boot"), nav.get("session")) != (boot, session):
        return True  # No negotiated browse lease; preserve legacy semantics.
    return nav.get("phase") == "LAUNCH_READY"


def update_trace(**changes):
    trace = getattr(_owner, "trace", None)
    if trace is not None:
        root, name, record = trace
        record.update(changes)
        write_state(root, name, record)


def active_work(root, now):
    records = []
    for path in sorted(root.glob("work-*")):
        record = read_state(root, path.name)
        if record:
            identity = record.pop("child_identity", None)
            done = record.pop("parent_done", False)
            if done and identity is not None and process_identity(record["children"][0]) != identity:
                continue
            record["age_ms"] = max(0, int((now - record.pop("started")) * 1000))
            records.append(record)
    return records


def drained(root):
    try:
        with _lock("active", fcntl.LOCK_EX | fcntl.LOCK_NB, root):
            # No running lease holder remains to update these crash remnants.
            for path in root.glob("work-*"):
                path.unlink(missing_ok=True)
            return True
    except BlockingIOError:
        return False


def service(root=ROOT):
    """Prove that a patched Kodi service is alive, without blocking its workers."""
    return _lock("service", fcntl.LOCK_EX | fcntl.LOCK_NB, root)


@contextmanager
def operation(root=ROOT, *, worker="cloud_worker", classification="DEFER", fresh=False, download=None):
    """Join the active set atomically with respect to the pause request."""
    identity = (root, os.getpid())
    previous = getattr(_owner, "trace", None)
    if getattr(_owner, "identity", None) == identity and not fresh:
        yield
        return
    previous_identity = getattr(_owner, "identity", None)
    previous_fd = getattr(_owner, "fd", None)
    with ExitStack() as active:
        with _lock("admission", fcntl.LOCK_EX, root):
            if closed(root):
                if (worker != "gaming_download" or download is None
                        or download_ticket(root) != download):
                    raise BlockingIOError("Cloud quiesce is holding admission")
            elif download is not None:
                raise BlockingIOError("Download browse session changed")
            fd = active.enter_context(_lock("active", fcntl.LOCK_SH, root))
            tag = uuid.uuid4().hex
            name = "work-" + tag
            record = {"id": tag, "worker": worker, "phase": "running", "classification": classification,
                      "pid": os.getpid(), "thread": threading.get_native_id(), "started": time.monotonic(),
                      "reason": "LEASE_ACTIVE", "cancel": "not_requested", "state": "active", "children": []}
            write_state(root, name, record)
        _owner.identity = identity
        _owner.fd = fd
        _owner.trace = (root, name, record)
        try:
            yield
        finally:
            # A subprocess can hold the same OFD after this callback returns.
            try:
                if not record["children"]:
                    (root / name).unlink(missing_ok=True)
                else:
                    update_trace(parent_done=True)
            finally:
                if previous is None:
                    del _owner.trace
                    del _owner.identity
                    del _owner.fd
                else:
                    _owner.identity, _owner.fd, _owner.trace = previous_identity, previous_fd, previous


@contextmanager
def phase(name, classification):
    trace = getattr(_owner, "trace", None)
    if trace is None:
        yield
        return
    record = trace[2]
    former = record["phase"], record["classification"]
    update_trace(phase=name, classification=classification)
    try:
        yield
    finally:
        update_trace(phase=former[0], classification=former[1])


def run_child(args, *, stdout, stderr, timeout):
    options = child_options()
    if not options:
        return subprocess.run(args, stdout=stdout, stderr=stderr, timeout=timeout)
    with subprocess.Popen(args, stdout=stdout, stderr=stderr, **options) as child:
        child_started(child)
        try:
            out, err = child.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            update_trace(state="caller_timeout", cancel="requested")
            child.kill()
            child.communicate()
            raise
        finally:
            child_finished(child)
        return subprocess.CompletedProcess(args, child.returncode, out, err)


def child_options():
    trace = getattr(_owner, "trace", None)
    if trace is None:
        return {}
    return {"pass_fds": (_owner.fd,)}


def child_started(process):
    if child_options():
        update_trace(children=[process.pid], child_identity=process_identity(process.pid))


def child_finished(process):
    if child_options() and process.poll() is not None:
        update_trace(children=[], child_identity=None)


def start_child(thread, root=ROOT):
    """Keep admission until a potentially blocking child thread has exited."""
    with operation(root):
        fd = os.dup(_owner.fd)
        original = thread.run

        def run_child():
            try:
                original()
            finally:
                os.close(fd)

        thread.run = run_child
        try:
            thread.start()
        except BaseException:
            os.close(fd)
            raise
    return thread


def run(callback, abort, *, worker=None, classification="DEFER"):
    """Preserve deferred work in its calling scheduler until resumed or stopped."""
    while not abort():
        entered = False
        try:
            with operation(worker=worker or getattr(callback, "__name__", "cloud_callback"),
                           classification=classification):
                entered = True
                if not abort():
                    return callback()
                return None
        except BlockingIOError:
            if entered:
                raise
            time.sleep(0.5)
    return None


def request(token, root=ROOT):
    if not re.fullmatch(r"[a-f0-9]{32}", token):
        raise ValueError("Invalid owner token")
    with _lock("admission", fcntl.LOCK_EX, root):
        session = read_state(root, "session-v1")
        if session is not None and session["mode"] != "NORMAL":
            raise BlockingIOError("Versioned Cloud session is holding admission")
        current = _token(root)
        if current == token:
            return
        if current is not None:
            raise BlockingIOError("Cloud quiesce already has an owner")
        try:
            with service(root):
                raise RuntimeError("Patched Cloud service is not running")
        except BlockingIOError:
            pass
        journal._replace_private(str(root / "request"), token.encode("ascii"))


def status(token, root=ROOT):
    with _lock("admission", fcntl.LOCK_EX, root):
        current = _token(root)
        if current != token or current is None:
            return "NOT_OWNER"
        if not drained(root) or has_kodi_jobs(root):
            return "DRAINING"
        return "READY"


def release(token, root=ROOT):
    with _lock("admission", fcntl.LOCK_EX, root):
        current = _token(root)
        if current is None:
            return False
        if current != token:
            raise PermissionError("Cloud quiesce owner does not match")
        (root / "request").unlink()
        return True


def wait_ready(token, timeout, root=ROOT):
    request(token, root)
    deadline = time.monotonic() + timeout
    while True:
        state = status(token, root)
        if state != "DRAINING":
            return state
        if time.monotonic() >= deadline:
            return "TIMEOUT"
        time.sleep(0.05)


def process_identity(pid):
    try:
        return (Path("/proc") / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()[19]
    except (FileNotFoundError, ProcessLookupError):
        return None


def kodi_job(kind, root=ROOT, *, cooperative=False):
    """Record intent before submitting an asynchronous Kodi mutation."""
    pid = os.getpid()
    identity = process_identity(pid)
    if identity is None:
        raise RuntimeError("Cannot identify Kodi process")
    name = "kodi-job-" + uuid.uuid4().hex
    write_state(root, name, {"pid": pid, "start": identity, "kind": kind, "started": time.monotonic(), "cooperative": cooperative is True})
    return root / name


def has_kodi_jobs(root):
    records = []
    for path in sorted(root.glob("kodi-job-*")):
        record = read_state(root, path.name)
        if record and process_identity(record["pid"]) == record["start"]:
            records.append(record)
        else:
            path.unlink(missing_ok=True)
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("pause", "status", "resume"))
    parser.add_argument("token")
    parser.add_argument("--timeout", type=float, default=20)
    args = parser.parse_args()
    if not 0 <= args.timeout <= 300:
        parser.error("--timeout must be between 0 and 300 seconds")
    try:
        if args.action == "resume":
            release(args.token)
            print("RESUMED")
            return 0
        state = (wait_ready(args.token, args.timeout) if args.action == "pause"
                 else status(args.token))
        print(state, flush=True)
        return 0 if state == "READY" else 2
    except (OSError, RuntimeError, ValueError) as error:
        print(f"BLOCKED: {error}", flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
