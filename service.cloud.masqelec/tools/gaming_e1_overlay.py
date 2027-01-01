"""MASTER NG lab-only source overlay. No service restart, marker or pilot writes."""
import argparse
from contextlib import ExitStack
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile

from lib import cloud_daemon, gaming, gaming_editorial, gaming_native_fuse, quiesce as q
from lib import gaming_navigation as nav, gaming_squashfs_adaptive as adaptive
from lib import gaming_squashfs_runtime as sr, gaming_squashfs_volume as volumes
from lib import gaming_runtime_evidence as ev, gaming_runtime_observations as obs
from lib import gaming_runtime_evidence_export as ex, gaming_runtime_evidence_delivery as delivery
from lib.rclone_two_mount_journal import _private_dir, _sync, _write_new
import gaming_runtime_evidence_delivery as sender

SOURCE = Path(__file__).resolve().parents[1]
ADDON = Path("/storage/.kodi/addons/service.cloud.masqelec")
# All changed lib blobs since 4c95cf5 plus the two evidence operator tools.
# Accept only exact ancestor blobs or the target. Runtime last, removed first.
FILES = {
    "lib/gaming_runtime_evidence.py": None,
    "lib/gaming_runtime_observations.py": None,
    "lib/gaming_runtime_evidence_schema.json": None,
    "lib/gaming_runtime_evidence_export.py": None,
    "lib/gaming_runtime_evidence_delivery.py": None,
    "lib/gaming_squashfs_binding.py": None,
    "tools/gaming_runtime_evidence_export.py": None,
    "tools/gaming_runtime_evidence_delivery.py": None,
    "lib/cloud_daemon.py": "8a620ea1d3199848e33df1fea5c9d83ec00e0b48",
    "lib/gaming_squashfs_manifest.py": "e49a40c7298ba7c20fb687d615a831d3620bb292",
    "lib/gaming_squashfs_verity.py": "a82c227dc0df9c04b21dab7f1844eb38a51b583e",
    "lib/gaming_squashfs_adaptive.py": "8ff47b42fb42e739d0d4416b192f82650e3c0a31",
    "lib/gaming_squashfs_volume.py": "cc1604518630d42c10e19c3d576edbe085a00c9b",
    "lib/gaming_squashfs_runtime.py": ("7e251adf10b8e52478fa13c7e65e331e0d14d58e",
                                     "90136455011a3f4cff0a29c337b80346d09e5ebe"),
}
# Independent SHA256 of the SquashFS originals, verified against GitHub.
ORIGINAL_SHA256 = {
    "e49a40c7298ba7c20fb687d615a831d3620bb292": "db3d611a7d27f459b73b8d055ed02341212b8e9c0aa57673dffa52275c737b99",
    "a82c227dc0df9c04b21dab7f1844eb38a51b583e": "94c32b815ee9434648bf40e7d0a0adb8760b1ec75e1b1ca85017804660a2f52e",
    "8ff47b42fb42e739d0d4416b192f82650e3c0a31": "df8cbf0cabc987a8b2a420c791bffbdbb7afd4ad0ff28cad0b1a69218e0f3882",
    "7e251adf10b8e52478fa13c7e65e331e0d14d58e": "15d1020ec0bfa6751364a6a903166e0a2f3c955673b5dbbf4bbfc0a1e798acff",
    "90136455011a3f4cff0a29c337b80346d09e5ebe": "2fe0561946f3d5cf866e8cec5f3d2258d14db65a311508350b47ba3a91aa492f",
    "cc1604518630d42c10e19c3d576edbe085a00c9b": "ab5c7587dc46055162dbfcdab91e78e5c05400df0d7bea3fb7737e4162336737",
}
SERVICES = ("kodi.service", "masqelec-gaming-slot3.service",
            "masqelec-gaming-view.service", "masqelec-cloud-backend.service")
