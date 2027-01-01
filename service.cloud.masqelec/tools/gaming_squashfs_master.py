#!/usr/bin/env python3
"""Operator-only staging/preflight for the existing MASTER NG SquashFS pilot.

No mount, service restart, catalogue publication, credentials or save changes.
Run from the installed addon directory with PYTHONPATH set to that directory.
"""
import argparse
from contextlib import ExitStack
import hashlib
import os
from pathlib import Path
import shutil
import stat
import subprocess

from lib import gaming, gaming_editorial, gaming_native_fuse as fuse
from lib import gaming_native_catalog as nc, gaming_native_tree as tree
from lib import gaming_navigation as nav, gaming_remote_direct as direct
from lib import gaming_slot3_runtime as slot, gaming_squashfs_runtime as sr
from lib import gaming_squashfs_volume as volumes, gaming_squashfs_adaptive as adaptive
from lib import quiesce as q, gaming_mixed as mixed, native_port_manifest as native
from lib.rclone_two_mount_journal import _private_dir, _replace_private, _sync


def platform():
    native.require(os.geteuid() == 0 and fuse.target() == "NG"
                   and gaming_editorial.role() == "MASTER", "MASTER_NG_REQUIRED")
    missing = [tool for tool in sr.TOOLS if not shutil.which(tool)]
    print("MISSING_TOOLS=" + (",".join(missing) or "NONE"))
    native.require(not missing, "SQUASHFS_TOOLS_UNAVAILABLE")
    native.require("squashfs" in Path("/proc/filesystems").read_text().split(), "SQUASHFS_KERNEL_UNAVAILABLE")
    # Actual DM table creation and mmap are separately qualified on device.
    return gaming.BOOT.read_text().strip()


def safe(*, require_receipts=True):
    native.require(gaming.recovery_safe() is not None, "KODI_RECOVERY_PROOF_REQUIRED")
    unit = "masqelec-retro-game.service"
    group = "/system.slice/"+unit
    fields = dict(line.split("=", 1) for line in subprocess.check_output(
        ["/usr/bin/systemctl", "show", unit, "-p", "LoadState", "-p", "ActiveState",
         "-p", "MainPID", "-p", "Job"], text=True).splitlines())
    native.require(fields["LoadState"] in ("loaded", "not-found")
                   and fields["ActiveState"] in ("inactive", "failed")
                   and fields["MainPID"] == "0" and fields["Job"] in gaming.NO_JOB
                   and not gaming._processes((group,))[group], "GAME_ACTIVE")
    native.require(all(q.read_state(q.ROOT, name) is None for name in
                       (gaming.SESSION, mixed.GAME, mixed.VIEW))
                   and not q.closed(q.ROOT), "SESSION_ACTIVE")
    native.require(not any(a[4].startswith(("/run/masqelec-j4-", str(q.ROOT)+"/projection-",
                                             "/storage/roms/ports/"))
                           for a,b in volumes.mount_rows()), "EXPERIMENTAL_MOUNT_PRESENT")
    native.require(not any(Path("/run").glob("masqelec-j4-*")), "SQUASHFS_RECOVERY_REQUIRED")
    for p in Path("/sys/block").glob("loop*/loop/backing_file"):
        value = p.read_text().strip()
        native.require(not value.startswith((slot.plan.GAMING_ROOT+"/", slot.view.VIEW+"/",
                                             "/run/masqelec-j4-")), "RESIDUAL_LOOP")
    cache = nav.PROFILE/sr.CACHE
    if os.path.lexists(cache):
        _private_dir(cache)
        lease = cache/".masqelec-reservation"
        if os.path.lexists(lease):
            _private_dir(lease)
            native.require(q.read_state(lease, adaptive.RECORD) is None, "SQUASHFS_RECOVERY_REQUIRED")
    if require_receipts:
        direct.receipts()


def inputs(boot, descriptor, expected, hash_tree):
    raw = fuse.checked(descriptor, expected, native.LIMIT)
    doc = direct.document()
    envelope = nc.authenticated_embedded(doc)
    native.require(envelope is not None, "NATIVE_SELECTION_UNVERIFIED")
    public = nav.navigation_key()
    selected = tree.Selection(envelope, doc["manifest"], public)
    body = sr.sq.authenticate(raw, selected.port, public)
    native.require(body["schema"] == sr.sq.VERITY_SCHEMA and sr.TARGET in body["profiles"],
                   "SQUASHFS_TARGET")
    size = body["image"]["bytes"]
    native.require(size <= sr.BUDGET, "USB_REQUIRED")
    v = body["verity"]
    payload = fuse.checked(hash_tree, v["tree_sha256"], v["tree_bytes"])
    native.require(len(payload) == v["tree_bytes"], "SQUASHFS_TREE_SIZE")
    root = Path(slot.plan.GAMING_ROOT)
    image = root/body["image"]["path"]
    receipt = volumes.remote_check(root, image)
    info = image.stat()
    native.require(image.resolve(strict=True) == image and stat.S_ISREG(info.st_mode)
                   and info.st_size == size, "SQUASHFS_REMOTE_IMAGE")
    native.require(receipt == volumes.remote_check(root, image), "MOUNT_CHANGED")
    row = {"boot": boot, "generation": selected.navigation["generation"],
           "manifest_digest": selected.digest, "descriptor_sha256": hashlib.sha256(raw).hexdigest()}
    return row, body, raw, payload


