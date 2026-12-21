"""Privileged local selection for the headless Cloud workers."""
from contextlib import contextmanager, ExitStack
import fcntl
from pathlib import Path

from . import quiesce, rclone_two_mount_writer_fence as writer_fence
from .rclone_two_mount_journal import _private_dir

ADDON = "addon"
DAEMON = "daemon"
SELECTOR = "backend-owner-v1"
EXCLUSIVE = fcntl.LOCK_EX | fcntl.LOCK_NB


def schedule_path(profile):
    profile = Path(profile)
    if not profile.is_absolute():
        raise ValueError("Cloud profile must be an absolute path")
    path = profile / "scheduler-v1"
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    _private_dir(path)
    return path


def selected(path):
    record = quiesce.read_state(path, SELECTOR)
    if record is None:
        return ADDON
    if record not in ({"version": 1, "owner": ADDON}, {"version": 1, "owner": DAEMON}):
        raise ValueError("Unknown Cloud backend selector")
    return record["owner"]


def select(path, owner, root=quiesce.ROOT):
    if owner not in (ADDON, DAEMON):
        raise ValueError("Unknown Cloud backend owner")
    # Same lock order as Kodi startup, then hold admission across the commit.
    with quiesce.service(root), quiesce._lock("backend", EXCLUSIVE, root), \
            quiesce._lock("admission", EXCLUSIVE, root):
        if quiesce.closed(root) or not quiesce.drained(root) or quiesce.has_kodi_jobs(root):
            raise BlockingIOError("Cloud work or gaming session still active")
        if selected(path) != owner:
            quiesce.write_state(path, SELECTOR, {"version": 1, "owner": owner})


def activating(root=quiesce.ROOT):
    try:
        with quiesce._lock("backend-activation", EXCLUSIVE, root):
            return False
    except (OSError, ValueError):
        return True


@contextmanager
def addon(path, root=quiesce.ROOT):
    with quiesce.service(root), ExitStack() as locks:
        owner = selected(path)
        # Keep the existing service lock exclusively as proof of Kodi.
        if owner == ADDON:
            locks.enter_context(quiesce._lock("backend", EXCLUSIVE, root))
        yield owner


class DaemonLease(writer_fence.Lease):
    def __init__(self, path, root):
        super().__init__()
        self.path = Path(path)
        self.root = Path(root)


@contextmanager
def daemon(path, root=quiesce.ROOT):
    if selected(path) != DAEMON:
        raise PermissionError("Cloud daemon mode has not been selected")
    with quiesce._lock("backend", EXCLUSIVE, root):
        if selected(path) != DAEMON:
            raise PermissionError("Cloud daemon mode has not been selected")
        lease = DaemonLease(path, root)
        try:
            yield lease
        finally:
            lease._release()