BACKEND = SERVICES[-1]


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def blob(raw):
    return hashlib.sha1(("blob %d\0" % len(raw)).encode() + raw).hexdigest()


def known_original(rel, pin):
    allowed = FILES[rel]
    return pin in allowed if isinstance(allowed, tuple) else pin == allowed


def original_matches(rel, raw):
    pin = blob(raw) if raw is not None else None
    if not known_original(rel, pin):
        return False
    expected = ORIGINAL_SHA256.get(pin)
    return expected is None or hashlib.sha256(raw).hexdigest() == expected


class PlanConflict(ValueError):
    def __init__(self, reasons):
        self.reasons = tuple(sorted(set(reasons)))
        super().__init__(self.reasons[0])


def read(path):
    if not os.path.lexists(path):
        return None
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        info = os.fstat(f.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                and not info.st_mode & 0o022 and info.st_size <= 16*1024*1024,
                "UNSAFE_SOURCE_FILE")
        return f.read()


def directory(path):
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid()
            and not info.st_mode & 0o022, "UNSAFE_SOURCE_DIRECTORY")


def plan(source, addon):
    """Refuse mixed/newer installed source; no blanket replacement."""
    for root in (source, addon):
        for folder in (root, root/"lib", root/"tools"):
            directory(folder)
    conflicts = []
    for path in source.joinpath("lib").rglob("*"):
        if path.is_dir() and not path.is_symlink() and path.name != "__pycache__":
            directory(path)
        if path.suffix not in (".py", ".json"):
            continue
        rel = path.relative_to(source).as_posix()
        if rel not in FILES:
            if read(path) != read(addon/rel):
                conflicts.append("DEPENDENCY_DIVERGED:"+rel)
    for path in addon.joinpath("lib").rglob("*"):
        if path.is_dir() and not path.is_symlink() and path.name != "__pycache__":
            directory(path)
        if path.suffix in (".py", ".json"):
            rel = path.relative_to(addon).as_posix()
            if rel not in FILES and read(source/rel) != read(path):
                conflicts.append("DEPENDENCY_DIVERGED:"+rel)
    rows = {}
    for rel in FILES:
        desired, current = read(source/rel), read(addon/rel)
        require(desired is not None, "SOURCE_MISSING:"+rel)
        if rel.endswith(".py"):
            compile(desired, rel, "exec")
        if current != desired and not original_matches(rel, current):
            conflicts.append("OVERLAY_CONFLICT:"+rel)
            continue
        if current != desired:
            rows[rel] = {"before": blob(current) if current is not None else None,
                         "after": blob(desired),
                         "mode": stat.S_IMODE((addon/rel).stat().st_mode) if current is not None else 0o644}
    if conflicts:
        raise PlanConflict(conflicts)
    return rows


def unit(name):
    raw = subprocess.check_output(["/usr/bin/systemctl", "--no-pager", "show", name,
        "-p", "ActiveState", "-p", "MainPID", "-p", "InvocationID", "-p", "NRestarts"], text=True, timeout=3)
    return dict(line.split("=", 1) for line in raw.splitlines() if "=" in line)


def protected():
    units = {name:unit(name) for name in SERVICES}
    require(all(row.get("ActiveState") == "active" for row in units.values()), "SERVICE_NOT_ACTIVE")
    rows = [(a,b) for a,b in volumes.mount_rows() if a[4].startswith("/storage/.mnt/cloud/")]
    for index in (1,2,3):
        found = [(a,b) for a,b in rows if a[4] == "/storage/.mnt/cloud/"+str(index)]
        require(len(found)==1 and "ro" in found[0][0][5].split(",")
                and found[0][1][0]=="fuse.rclone", "CLOUD_MOUNT_NOT_RO")
    # Include existing multimedia binds/FUSE by their full mount identity.
    media = [(a,b) for a,b in volumes.mount_rows() if
             b[0].startswith("fuse") or "/storage/.mnt/" in a[4]]
    # Tvheadend is an addon process, not necessarily a systemd unit.
    processes = {"tvheadend": [], "rclone": []}
    for path in Path("/proc").iterdir():
        if path.name.isdecimal():
            name = _comm(path)
            if name in processes:
                processes[name].append((path.name,q.process_identity(int(path.name))))
    for group in processes.values():
        group.sort()
        require(bool(group) and all(identity is not None for _,identity in group), "MEDIA_PROCESS_UNVERIFIED")
    return json.loads(json.dumps({"units": units, "mounts": media, "processes": processes,
                                  "boot": gaming.BOOT.read_text().strip()}))