def private_dir(path):
    if not os.path.lexists(path):
        path.mkdir(mode=0o700)
        _sync(path.parent)
    _private_dir(path)


def stage(row, raw, payload):
    native.require(q.read_state(q.ROOT, sr.PILOT) is None, "PILOT_ALREADY_STAGED")
    info = nav.PROFILE.lstat()
    native.require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid()
                   and not info.st_mode & 0o022, "PROFILE_UNTRUSTED")
    base, cache = nav.PROFILE/sr.DIRECTORY, nav.PROFILE/sr.CACHE
    private_dir(base)
    private_dir(cache)
    _replace_private(base/"descriptor.json", raw)
    _replace_private(base/"hash.verity", payload)
    # Reauthenticate the installed descriptor before allowing the marker.
    sr.configured_profile(row["boot"], row, nav.PROFILE)
    safe()
    q.write_state(base, sr.AUTHORIZATION, {k: row[k] for k in sr.AUTH_FIELDS})
    q.write_state(q.ROOT, sr.PILOT, row)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("check", "stage", "disarm"))
    parser.add_argument("--descriptor", type=Path)
    parser.add_argument("--sha256")
    parser.add_argument("--tree", type=Path)
    parser.add_argument("--authorize-device", action="store_true")
    args = parser.parse_args()
    if args.operation != "check" and not args.authorize_device:
        parser.error("stage/disarm require --authorize-device")
    if args.operation != "disarm" and not (args.descriptor and native.valid_hash(args.sha256) and args.tree):
        parser.error("descriptor, SHA256 and tree required")
    # Disarm still works if device tools became unavailable; never force teardown.
    if args.operation == "disarm":
        native.require(os.geteuid() == 0 and fuse.target() == "NG"
                       and gaming_editorial.role() == "MASTER", "MASTER_NG_REQUIRED")
        boot = gaming.BOOT.read_text().strip()
    else:
        boot = platform()
    with ExitStack() as stack:
        if args.operation != "check":
            for lock in ("mixed-work", "admission", "squashfs-policy"):
                stack.enter_context(q._lock(lock, mixed.EXCLUSIVE, q.ROOT))
        safe(require_receipts=args.operation != "disarm")
        if args.operation == "disarm":
            base = nav.PROFILE/sr.DIRECTORY
            if os.path.lexists(base/sr.AUTHORIZATION):
                _private_dir(base)
                q.read_state(base, sr.AUTHORIZATION)
                (base/sr.AUTHORIZATION).unlink()
                _sync(base)
            if q.read_state(q.ROOT, sr.PILOT) is not None:
                (q.ROOT/sr.PILOT).unlink()
                _sync(q.ROOT)
            print("PILOT_DISARMED=PASS")
            print("CACHE_PRESERVED=YES")
        else:
            row, body, raw, payload = inputs(boot, args.descriptor, args.sha256, args.tree)
            print("DESCRIPTOR_AUTHENTICATED=PASS")
            print("GENERATION="+row["generation"])
            print("NATIVE_MANIFEST_DIGEST="+row["manifest_digest"])
            print("IMAGE_BYTES="+str(body["image"]["bytes"]))
            print("TREE_BYTES="+str(body["verity"]["tree_bytes"]))
            print("STORAGE_FREE_BYTES="+str(shutil.disk_usage(nav.PROFILE).free))
            if args.operation == "stage":
                stage(row, raw, payload)
                print("PILOT_STAGED=PASS")
            else:
                print("PREFLIGHT=PASS")
        print("SERVICES_RESTARTED=NO")
        print("PRODUCTION=HOLD")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError, KeyError, TypeError, subprocess.SubprocessError) as error:
        # Never print arbitrary process argv, remote credentials or signing material.
        print("PREFLIGHT_OR_STAGING=BLOCKED")
        code = str(error)
        if code.isupper() and len(code) < 80 and all(c.isalnum() or c == "_" for c in code):
            print("REASON="+code)
        else:
            print("REASON="+type(error).__name__)
        raise SystemExit(1)
