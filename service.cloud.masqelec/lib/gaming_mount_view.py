"""Explicit, reversible Gaming slot 3 view; never authorizes gameplay.

No mount, credential, service or permission changes occur at import/status.
Only an authorized maintenance window may attach/detach the view. The
existing native reader must already be running; this module never starts it.
"""
import argparse
from dataclasses import dataclass
import fcntl
import os
from pathlib import Path
import re
import stat
import subprocess

from . import gaming_storage, quiesce
from . import rclone_two_mount_health as health
from . import rclone_two_mount_plan as plan

VIEW = "/storage/emulators"
STATE = "gaming-mount-view-v1"
IDLE = {"phase": "idle"}


@dataclass(frozen=True)
class Observation:
    state: str
    source: int | None = None
    alias: int | None = None
    device: str | None = None


def observe(raw, *, mode=None):
    """Kernel topology only: no stat/list/open inside a mounted FUSE tree."""
    if not isinstance(raw, str) or not raw or len(raw) > 1024 * 1024:
        return Observation("UNKNOWN")
    try:
        entries = health.mount_entries(raw)
        selected = {plan.GAMING_ROOT: [], VIEW: []}
        for line in raw.splitlines():
            left = line.partition(" - ")[0].split()
            target = health._decode(left[4])
            for path, rows in selected.items():
                if target.startswith(path + "/"):
                    return Observation("BLOCKED_TOPOLOGY")
                if target == path:
                    if not left[0].isdecimal() or not re.fullmatch(r"\d+:\d+", left[2]):
                        return Observation("UNKNOWN")
                    rows.append((int(left[0]), left[5].split(",")))
        source, alias = selected[plan.GAMING_ROOT], selected[VIEW]
        if len(source) > 1 or len(alias) > 1:
            return Observation("BLOCKED_TOPOLOGY")
        if not source:
            return Observation("BLOCKED_TOPOLOGY" if alias else "ABSENT")
        modes = ("crypt", "unified") if mode is None else (mode,)
        if (all(gaming_storage.observe_mount(raw, mode=item) is not gaming_storage.MountState.ACTIVE
                for item in modes) or "rw" in source[0][1]):
            return Observation("BLOCKED_TOPOLOGY")
        root = entries[plan.GAMING_ROOT]
        if not alias:
            return Observation("SLOT_PRESENT", source[0][0], device=root["device"])
        view = entries[VIEW]
        if (alias[0][0] == source[0][0] or view != root
                or "ro" not in alias[0][1] or "rw" in alias[0][1]):
            return Observation("BLOCKED_TOPOLOGY")
        return Observation("VIEW_PRESENT_RO_UNVERIFIED", source[0][0], alias[0][0], root["device"])
    except (ValueError, TypeError, UnicodeError, IndexError, KeyError):
        return Observation("UNKNOWN")


def read_mountinfo():
    with open("/proc/self/mountinfo", encoding="utf-8") as stream:
        return stream.read(1024 * 1024 + 1)


def _readonly(options):
    flags = options.split(",")
    return "ro" in flags and "rw" not in flags


def empty_target(target=Path(VIEW), *, uid=0, shared=()):
    """Never create, move, empty or hide an existing directory's contents."""
    target = Path(target)
    root = Path("/")
    if target.anchor != "/" or target == root or ".." in target.parts:
        return False
    try:
        raw = read_mountinfo()
        if not raw or len(raw) > 1024 * 1024:
            return False
        entries = health.mount_entries(raw)
        destination = str(target)
        if any(path == destination or path.startswith(destination + "/") for path in entries):
            return False
        for path in (*reversed(target.parents), target):
            info = path.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid:
                return False
            if not info.st_mode & 0o022:
                continue
            if path == root:
                # The CoreELEC image has a root:root 0775 root directory.
                # Require the visible mount and its filesystem to be read-only.
                rows = [(left.split(), right.split())
                        for left, _, right in (line.partition(" - ") for line in raw.splitlines())
                        if health._decode(left.split()[4]) == "/"]
                if (uid != 0 or info.st_gid != 0 or stat.S_IMODE(info.st_mode) != 0o775
                        or len(rows) != 1 or not _readonly(rows[0][0][5])
                        or not _readonly(rows[0][1][2])
                        or not os.statvfs(root).f_flag & os.ST_RDONLY):
                    return False
            elif (path == target or path not in shared or uid != 0
                  or info.st_gid != 0 or info.st_mode & 0o002):
                return False
        with os.scandir(target) as children:
            return next(children, None) is None
    except (OSError, ValueError):
        return False


def identity():
    return {"boot": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
            "namespace": os.stat("/proc/self/ns/mnt").st_ino}


def receipt(phase, context, topology):
    return {"phase": phase, **context, "source": topology.source,
            "alias": topology.alias, "device": topology.device}


