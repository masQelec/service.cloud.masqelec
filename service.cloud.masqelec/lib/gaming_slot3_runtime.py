"""Persistent, read-only GamingCloud mount for the unified NG account."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from . import gaming_mount_view as view, gaming_storage, quiesce
from . import rclone_conf_merge as conf
from . import rclone_runtime_update as runtime
from . import rclone_token_policy as policy
from . import rclone_two_mount_atomic_install as atomic
from . import rclone_two_mount_client_systemd as account_systemd
from . import rclone_two_mount_health as health
from . import rclone_two_mount_journal as journal
from . import rclone_two_mount_plan as plan
from . import rclone_two_mount_startup_stage as stage

READER = "gaming_1"
CRYPT = "users_gaming_1"
ACCOUNT = Path(plan.GAMING_CONF)
UNIT_DIR = Path(stage.LEGACY_UNIT_DIR)
ADDON = "/storage/.kodi/addons/service.cloud.masqelec"
PROFILE = runtime.ROOT / "gaming"
MAX_CONF = 24 * 1024
DIR_CACHE_TIME = "5m"
POLL_INTERVAL = "1m"

UNITS = {
    runtime.GAMING_MOUNT: f"""[Unit]
Description=Cloud masQelec GamingCloud slot 3
After=network-online.target
RequiresMountsFor=/storage

[Service]
Type=notify
NotifyAccess=main
WorkingDirectory={ADDON}
ExecStart=/usr/bin/python3 -EBs -m lib.gaming_slot3_runtime mount
ExecStartPost=/usr/bin/python3 -EBs -m lib.gaming_slot3_runtime mark-root
ExecStopPost=/usr/bin/python3 -EBs -m lib.gaming_slot3_runtime clean-root
KillSignal=SIGINT
UMask=0077
LimitCORE=0
TimeoutStartSec=55
TimeoutStopSec=30
""",
    runtime.GAMING_BIND: f"""[Unit]
Description=Cloud masQelec GamingCloud read-only view
BindsTo={runtime.GAMING_MOUNT}
After={runtime.GAMING_MOUNT}