def _comm(path):
    try:
        return (path/"comm").read_text().strip()
    except (OSError, ValueError):
        return ""


def stable_media(before, after):
    return (before["boot"] == after["boot"] and before["mounts"] == after["mounts"]
            and before["processes"] == after["processes"]
            and all(before["units"][name] == after["units"][name] for name in SERVICES if name != BACKEND))


def gate():
    require(os.geteuid()==0 and gaming_editorial.role()=="MASTER"
            and gaming_native_fuse.target()=="NG", "MASTER_NG_REQUIRED")
    require(sender.idle(), "IDLE_PROOF_REQUIRED")
    require(not any(q.ROOT.glob("kodi-job-*")), "KODI_JOB_PRESENT")
    require(all(not os.path.lexists(q.ROOT/name) for name in (ev.ENABLE,obs.ENABLE,ex.ENABLE)),
            "EVIDENCE_MARKER_ACTIVE")
    require(not os.path.lexists(nav.PROFILE/delivery.CONFIG), "DELIVERY_CONFIG_PRESENT")
    require(not any(Path("/run").glob("masqelec-j4-*")), "PILOT_WORK_PRESENT")
    require(not any(Path("/sys/block").glob("dm-*")), "MAPPER_PRESENT")
    for loop in Path("/sys/block").glob("loop*/loop/backing_file"):
        require(not loop.read_text().strip().startswith(("/run/masqelec-j4-", "/storage/.mnt/cloud/3/", "/storage/roms/ports/")), "PILOT_LOOP_PRESENT")
    for base in (Path("/sys/kernel/debug/tracing/instances"), Path("/sys/kernel/tracing/instances")):
        require(not any(base.glob("mqe-o12-*")), "TRACE_PRESENT")
    require(not os.path.lexists(nav.PROFILE/sr.CACHE/".masqelec-reservation"/adaptive.RECORD),
            "RESERVATION_PRESENT")
    return backend_normal_snapshot()


def backend_normal_snapshot():
    backend = unit(BACKEND)
    require(backend.get("ActiveState") == "active" and
            backend.get("MainPID", "").isdecimal() and int(backend["MainPID"]) > 0 and
            bool(backend.get("InvocationID")), "BACKEND_STATUS_UNAVAILABLE")
    pid = int(backend["MainPID"])
    state = cloud_daemon.status(expected_pid=pid)
    require(state is not None, "BACKEND_STATUS_UNAVAILABLE")
    require(state["mode"] == "NORMAL", "BACKEND_NOT_NORMAL")
    snapshot = protected()
    require(snapshot["units"][BACKEND] == backend, "BACKEND_STATUS_CHANGED")
    return snapshot


def replace(path, raw, mode):
    if raw is None:
        path.unlink(missing_ok=True)
        _sync(path.parent)
        return
    fd, tmp = tempfile.mkstemp(prefix=".e1-", dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as stream:
            os.fchmod(stream.fileno(),mode)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp,path)
        _sync(path.parent)
    finally:
        if os.path.lexists(tmp):
            os.unlink(tmp)