def invoke(action):
    # Do not remount the source, force/lazy unmount or run a shell. The
    # bind inherits the native RO mount; the postflight must prove it.
    args = (["/bin/mount", "--bind", plan.GAMING_ROOT, VIEW] if action == "attach"
            else ["/bin/umount", VIEW])
    try:
        result = quiesce.run_child(args, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=15)
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def mutate(action, *, authorized=False, root=quiesce.ROOT, read=read_mountinfo,
           check_target=empty_target, run=invoke, context=identity):
    """Serialize maintenance with v1; uncertain mutations stay journaled.

    A matching pre-existing bind is NOT owned by this transaction. Never
    detach it. A crash between intent and completion requires reconciliation
    in a separately authorized window, not automatic mount/unmount retries.
    """
    if authorized is not True or action not in ("attach", "detach", "reconcile"):
        return "BLOCKED_AUTHORIZATION"
    try:
        with quiesce.operation(root, worker="gaming_mount_view", classification="CRITICAL_BLOCKER", fresh=True), \
                quiesce._lock("gaming-view", fcntl.LOCK_EX | fcntl.LOCK_NB, root):
            before = observe(read(), mode="crypt")
            saved = quiesce.read_state(root, STATE)
            owner = context()
            owned = receipt("attached", owner, before)
            idle = saved is None or saved == IDLE
            if action == "reconcile":
                # Only close an intent when no matching view survives, or
                # restore a previously proven detach receipt. Never adopt
                # a view left by an interrupted attach.
                if idle:
                    return "ABSENT" if before.state in ("ABSENT", "SLOT_PRESENT") else "BLOCKED_RECONCILIATION"
                if (set(saved) != {"phase", "boot", "namespace", "source", "alias", "device"}
                        or any(saved.get(key) != value for key, value in owner.items())
                        or saved.get("phase") not in ("attaching", "attached", "detaching")):
                    return "BLOCKED_RECONCILIATION"
                if before.state == "ABSENT" or (before.state == "SLOT_PRESENT"
                        and before.source == saved["source"] and before.device == saved["device"]):
                    quiesce.write_state(root, STATE, IDLE)
                    return "RECONCILED_ABSENT"
                if before.state == "VIEW_PRESENT_RO_UNVERIFIED" and saved == receipt("detaching", owner, before):
                    quiesce.write_state(root, STATE, owned)
                    return "RECONCILED_ATTACHED_RO_UNVERIFIED"
                if before.state == "VIEW_PRESENT_RO_UNVERIFIED" and saved == owned:
                    return "UNCHANGED_RO_UNVERIFIED"
                return "BLOCKED_RECONCILIATION"
            if action == "attach":
                if before.state == "VIEW_PRESENT_RO_UNVERIFIED" and saved == owned:
                    return "UNCHANGED_RO_UNVERIFIED"
                if not idle:
                    return "BLOCKED_RECONCILIATION"
                if before.state != "SLOT_PRESENT":
                    return "BLOCKED_TOPOLOGY"
                if not check_target():
                    return "BLOCKED_TARGET"
                if quiesce.closed(root) or observe(read(), mode="crypt") != before:
                    return "BLOCKED_CHANGED"
                quiesce.write_state(root, STATE, receipt("attaching", owner, before))
                ok = run("attach")
                after = observe(read(), mode="crypt")
                if (ok and after.state == "VIEW_PRESENT_RO_UNVERIFIED"
                        and after.source == before.source and after.device == before.device):
                    quiesce.write_state(root, STATE, receipt("attached", owner, after))
                    return "ATTACHED_RO_UNVERIFIED"
                if not ok and after == before:
                    quiesce.write_state(root, STATE, IDLE)
                    return "BLOCKED_MOUNT_FAILED"
                return "BLOCKED_RECONCILIATION"

            if idle and before.state in ("ABSENT", "SLOT_PRESENT"):
                return "ABSENT"
            if before.state != "VIEW_PRESENT_RO_UNVERIFIED" or saved != owned:
                return "BLOCKED_RECONCILIATION"
            if quiesce.closed(root) or observe(read(), mode="crypt") != before:
                return "BLOCKED_CHANGED"
            quiesce.write_state(root, STATE, receipt("detaching", owner, before))
            ok = run("detach")
            after = observe(read(), mode="crypt")
            if (ok and after.state == "SLOT_PRESENT" and after.source == before.source
                    and after.device == before.device):
                quiesce.write_state(root, STATE, IDLE)
                return "DETACHED"
            if not ok and after == before:
                quiesce.write_state(root, STATE, owned)
                return "BLOCKED_UNMOUNT_FAILED"
            return "BLOCKED_RECONCILIATION"
    except (BlockingIOError, PermissionError):
        return "BLOCKED_ADMISSION"
    except (OSError, ValueError, KeyError):
        return "BLOCKED_LOCAL_STATE"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("status", "attach", "detach", "reconcile"))
    parser.add_argument("--authorized", action="store_true", help="explicit maintenance window, not reader authorization")
    args = parser.parse_args()
    if args.action == "status":
        try:
            result = observe(read_mountinfo()).state
        except (OSError, ValueError):
            result = "UNKNOWN"
    elif os.geteuid() != 0:
        result = "BLOCKED_AUTHORIZATION"
    else:
        result = mutate(args.action, authorized=args.authorized)
    print(result, flush=True)
    return 2 if result.startswith("BLOCKED") or result == "UNKNOWN" else 0


if __name__ == "__main__":
    raise SystemExit(main())