[Service]
Type=oneshot
RemainAfterExit=yes
WorkingDirectory={ADDON}
ExecStart=/usr/bin/python3 -EBs -m lib.gaming_slot3_runtime bind
ExecStop=/usr/bin/python3 -EBs -m lib.gaming_slot3_runtime unbind
TimeoutStartSec=30
TimeoutStopSec=20
""",
}


def fingerprint(raw, media):
    if not 0 < len(raw) <= MAX_CONF:
        raise ValueError("Invalid Gaming profile size")
    config = policy.sections(raw)
    if set(config) != {READER, CRYPT}:
        raise ValueError("Invalid Gaming account inventory")
    reader, crypt = config[READER], config[CRYPT]
    if (set(reader) - {"type", "token", "drive_id", "drive_type", "root_folder_id",
                       "client_id", "access_scopes"}
            or reader.get("type") != "onedrive" or reader.get("drive_type") not in {"personal", "business"}
            or set(policy.oauth_tokens(raw)) != {READER}):
        raise ValueError("Invalid Gaming OAuth reader")
    keys = {key: value for key, value in crypt.items() if key in gaming_storage.CRYPT_KEYS}
    layout = {key: value for key, value in crypt.items() if key not in keys}
    if layout != {**policy.GAMING_CRYPT_LAYOUT, "remote": READER + ":"}:
        raise ValueError("Invalid Gaming crypt layout")
    gaming_storage.validate_crypt(
        ("[gaming_crypt]\n" + "".join(f"{key} = {value}\n" for key, value in keys.items())).encode(),
        media)
    identity = policy.onedrive_ids(config)
    media_ids = [policy.onedrive_ids(policy.sections(item)) for item in media]
    if (len(media_ids) != 2 or any(len(ids) != 1 for ids in media_ids)
            or media_ids[0] == media_ids[1] or any(identity.intersection(ids) for ids in media_ids)):
        raise ValueError("Gaming identity overlaps multimedia")
    static = {READER: {key: val for key, val in reader.items() if key != "token"}, CRYPT: crypt}
    return hashlib.sha256(json.dumps(static, sort_keys=True).encode()).hexdigest()


def media_configs():
    return tuple(gaming_storage.read_private(path) for path in plan.ACCOUNT_CONFS)


def topology():
    return view.observe(view.read_mountinfo(), mode="unified").state


def ensure_units():
    for name, unit in UNITS.items():
        path = UNIT_DIR / name
        raw = unit.encode()
        if os.path.lexists(path):
            runtime.trusted(path)
            if stage._read_file(path)[0] != raw:
                raise ValueError("Gaming unit differs from managed file")
        else:
            atomic.install_exclusive(str(path), raw, 0o644)
    runtime.systemctl("daemon-reload")


def receipt_path(target):
    if target == plan.GAMING_ROOT:
        return PROFILE / "root-mount"
    if target == view.VIEW:
        return PROFILE / "view-mount"
    raise ValueError("Unexpected Gaming mount target")


def mount_receipt(target, *, raw=None):
    receipt_path(target)
    raw = view.read_mountinfo() if raw is None else raw
    if not raw or len(raw) > 1024 * 1024:
        raise ValueError("Gaming mount inventory unavailable")
    entries = health.mount_entries(raw)
    if any(path.startswith(target + "/") for path in entries):
        raise ValueError("Unexpected nested Gaming mount")
    if target not in entries:
        return None
    rows = (line.partition(" - ")[0].split() for line in raw.splitlines())
    targets = [row for row in rows if health._decode(row[4]) == target]
    entry = entries[target]
    if (len(targets) != 1 or entry["source"] != CRYPT + ":" or entry["fsroot"] != "/"
            or entry["fstype"] != "fuse.rclone" or not view._readonly(targets[0][5])
            or not targets[0][0].isascii() or not targets[0][0].isdecimal()
            or not re.fullmatch(r"[0-9]+:[0-9]+", entry["device"])):
        raise ValueError("Unexpected Gaming mount identity")
    return {**view.identity(), "id": targets[0][0], "device": entry["device"]}


def owns_mount(target, actual):
    if actual is None:
        return False
    try:
        return actual == json.loads(gaming_storage.read_private(receipt_path(target)))
    except FileNotFoundError:
        return False


def mark_mount(target):
    runtime.trusted(PROFILE, directory=True, private=True)
    record = mount_receipt(target)
    if record is None:
        raise RuntimeError("Gaming mount disappeared")
    journal._replace_private(receipt_path(target), json.dumps(record).encode())


def clean_mount(target):
    path = receipt_path(target)
    actual = mount_receipt(target)
    if actual is not None:
        if not owns_mount(target, actual):
            raise ValueError("Gaming mount is not owned by this service")
        result = quiesce.run_child(["/bin/umount", target], stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=15)
        if result.returncode or mount_receipt(target) is not None:
            raise RuntimeError("Gaming unmount failed")
    try:
        path.unlink()
    except FileNotFoundError:
        return
    journal._sync(path.parent)


def stop():
    from . import gaming_slot3_sync

    gaming_slot3_sync.close()
    installed = [UNIT_DIR / unit for unit in reversed(UNITS) if os.path.lexists(UNIT_DIR / unit)]
    for path in installed:
        runtime.trusted(path)
        if stage._read_file(path)[0] != UNITS[path.name].encode():
            raise ValueError("Gaming unit differs from managed file")
        if runtime.active(path.name):
            runtime.systemctl("stop", path.name)
    if any(runtime.active(path.name) for path in installed):
        raise RuntimeError("Gaming shutdown incomplete")
    if installed:
        clean_mount(view.VIEW)
        clean_mount(plan.GAMING_ROOT)
    if topology() != "ABSENT":
        raise RuntimeError("Gaming shutdown incomplete")


def mounted_read():
    try:
        # Keep OAuth refresh in the native mount when it is healthy.
        result = quiesce.run_child(["/bin/sh", "-c", 'test -d "$1"', "test", plan.GAMING_ROOT + "/roms"],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  timeout=12)
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def probe(path):
    from . import rclone_probe

    # slot3_ready has already verified the committed shared runtime entry.
    return rclone_probe.probe(READER, str(path), lambda: str(runtime.BINARY))


def native_lock():
    return quiesce._lock(gaming_storage.NATIVE_LOCK, fcntl.LOCK_EX | fcntl.LOCK_NB, quiesce.ROOT)


def read_account():
    return gaming_storage.read_private(ACCOUNT)


def recover_client(media, idle):
    from . import gaming_slot3_sync as sync

    if not idle():
        return "DEFERRED_ACTIVITY"
    with native_lock():
        if account_systemd._writer_present(ACCOUNT):
            return "DEFERRED_GAMING_WRITER"
        candidate = sync.receive()
        if candidate is None:
            return "DEFERRED_GAMING_DELIVERY"
        revision, raw, expected = candidate
        if fingerprint(raw, media) != expected:
            raise ValueError("Gaming delivery identity mismatch")
        if os.path.lexists(ACCOUNT) and fingerprint(read_account(), media) != expected:
            raise ValueError("Gaming local profile identity mismatch")
        with tempfile.TemporaryDirectory(prefix="slot3-", dir=PROFILE) as folder:
            path = Path(folder) / "account.conf"
            journal._write_new(path, raw)
            result = probe(path)
            updated = gaming_storage.read_private(path)
            if result != "ok" or not conf.same_non_token_settings(raw, updated):
                return "DEFERRED_GAMING_AUTH"
            fingerprint(updated, media)
            if not idle():
                return "DEFERRED_ACTIVITY"
            sync.apply(revision, updated, ACCOUNT)
    return "RECOVERED_GAMING_AUTH"


def tick(role, idle, link_available):
    if not runtime.read_flag(PROFILE / "enable", b"NG\n"):
        return "GAMING_DISABLED"
    runtime.trusted(PROFILE, directory=True, private=True)
    media = media_configs()
    mount_running = runtime.active(runtime.GAMING_MOUNT)
    bind_running = runtime.active(runtime.GAMING_BIND)
    topology_before = topology()
    if topology_before == "VIEW_PRESENT_RO_UNVERIFIED" and mount_running and bind_running:
        if not all(owns_mount(target, mount_receipt(target)) for target in (plan.GAMING_ROOT, view.VIEW)):
            return "BLOCKED_GAMING_TOPOLOGY"
        if not link_available():
            return "DEFERRED_GAMING_NETWORK"
        if mounted_read():
            from . import gaming, gaming_navigation as nav, gaming_squashfs_cache_maintenance as cache
            if cache.role_allowed(role) and cache.needs_remount(gaming.BOOT.read_text().strip(),nav.PROFILE):
                from tools.gaming_squashfs_master import pilot_fence, safe
                # No service restart while a session or admission is active.
                if not idle():
                    return "DEFERRED_ACTIVITY"
                with pilot_fence():
                    safe()
                    stop()
                # Continue through the normal account and mount path now.
                # The child independently rechecks absence and all fences.
            else:
                if role == "MASTER":
                    from . import gaming_slot3_sync as sync
                    sync.publish(read_account(), media, fingerprint)
                return "GAMING_VIEW_RO"
        elif not idle():
            return "DEFERRED_ACTIVITY"
        else:
            stop()
    elif topology_before == "SLOT_PRESENT" and mount_running and not bind_running:
        if not idle():
            return "DEFERRED_ACTIVITY"
        runtime.systemctl("start", runtime.GAMING_BIND)
        return "GAMING_VIEW_RO" if topology() == "VIEW_PRESENT_RO_UNVERIFIED" else "BLOCKED_GAMING_TOPOLOGY"
    elif topology_before != "ABSENT" or mount_running or bind_running:
        if mount_running or not any(receipt_path(target).exists()
                                    for target in (view.VIEW, plan.GAMING_ROOT)):
            return "BLOCKED_GAMING_TOPOLOGY"
        if not idle():
            return "DEFERRED_ACTIVITY"
        stop()

    if not link_available():
        return "DEFERRED_GAMING_NETWORK"
    if not idle():
        return "DEFERRED_ACTIVITY"
    with native_lock():
        if account_systemd._writer_present(ACCOUNT):
            return "DEFERRED_GAMING_WRITER"
        if role == "CLIENT":
            from . import gaming_slot3_sync as sync

            sync.finish_pending(ACCOUNT)
        if os.path.lexists(ACCOUNT):
            fingerprint(read_account(), media)
            status = probe(ACCOUNT)
        else:
            status = "missing"
    if status in ("auth", "missing") and role == "CLIENT":
        result = recover_client(media, idle)
        if result != "RECOVERED_GAMING_AUTH":
            return result
    elif status != "ok":
        return "DEFERRED_GAMING_" + status.upper()
    if not idle() or topology() != "ABSENT":
        return "DEFERRED_ACTIVITY"
    for target in (Path(plan.GAMING_ROOT), Path(view.VIEW)):
        if not os.path.lexists(target):
            target.mkdir(mode=0o755)
            journal._sync(target.parent)
    if not (view.empty_target(Path(plan.GAMING_ROOT), shared=(Path(plan.GAMING_ROOT).parent,))
            and view.empty_target()):
        return "BLOCKED_GAMING_TARGET"
    ensure_units()
    if not idle():
        return "DEFERRED_ACTIVITY"
    runtime.systemctl("start", runtime.GAMING_MOUNT, runtime.GAMING_BIND)
    return "GAMING_VIEW_RO" if topology() == "VIEW_PRESENT_RO_UNVERIFIED" else "BLOCKED_GAMING_TOPOLOGY"


def mount_args():
    """Only Slot 3: metadata cache, not ROM/VFS payload preloading."""
    return [str(runtime.BINARY), "mount", CRYPT + ":", plan.GAMING_ROOT, "--config", str(ACCOUNT),
            "--read-only", "--allow-other", "--dir-cache-time", DIR_CACHE_TIME,
            "--poll-interval", POLL_INTERVAL, "--contimeout", "10s", "--timeout", "30s",
            "--log-level", "ERROR"]


def unit_action(action):
    if action in ("unbind", "clean-root"):
        clean_mount(view.VIEW if action == "unbind" else plan.GAMING_ROOT)
        return
    if action == "mark-root":
        if topology() != "SLOT_PRESENT":
            raise ValueError("Gaming root failed read-only verification")
        mark_mount(plan.GAMING_ROOT)
        return
    if (not runtime.qualified_ng() or runtime.state(runtime.ROOT) != "active"
            or not runtime.read_flag(runtime.ROOT / "enable", b"NG\n")
            or runtime.read_flag(runtime.ROOT / "rollback", b"NG\n")
            or not runtime.read_flag(PROFILE / "enable", b"NG\n")
            or quiesce.closed(quiesce.ROOT)):
        raise PermissionError("Gaming activation unavailable")
    if action == "bind":
        if (topology() != "SLOT_PRESENT" or not view.empty_target()
                or not owns_mount(plan.GAMING_ROOT, mount_receipt(plan.GAMING_ROOT))):
            raise ValueError("Gaming view target unavailable")
        if not view.invoke("attach"):
            raise RuntimeError("Gaming view mount failed")
        attached = view.observe(view.read_mountinfo(), mode="unified")
        if attached.state != "VIEW_PRESENT_RO_UNVERIFIED":
            raise RuntimeError("Gaming view failed topology verification")
        try:
            mark_mount(view.VIEW)
        except (OSError, ValueError, RuntimeError):
            if view.observe(view.read_mountinfo(), mode="unified") == attached:
                view.invoke("detach")
            raise
        return
    if action != "mount" or topology() != "ABSENT" or not view.empty_target(Path(plan.GAMING_ROOT),
                                                        shared=(Path(plan.GAMING_ROOT).parent,)):
        raise ValueError("Gaming mount target unavailable")
    with native_lock() as fd:
        if account_systemd._writer_present(ACCOUNT):
            raise PermissionError("Another Gaming writer is active")
        fingerprint(read_account(), media_configs())
        os.set_inheritable(fd, True)
        # Only the existing slot3 start applies a boot-bound signed pilot.
        # Ordinary ROM/multimedia settings are not changed.
        args = mount_args()
        from . import gaming, gaming_navigation as nav, gaming_squashfs_runtime as squash
        from . import gaming_squashfs_cache_maintenance as cache, gaming_editorial
        boot=gaming.BOOT.read_text().strip()
        if cache.role_allowed(gaming_editorial.role()):
            cache.mount_maintenance(boot,nav.PROFILE)
        elif cache.pending(nav.PROFILE/cache.CACHE) or cache.queued(nav.PROFILE) is not None:
            raise PermissionError("Cache recovery requires a verified device role")
        args += squash.pilot_mount_options(boot)
        os.execve(args[0], args, {"PATH": "/usr/bin:/bin", "LANG": "C",
                                "NOTIFY_SOCKET": os.environ["NOTIFY_SOCKET"]})


if __name__ == "__main__":
    import sys

    try:
        unit_action(sys.argv[1])
    except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError):
        sys.exit(1)