def restore(addon, source, backup, rows):
    # Check every path before changing anything, including after interrupted apply.
    originals = {}
    for rel,row in rows.items():
        require(rel in FILES and known_original(rel, row["before"]) and
                type(row["mode"]) is int and 0 <= row["mode"] <= 0o777 and not row["mode"] & 0o022, "JOURNAL_PATH")
        old = row["before"]
        new = read(source/rel)
        raw = read(addon/rel)
        require(new is not None and blob(new)==row["after"] and
                (blob(raw) if raw is not None else None) in (old,row["after"]), "ROLLBACK_CONFLICT:"+rel)
        original = None if old is None else read(backup/rel.replace("/","__"))
        require((blob(original) if original is not None else None)==old and
                original_matches(rel, original), "BACKUP_INVALID")
        require(raw == new or raw == original, "ROLLBACK_CONFLICT:"+rel)
        originals[rel]=original
    for rel in reversed(FILES):
        if rel in rows:
            replace(addon/rel,originals[rel],rows[rel]["mode"])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("check","apply","verify","rollback"))
    parser.add_argument("--backup",type=Path,required=True)
    parser.add_argument("--authorize-device",action="store_true")
    args=parser.parse_args()
    require(args.operation in ("check","verify") or args.authorize_device,"AUTHORIZATION_REQUIRED")
    backup=args.backup
    require(backup.parent==Path("/storage") and backup.name.startswith("o12-e1-backup-"), "BACKUP_PATH")
    with ExitStack() as stack:
        # Same locks as the existing backend reload and pilot controller.
        for name in ("backend-activation","mixed-work","admission","squashfs-policy","active"):
            stack.enter_context(q._lock(name,fcntl.LOCK_EX|fcntl.LOCK_NB,q.ROOT))
        before=gate()
        rows=plan(SOURCE,ADDON)
        if args.operation=="check":
            print("OVERLAY_FILES_PENDING="+str(len(rows)))
            print("E1_PREFLIGHT=PASS")
            return
        if args.operation=="apply":
            require(bool(rows),"NOTHING_TO_APPLY")
            backup.mkdir(mode=0o700)
            _private_dir(backup)
            for rel,row in rows.items():
                if row["before"] is not None:
                    _write_new(backup/rel.replace("/","__"),read(ADDON/rel))
            # Persist the complete recovery journal before the first change.
            record={"rows":rows,"protected":before}
            _write_new(backup/"journal.json",json.dumps(record).encode())
            _sync(backup)
            _sync(backup.parent)
            try:
                for rel,row in rows.items():
                    replace(ADDON/rel,read(SOURCE/rel),row["mode"])
                require(not plan(SOURCE,ADDON),"OVERLAY_VERIFY")
                after=protected()
                require(stable_media(before,after) and before["units"][BACKEND]==after["units"][BACKEND],"MEDIA_CHANGED")
            except Exception:
                restore(ADDON,SOURCE,backup,rows)
                raise
            print("OVERLAY=INSTALLED_BACKEND_RELOAD_PENDING")
        else:
            _private_dir(backup)
            record=json.loads(read(backup/"journal.json"))
            if args.operation=="rollback":
                restore(ADDON,SOURCE,backup,record["rows"])
                print("OVERLAY=ROLLED_BACK_BACKEND_RELOAD_PENDING")
            else:
                require(not rows,"OVERLAY_INCOMPLETE")
                require(stable_media(record["protected"],before),"MEDIA_CHANGED")
                require(before["units"][BACKEND]["InvocationID"] != record["protected"]["units"][BACKEND]["InvocationID"],
                        "BACKEND_RELOAD_PENDING")
                print("OVERLAY=PASS_BACKEND_RELOADED")
        print("PHYSICAL_VALIDATION=HOLD")


if __name__=="__main__":
    try:
        main()
    except Exception as error:
        print("E1=HOLD")
        reason=str(error)
        safe=isinstance(error,ValueError) and len(reason)<200 and all(c.isalnum() or c in "_:/.-" for c in reason)
        print("REASON="+(reason if safe else type(error).__name__))
        if isinstance(error, PlanConflict):
            for conflict in error.reasons:
                print("CONFLICT="+conflict)
        raise SystemExit(1)
