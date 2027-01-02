#!/usr/bin/env python3
"""Common MASTER/CLIENT NG/NE preflight; staging limited to the existing NG pilot.

No mount, service restart, catalogue publication, credentials or save changes.
Run from the installed addon directory with PYTHONPATH set to that directory.
"""
import argparse
from contextlib import ExitStack, contextmanager
import hashlib
import math
import re
import os
from pathlib import Path
import shutil
import stat
import subprocess

from lib import gaming, gaming_editorial, gaming_native_fuse as fuse
from lib import gaming_port_calibration_platform as calibration_platform
from lib import gaming_native_catalog as nc, gaming_native_tree as tree
from lib import gaming_navigation as nav, gaming_remote_direct as direct
from lib import gaming_slot3_runtime as slot, gaming_squashfs_runtime as sr
from lib import gaming_squashfs_volume as volumes, gaming_squashfs_adaptive as adaptive
from lib import quiesce as q, gaming_mixed as mixed, native_port_manifest as native
from lib.rclone_two_mount_journal import _private_dir, _replace_private, _sync


def platform():
    native.require(os.geteuid() == 0 and gaming_editorial.role() in ("MASTER", "CLIENT"), "DEVICE_ROLE_REQUIRED")
    target = calibration_platform.require_target()
    print("TARGET="+target)
    missing = [tool for tool in sr.TOOLS if not shutil.which(tool)]
    print("MISSING_TOOLS=" + (",".join(missing) or "NONE"))
    native.require(not missing, "SQUASHFS_TOOLS_UNAVAILABLE")
    native.require("squashfs" in Path("/proc/filesystems").read_text().split(), "SQUASHFS_KERNEL_UNAVAILABLE")
    # Actual DM table creation and mmap are separately qualified on device.
    return gaming.BOOT.read_text().strip()


def idle_session(root, boot, restored):
    """Distinguish a retired local/USB navigation pin from a live session.

    Caller holds mixed-work and admission. NORMAL is written after retirement
    by gaming.dispatch; a retained view is metadata, not a game reservation.
    Never mutate the journal or accept a stale/mismatched owner.
    """
    native.require(not q.closed(root) and q.read_state(root, mixed.GAME) is None,
                   "SESSION_ACTIVE")
    session = q.read_state(root, gaming.SESSION)
    view = q.read_state(root, mixed.VIEW)
    if session is None:
        native.require(view is None, "SESSION_ACTIVE")
        return
    sid = session.get("id")
    try:
        valid_id = gaming.uuid_text(sid)
    except (ValueError, TypeError, AttributeError):
        valid_id = False
    native.require(valid_id and session.get("boot_id") == boot
                   and session.get("mode") == "NORMAL"
                   and session.get("source") in gaming.SOURCES
                   and session.get("resources") == []
                   and session.get("local_pilot", False) is False,
                   "SESSION_ACTIVE")
    retired = q.read_state(root, "retired-" + sid)
    native.require(retired in ({"result": "RELEASED"}, {"result": "CANCELLED"}),
                   "SESSION_RETIREMENT_UNVERIFIED")
    if retired["result"] == "RELEASED":
        original = session.get("kodi_invocation")
        started, confirmed = session.get("started"), session.get("confirmed_at")
        native.require(type(original) is str and re.fullmatch(r"[a-f0-9]{32}", original)
                       and original != "0"*32 and original != restored
                       and type(started) in (int, float) and type(confirmed) in (int, float)
                       and 0 <= started <= confirmed <= 2**53
                       and math.isfinite(started) and math.isfinite(confirmed),
                       "KODI_RECOVERY_PROOF_REQUIRED")
    if view is not None:
        expiry = view.get("expires_at")
        native.require(retired["result"] == "RELEASED"
                       and view.get("boot") == boot and view.get("session") == sid
                       and native.valid_hash(view.get("generation"))
                       and type(expiry) in (int, float) and 0 < expiry <= 2**53
                       and math.isfinite(expiry), "SESSION_VIEW_UNVERIFIED")


@contextmanager
def pilot_fence(root=None):
    """Use the same nonblocking lock order as native prepare and staging."""
    root = q.ROOT if root is None else root
    with ExitStack() as stack:
        for lock in ("mixed-work", "admission", "squashfs-policy"):
            stack.enter_context(q._lock(lock, mixed.EXCLUSIVE, root))
        yield


def safe(*, require_receipts=True):
    restored = gaming.recovery_safe()
    native.require(restored is not None, "KODI_RECOVERY_PROOF_REQUIRED")
    native.require(mixed.game_unit()[0] == "EXITED", "GAME_ACTIVE")
    idle_session(q.ROOT, gaming.BOOT.read_text().strip(), restored)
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
    target = calibration_platform.require_target()
    native.require(body["schema"] == sr.sq.VERITY_SCHEMA,
                   "SQUASHFS_TARGET")
    calibration_platform.profile(body, target)
    size = body["image"]["bytes"]
    native.require(size <= sr.cache_policy.read(nav.PROFILE)["budget"], "USB_REQUIRED")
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
    row = {"boot": boot, "schema": calibration_platform.PIN_SCHEMA, "target": target, "generation": selected.navigation["generation"],
           "manifest_digest": selected.digest, "descriptor_sha256": hashlib.sha256(raw).hexdigest()}
    return row, body, raw, payload


def private_dir(path):
    if not os.path.lexists(path):
        path.mkdir(mode=0o700)
        _sync(path.parent)
    _private_dir(path)


def stage(row, raw, payload):
    target = calibration_platform.runtime_target()
    native.require(row.get("schema") == calibration_platform.PIN_SCHEMA, "SQUASHFS_PILOT")
    calibration_platform.authorization_target(row, boot=True, expected=target)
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
    q.write_state(base, sr.AUTHORIZATION, {k: v for k, v in row.items() if k != "boot"})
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
        native.require(os.geteuid() == 0 and gaming_editorial.role() in ("MASTER", "CLIENT"), "DEVICE_ROLE_REQUIRED")
        calibration_platform.runtime_target()
        boot = gaming.BOOT.read_text().strip()
    else:
        boot = platform()
        if args.operation == "stage":
            calibration_platform.runtime_target()
    # Even read-only check holds admission while validating the snapshot.
    # No lock persists after this operation; a later pilot needs its own proof.
    with pilot_fence():
        safe(require_receipts=args.operation != "disarm")
        if args.operation == "disarm":
            base = nav.PROFILE/sr.DIRECTORY
            target = calibration_platform.runtime_target()
            persistent = None
            if os.path.lexists(base/sr.AUTHORIZATION):
                _private_dir(base)
                persistent = q.read_state(base, sr.AUTHORIZATION)
                calibration_platform.authorization_target(persistent, expected=target)
            live = q.read_state(q.ROOT, sr.PILOT)
            if live is not None:
                calibration_platform.authorization_target(live, boot=True, expected=target)
            # Check both pins before changing either. Never revoke another target.
            if persistent is not None:
                (base/sr.AUTHORIZATION).unlink()
                _sync(base)
            if live is not None:
                (q.ROOT/sr.PILOT).unlink()
                _sync(q.ROOT)
            print("PILOT_DISARMED=PASS")
            print("CACHE_PRESERVED=YES")
        else:
            row, body, raw, payload = inputs(boot, args.descriptor, args.sha256, args.tree)
            safe()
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
