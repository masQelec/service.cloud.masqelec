"""Transactional NG runtime activation through the existing rclone entry point."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import time
import urllib.request

from . import gaming_mount_view as view, quiesce, tvheadend_platform
from . import rclone_two_mount_client_systemd as account_systemd
from . import rclone_two_mount_health as health
from . import rclone_two_mount_journal as journal
from . import rclone_two_mount_plan as plan
from . import rclone_two_mount_rollout as rollout

VERSION = "1.76.1"
REF = "9cea366333f8ee4833f74a2e227c906e1f1a564f"
BASE = f"https://raw.githubusercontent.com/masQelec/cloud.masqelec/{REF}/rclone/runtime/{VERSION}/"
MANIFEST_SHA = "6f1ebec87aa00d4cbb91459f36a724be5f78f49690c0cd0b4792be382c616c3a"
ROOT = Path("/storage/.config/masqelec/rclone-runtime")
BINARY = Path("/storage/.config/rclone/rclone")
GENERATION = "1.76.1-NG"
CANDIDATE = (VERSION, GENERATION, REF, MANIFEST_SHA)
NAMES = ("rclone", "fusermount3")
GAMING_MOUNT = "masqelec-gaming-slot3.service"
GAMING_BIND = "masqelec-gaming-view.service"


def qualified_ng():
    try:
        return tvheadend_platform.detect().target == "Amlogic-ng.arm"
    except (OSError, ValueError, tvheadend_platform.PlatformError):
        return False


def trusted(path, *, directory=False, private=False, mask=None):
    info = path.lstat()
    valid_type = stat.S_ISDIR if directory else stat.S_ISREG
    if mask is None:
        mask = 0o077 if private else 0o022
    if (not valid_type(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_mode & mask):
        raise ValueError("Untrusted runtime path")
    return info


def read_flag(path, value):
    try:
        trusted(path, private=True)
    except FileNotFoundError:
        return False
    with path.open("rb") as stream:
        return stream.read(len(value) + 1) == value


def download(path, output, size, digest, *, exact=True):
    url = BASE + path
    request = urllib.request.Request(url, headers={"User-Agent": "masQelec-rclone-runtime"})
    hasher = hashlib.sha256()
    remaining = size
    deadline = time.monotonic() + 180
    with urllib.request.urlopen(request, timeout=15) as response:
        if response.geturl() != url or response.status != 200:
            raise ValueError("Unexpected runtime download origin")
        while remaining:
            if time.monotonic() >= deadline or quiesce.closed(quiesce.ROOT):
                raise TimeoutError("Runtime download interrupted")
            part = response.read(min(remaining, 1024 * 1024))
            if not part:
                break
            output.write(part)
            hasher.update(part)
            remaining -= len(part)
        if (exact and remaining) or response.read(1) or hasher.hexdigest() != digest:
            raise ValueError("Runtime payload verification failed")


def verify(path, item):
    info = trusted(path)
    if info.st_size != item["size"] or not info.st_mode & 0o100:
        return False
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for part in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(part)
    return digest.hexdigest() == item["sha256"]


def stage(root):
    import io

    manifest = io.BytesIO()
    download("manifest.json", manifest, 16384, MANIFEST_SHA, exact=False)
    data = json.loads(manifest.getvalue())
    ng = data["platforms"]["NG"]
    if (data["schema_version"] != 1 or data["rclone_version"] != VERSION
            or data["fusermount_version"] != "3.16.2"
            or ng["qualification"] != "physical_lab_pass" or set(ng["files"]) != set(NAMES)):
        raise ValueError("Unexpected runtime manifest")
    generation = root / GENERATION
    if generation.exists():
        trusted(generation, directory=True, private=True)
        for name in NAMES:
            item = ng["files"][name]
            if item["path"] != f"NG/{name}":
                raise ValueError("Unexpected runtime artifact path")
            target = generation / name
            if os.path.lexists(target):
                if not verify(target, item):
                    raise ValueError("Corrupt staged runtime")
                continue
            fd, temporary = tempfile.mkstemp(prefix=".repair-", dir=generation)
            try:
                with os.fdopen(fd, "wb") as stream:
                    download(item["path"], stream, item["size"], item["sha256"])
                    os.fchmod(stream.fileno(), 0o755)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, target)
                journal._sync(generation)
            finally:
                Path(temporary).unlink(missing_ok=True)
        return generation
    # A fixed scratch directory makes interrupted downloads bounded and retryable.
    scratch = root / "incoming"
    if scratch.exists():
        trusted(scratch, directory=True, private=True)
        shutil.rmtree(scratch)
    scratch.mkdir(mode=0o700)
    try:
        for name in NAMES:
            item = ng["files"][name]
            if item["path"] != f"NG/{name}":
                raise ValueError("Unexpected runtime artifact path")
            with (scratch / name).open("xb") as stream:
                download(item["path"], stream, item["size"], item["sha256"])
                os.fchmod(stream.fileno(), 0o755)
                stream.flush()
                os.fsync(stream.fileno())
        journal._sync(scratch)
        scratch.rename(generation)
        journal._sync(root)
        return generation
    finally:
        if scratch.exists():
            shutil.rmtree(scratch)


def install_entry(destination, *, content=None, source=None):
    shared = destination == BINARY and os.geteuid() == 0
    info = trusted(destination.parent, directory=True, mask=0o002 if shared else 0o022)
    if shared and info.st_gid != 0:
        raise ValueError("Untrusted rclone directory group")
    fd, temporary = tempfile.mkstemp(prefix=".cloud-runtime-", dir=destination.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            if source is not None:
                trusted(source)
                with source.open("rb") as original:
                    shutil.copyfileobj(original, stream)
            else:
                stream.write(content)
            os.fchmod(stream.fileno(), 0o755)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
        journal._sync(destination.parent)
    finally:
        Path(temporary).unlink(missing_ok=True)


def launcher(generation):
    # All callers keep the same executable path. The helper search path is
    # local to the rclone process and works for systemd and Kodi alike.
    return (f'#!/bin/sh\nPATH="{generation}:/usr/bin:/bin"\n'
            f'export PATH\nexec "{generation}/rclone" "$@"\n').encode()


def systemctl(action, *units, output=False):
    result = quiesce.run_child(["/usr/bin/systemctl", action, *units],
                               stdout=subprocess.PIPE if output else subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=100)
    if result.returncode != 0:
        raise RuntimeError("Runtime systemd operation failed")
    return result.stdout


def active(unit):
    result = quiesce.run_child(["/usr/bin/systemctl", "show", "-p", "ActiveState",
                                "--value", unit], stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, timeout=10)
    if result.returncode or result.stdout not in (
            b"active\n", b"inactive\n", b"failed\n", b"activating\n", b"deactivating\n"):
        raise RuntimeError("Unknown runtime unit state")
    return result.stdout in (b"active\n", b"activating\n", b"deactivating\n")


def _media_processes_match(expected):
    for unit in rollout.NEW_SERVICES:
        pid = systemctl("show", "-p", "MainPID", "--value", unit, output=True).strip()
        if not pid.isdigit() or int(pid) <= 1 or Path(f"/proc/{int(pid)}/exe").resolve() != expected:
            return False
    return True


def media_healthy(expected=None):
    if not health.check_two_fuse_four_bind(view.read_mountinfo()):
        return False
    if not all(active(unit) for unit in rollout.NEW_SERVICES + rollout.BIND_SERVICES):
        return False
    return expected is None or _media_processes_match(expected)


def _media_mount_rows(text):
    if isinstance(text, bytes):
        text = text.decode("utf-8", "strict")
    paths = (*plan.FUSE_ROOTS, *(row[3] for row in plan.BIND_MAP))
    rows = {path: [] for path in paths}
    for line in text.splitlines():
        left = line.partition(" - ")[0].split()
        if len(left) < 6:
            raise ValueError("Invalid mount inventory")
        if left[4] in rows:
            rows[left[4]].append(line)
    return rows


def _deleted_bind_plan(text):
    """Only one exact layer per expected target, on the same read-only FUSE."""
    rows = _media_mount_rows(text)
    if any(len(value) != 1 for value in rows.values()):
        return ()
    entries = health.mount_entries(text)
    for index, root in enumerate(plan.FUSE_ROOTS):
        entry = entries[root]
        if (entry["fstype"] != "fuse.rclone" or entry["fsroot"] != "/"
                or entry["source"] != plan.ACCOUNT_REMOTES[index] + ":"
                or "ro" not in rows[root][0].split()[5].split(",")):
            return ()
    if len({entries[root]["device"] for root in plan.FUSE_ROOTS}) != 2:
        return ()
    deleted = []
    for unit, index, folder, target in plan.BIND_MAP:
        parent = entries[plan.FUSE_ROOTS[index]]
        child = entries[target]
        if (any(child[field] != parent[field] for field in ("device", "fstype", "source"))
                or "ro" not in rows[target][0].split()[5].split(",")):
            return ()
        if child["fsroot"] == "/" + folder + "//deleted":
            deleted.append((unit, index, folder, target))
        elif child["fsroot"] != "/" + folder:
            return ()
    return tuple(deleted)


def _managed_bind(unit, index, folder, target):
    path = Path("/storage/.config/system.d") / unit
    fragment = systemctl("show", "-p", "FragmentPath", "--value", unit, output=True).strip()
    if (fragment != os.fsencode(path)
            or systemctl("show", "-p", "DropInPaths", "--value", unit, output=True).strip()):
        return False
    trusted(path)
    return path.read_bytes() == plan._bind_unit(unit, index, folder, target)


def _repair_deleted_binds(expected, idle):
    """Called under the existing runtime writer fence and maintenance locks."""
    from . import fuse_probe
    initial = view.read_mountinfo()
    work = _deleted_bind_plan(initial)
    if not work:
        return None
    roots = {root: _media_mount_rows(initial)[root] for root in plan.FUSE_ROOTS}

    def roots_unchanged(text):
        rows = _media_mount_rows(text)
        return all(rows[root] == roots[root] for root in plan.FUSE_ROOTS)

    def running(unit):
        return systemctl("show", "-p", "ActiveState", "--value", unit, output=True).strip() == b"active"

    if (not all(running(unit) for unit in rollout.NEW_SERVICES + rollout.BIND_SERVICES)
            or not _media_processes_match(expected)
            or not all(_managed_bind(*item) for item in work)):
        return "BLOCKED_MEDIA_BIND_REPAIR"
    if not idle():
        return "DEFERRED_ACTIVITY"
    source_dirs = [plan.FUSE_ROOTS[index] + "/" + folder
                   for _, index, folder, _ in work]
    # The existing isolated probe uses the common FUSE slot, bounded caller
    # time and cooperative admission; False means every source was readable.
    if fuse_probe.run({"action": "clean", "roots": source_dirs, "sample": []}, 10) is not False:
        return "DEFERRED_MEDIA_BIND_SOURCE"
    for item in work:
        unit, _, _, target = item
        current = view.read_mountinfo()
        if (not roots_unchanged(current) or item not in _deleted_bind_plan(current)
                or not running(unit) or not _managed_bind(*item)):
            return "BLOCKED_MEDIA_BIND_REPAIR"
        if not idle():
            return "DEFERRED_ACTIVITY"
        # Finish this one local bind transaction before yielding admission.
        with quiesce.phase("rclone-bind-repair", "CRITICAL_BLOCKER"):
            systemctl("stop", unit)
            after_stop = view.read_mountinfo()
            if (not roots_unchanged(after_stop) or _media_mount_rows(after_stop)[target]
                    or not _managed_bind(*item)):
                return "BLOCKED_MEDIA_BIND_REPAIR"
            systemctl("start", unit)
            after_start = view.read_mountinfo()
            rows = _media_mount_rows(after_start)
            entries = health.mount_entries(after_start)
            parent = entries.get(plan.FUSE_ROOTS[item[1]], {})
            child = entries.get(target, {})
            if (not roots_unchanged(after_start) or len(rows[target]) != 1
                    or child.get("fsroot") != "/" + item[2]
                    or any(child.get(field) != parent.get(field)
                           for field in ("device", "fstype", "source"))
                    or "ro" not in rows[target][0].split()[5].split(",")
                    or not running(unit)):
                return "BLOCKED_MEDIA_BIND_REPAIR"
    return "RECOVERED_MEDIA_BINDS" if media_healthy(expected) else "BLOCKED_MEDIA_BIND_REPAIR"


def stop_media():
    systemctl("stop", *rollout.BIND_SERVICES)
    systemctl("stop", *rollout.NEW_SERVICES)
    entries = health.mount_entries(view.read_mountinfo())
    if (any(target in entries for target in (*plan.FUSE_ROOTS,
                                             *(row[3] for row in plan.BIND_MAP)))
            or any(active(unit) for unit in rollout.NEW_SERVICES + rollout.BIND_SERVICES)
            or any(account_systemd._writer_present(path) for path in plan.ACCOUNT_CONFS)):
        raise RuntimeError("Media shutdown incomplete")


def start_media(executable):
    systemctl("start", *rollout.NEW_SERVICES, *rollout.BIND_SERVICES)
    if not media_healthy(executable):
        raise RuntimeError("Runtime mount verification failed")


def slot3_ready():
    """The shared executable is committed; multimedia mounts are not a dependency."""
    try:
        trusted(ROOT, directory=True, private=True)
        if (state(ROOT) != "active" or not read_flag(ROOT / "enable", b"NG\n")
                or read_flag(ROOT / "rollback", b"NG\n")):
            return False
        generation = ROOT / GENERATION
        trusted(generation, directory=True, private=True)
        for name in NAMES:
            trusted(generation / name)
        trusted(BINARY)
        with BINARY.open("rb") as stream:
            return stream.read(1024) == launcher(generation)
    except (OSError, ValueError):
        return False


def state(root):
    for phase in ("switching", "active", "restoring", "restored"):
        if read_flag(root / "state", (phase + "\n").encode()):
            return phase
    if os.path.lexists(root / "state"):
        raise ValueError("Invalid runtime transaction state")
    return None


def maintain_committed_media(expected, idle):
    """Repair the already committed layout, never migrate or rotate credentials."""
    if not media_healthy(expected):
        if not idle():
            return "DEFERRED_ACTIVITY"
        # One special partial layout is safe to reconcile: verified
        # deleted bind inodes on an unchanged, active read-only FUSE.
        repaired = _repair_deleted_binds(expected, idle)
        if repaired is not None:
            return repaired
        # For every other topology only recover a completely absent layout.
        # Foreign or ambiguous partial mounts must not be replaced.
        targets = (*plan.FUSE_ROOTS, *(row[3] for row in plan.BIND_MAP))
        if any(target in health.mount_entries(view.read_mountinfo()) for target in targets):
            return "DEFERRED_MEDIA_TOPOLOGY"
        if any(active(unit) for unit in rollout.NEW_SERVICES + rollout.BIND_SERVICES):
            return "DEFERRED_MEDIA_ACTIVITY"
        if any(account_systemd._writer_present(path) for path in plan.ACCOUNT_CONFS):
            return "DEFERRED_MEDIA_WRITER"
        if not idle():
            return "DEFERRED_ACTIVITY"
        with quiesce.phase("rclone-media-recovery", "CRITICAL_BLOCKER"):
            start_media(expected)
        return "RECOVERED_ACTIVE"
    return "ACTIVE"


def tick(idle, *, root=ROOT, binary=BINARY, stop_gaming=lambda: None):
    if not qualified_ng():
        return "UNQUALIFIED"
    try:
        trusted(root, directory=True, private=True)
    except FileNotFoundError:
        return "DISABLED"
    phase = state(root)
    enabled = read_flag(root / "enable", b"NG\n")
    rollback = read_flag(root / "rollback", b"NG\n")
    generation = root / GENERATION
    if phase in (None, "active") and not rollback and (phase is None or not os.path.lexists(rollout.STATE_PATH)):
        trusted(binary)
        with binary.open("rb") as stream:
            selected = stream.read(1024) == launcher(generation)
        if selected:
            if not idle():
                return "DEFERRED_ACTIVITY"
            if any(active(unit) for unit in rollout.LEGACY_SERVICES):
                return "DEFERRED_MEDIA_LAYOUT"
            if rollout.mode(True) != "active" and not media_healthy(generation / "rclone"):
                return "DEFERRED_MEDIA_TOPOLOGY"
            with quiesce.phase("rclone-runtime", "CRITICAL_BLOCKER"):
                stage(root)
                if not idle():
                    return "DEFERRED_ACTIVITY"
                if not media_healthy(generation / "rclone"):
                    return "DEFERRED_MEDIA_TOPOLOGY"
                marker = Path(rollout.STATE_PATH)
                if (os.path.lexists(marker)
                        and rollout.mode(True) != "active"):
                    return "DEFERRED_MEDIA_LAYOUT"
                journal._replace_private(root / "enable", b"NG\n")
                journal._replace_private(root / "state", b"active\n")
                if not os.path.lexists(marker):
                    journal._replace_private(marker, json.dumps({
                        "schema": rollout.SCHEMA, "layout": rollout.LAYOUT,
                        "state": "active", "candidate_id": rollout.CANDIDATE_ID
                    }).encode())
                if rollout.mode(True) != "active":
                    return "DEFERRED_MEDIA_LAYOUT"
            return "RECOVERED_ACTIVE"
    if phase == "restored" or (phase is None and (rollback or not enabled)):
        return "DISABLED"
    if rollout.mode(True) != "active" or any(active(unit) for unit in rollout.LEGACY_SERVICES):
        return "DEFERRED_MEDIA_LAYOUT"

    generation = root / GENERATION
    backup = root / "previous"
    receipt = root / "state"
    if phase == "active" and enabled and not rollback:
        trusted(binary)
        with binary.open("rb") as stream:
            if stream.read(1024) != launcher(generation):
                raise ValueError("Runtime entry changed")
        if not all((generation / name).is_file() for name in NAMES):
            if not idle():
                return "DEFERRED_ACTIVITY"
            stage(root)
        return maintain_committed_media(generation / "rclone", idle)

    if phase is None:
        if view.observe(view.read_mountinfo()).state != "ABSENT" or not media_healthy(binary):
            return "DEFERRED_MEDIA_TOPOLOGY"
        stage(root)
    if phase is not None and not os.path.lexists(backup):
        return "BLOCKED_ROLLBACK_UNAVAILABLE"
    if not idle():
        return "DEFERRED_ACTIVITY"

    with quiesce.phase("rclone-runtime", "CRITICAL_BLOCKER"):
        if phase is None:
            info = trusted(binary)
            if info.st_nlink != 1 or not info.st_mode & 0o100:
                raise ValueError("Unexpected prior runtime")
            install_entry(backup, source=binary)
            if (not media_healthy(binary) or view.observe(view.read_mountinfo()).state != "ABSENT"
                    or any(active(unit) for unit in rollout.LEGACY_SERVICES)):
                return "DEFERRED_MEDIA_TOPOLOGY"
            if not idle():
                return "DEFERRED_ACTIVITY"
            journal._replace_private(receipt, b"switching\n")
            try:
                stop_media()
                install_entry(binary, content=launcher(generation))
                start_media(generation / "rclone")
                journal._replace_private(receipt, b"active\n")
                return "ACTIVE"
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                return restore(binary, backup, receipt, stop_gaming)
        return restore(binary, backup, receipt, stop_gaming)


def restore(binary, backup, receipt, stop_gaming):
    trusted(backup)
    journal._replace_private(receipt, b"restoring\n")
    stop_gaming()
    stop_media()
    install_entry(binary, source=backup)
    start_media(binary)
    journal._replace_private(receipt, b"restored\n")
    return "ROLLED_BACK"

