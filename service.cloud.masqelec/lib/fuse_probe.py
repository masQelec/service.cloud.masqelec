"""One isolated FUSE probe per device; inherit the lease until real exit."""
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import tempfile

if __name__ != "__main__":
    from lib import quiesce, storage_observation, storage_retry

MAX_INPUT = 256 * 1024
MAX_REPLY = 1024 * 1024


def check_clean(roots, sample):
    for root in roots:
        with os.scandir(root) as items:
            next(items, None)
    missing = False
    for path in sample:
        path = os.path.normpath(path)
        root = next((base for base in roots if path.startswith(base + "/")), None)
        if root is None:
            continue
        try:
            os.stat(path)
        except FileNotFoundError:
            child = path
            while child != root:
                parent = os.path.dirname(child)
                try:
                    with os.scandir(parent) as items:
                        missing |= not any(item.name == os.path.basename(child) for item in items)
                    break
                except FileNotFoundError:
                    if parent == root:
                        raise
                    child = parent
    return missing


def _reap(child):
    child.wait()


def _remote_available():
    return storage_retry.link_available() and storage_observation.physical_link() != "DOWN"


def run(request, timeout, root=None, *, online=None):
    root = quiesce.ROOT if root is None else root
    if not (_remote_available if online is None else online)():
        return None
    data = json.dumps(request).encode("utf-8")
    if len(data) > MAX_INPUT:
        return None
    try:
        # The slot also survives a Kodi restart if an uninterruptible child
        # still retains its descriptor. No second probe can enter that slot.
        root.mkdir(mode=0o700, exist_ok=True)
        with quiesce._lock("fuse-slot", fcntl.LOCK_EX | fcntl.LOCK_NB, root) as slot:
            with quiesce.operation(root, worker="fuse_probe", classification="COOPERATIVE_CANCEL", fresh=True):
                return _spawn(data, timeout, slot)
    except BlockingIOError:
        return None


def _spawn(data, timeout, slot):
    quiesce.update_trace(phase="fuse_read", classification="COOPERATIVE_CANCEL",
                         reason="LEASE_ACTIVE", state="active", cancel="not_requested")
    with _child(slot) as (child, output):
        try:
            child.communicate(input=data, timeout=timeout)
        except subprocess.TimeoutExpired:
            quiesce.update_trace(reason="FUSE_CHILD_STILL_ACTIVE", state="caller_timeout", cancel="requested")
            return None
        finally:
            if child.returncode is not None:
                quiesce.child_finished(child)
                quiesce.update_trace(phase="fuse_complete")
            if child.stdin:
                child.stdin.close()
        if child.returncode:
            return None
        output.seek(0)
        data = output.read(MAX_REPLY + 1)
        if len(data) > MAX_REPLY:
            return None
        try:
            return json.loads(data)
        except ValueError:
            return None


@contextmanager
def _child(slot):
    # A private anonymous file avoids a pipe EOF from keeping the caller
    # waiting on a child that is still in uninterruptible sleep.
    python = sys.executable
    if not os.path.basename(python).startswith("python"):
        python = "/usr/bin/python3"
    with tempfile.TemporaryFile() as output:
        child = subprocess.Popen([python, "-I", str(Path(__file__).resolve())],
                                 stdin=subprocess.PIPE, stdout=output, stderr=subprocess.DEVNULL,
                                 pass_fds=(slot, quiesce._owner.fd))
        try:
            quiesce.child_started(child)
            yield child, output
        finally:
            if child.poll() is None:
                try:
                    child.kill()  # only this exact disposable read-only child
                except ProcessLookupError:
                    pass
                threading.Thread(target=_reap, args=(child,), daemon=True, name="cloud-fuse-reap").start()


def main():
    try:
        req = json.loads(sys.stdin.buffer.read(MAX_INPUT + 1))
        if req["action"] == "list":
            with os.scandir(req["path"]) as entries:
                items = []
                size = 0
                for item in entries:
                    size += len(json.dumps(item.name)) + 2
                    if size > MAX_REPLY - 2:
                        return 1
                    items.append(item.name)
            answer = items
        elif req["action"] == "clean":
            answer = check_clean(req["roots"], req["sample"])
        else:
            return 1
        print(json.dumps(answer))
        return 0
    except (OSError, KeyError, TypeError, ValueError):
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
