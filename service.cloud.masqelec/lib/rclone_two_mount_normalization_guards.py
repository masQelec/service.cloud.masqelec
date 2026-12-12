"""Read-only operational guards for normalization recovery."""

import os
import json
import stat

from lib import rclone_mount_isolation as isolation
from lib import rclone_two_mount_plan as plan
from lib import rclone_two_mount_rollout as rollout
from lib import rclone_two_mount_health as health
from lib import rclone_two_mount_startup_stage as stage
from lib import rclone_two_mount_early_boot_recovery as early
from lib import rclone_two_mount_kodi_idle as kodi_idle
from lib import tvheadend_activity as activity

MAX_MOUNTINFO = 1024 * 1024

TARGETS = {
    target: remote + ":" + folder
    for _, remote, folder, target in isolation.MOUNT_SPECS
}

ROOTS = tuple(plan.FUSE_ROOTS)

PROTECTED = tuple(TARGETS) + ROOTS

LIBRARY_CONDITIONS = (
    "Library.IsScanningVideo",
    "Library.IsScanningMusic",
    "Library.IsCleaningVideo",
    "Library.IsCleaningMusic",
)


def read_mountinfo():

    with open("/proc/self/mountinfo", "rb") as stream:
        raw = stream.read(MAX_MOUNTINFO + 1)

    if not raw or len(raw) > MAX_MOUNTINFO:
        raise ValueError("Invalid mount inventory")

    return raw


def protected_mounts(raw):

    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "strict")

    if (
        not isinstance(raw, str)
        or not raw.strip()
        or len(raw) > MAX_MOUNTINFO
    ):
        raise ValueError("Invalid mount inventory")

    entries = health.mount_entries(raw)

    counts = {}

    for line in raw.splitlines():

        left = line.partition(" - ")[0].split()

        if len(left) < 6:
            raise ValueError("Invalid mount entry")

        target = health._decode(left[4])

        if any(
            target == path
            or target.startswith(path + "/")
            for path in PROTECTED
        ):
            counts[target] = counts.get(target, 0) + 1

    if any(count != 1 for count in counts.values()):
        raise ValueError("Stacked mounts")

    return {
        path: entries[path]
        for path in counts
    }


def mounts_clear(raw):

    try:
        return protected_mounts(raw) == {}
    except (OSError, ValueError, TypeError, UnicodeError):
        return False


def legacy_layout_healthy(raw):

    try:

        entries = protected_mounts(raw)

        if set(entries) != set(TARGETS):
            return False

        devices = set()

        for path, source in TARGETS.items():

            entry = entries[path]

            if (
                entry["fstype"] != "fuse.rclone"
                or entry["fsroot"] != "/"
                or entry["source"] != source
                or entry["device"] in devices
            ):
                return False

            devices.add(entry["device"])

        return len(devices) == 4

    except (
        OSError, ValueError, TypeError,
        KeyError, UnicodeError
    ):
        return False


def runtime_idle(rpc_call, api_get, condition):

    try:

        if not all(
            callable(fn)
            for fn in (rpc_call, api_get, condition)
        ):
            return False

        def library_idle():
            return all(
                condition(name) is False
                for name in LIBRARY_CONDITIONS
            )

        return (
            library_idle()
            and kodi_idle.is_playback_idle(rpc_call)
            and activity.check_activity(
                rpc_call, api_get
            ).allowed is True
            and library_idle()
            and kodi_idle.is_playback_idle(rpc_call)
        )

    except Exception:
        return False


def boot_idle(api_get, process_absent=None):

    process_absent = (
        early.kodi_process_absent
        if process_absent is None
        else process_absent
    )

    try:

        if process_absent() is not True:
            return False

        def absent_kodi_rpc(raw):

            request = json.loads(raw)

            if (
                request.get("method") != "Player.GetActivePlayers"
                or request.get("id") != 1
                or process_absent() is not True
            ):
                raise ValueError("Kodi activity unknown")

            return json.dumps({
                "jsonrpc": "2.0",
                "id": 1,
                "result": []
            })

        result = activity.check_activity(
            absent_kodi_rpc, api_get
        )

        return (
            result.allowed is True
            and process_absent() is True
        )

    except Exception:
        return False


def canonical_unit_layout(unit_dir):

    try:

        directory = os.lstat(unit_dir)

        if not stat.S_ISDIR(directory.st_mode):
            return False

        units = {}

        for name in rollout.LEGACY_SERVICES:

            if os.path.lexists(
                os.path.join(unit_dir, name + ".d")
            ):
                return False

            units[name] = stage._read_file(
                os.path.join(unit_dir, name)
            )[0]

        for name in (
            rollout.NEW_SERVICES
            + rollout.BIND_SERVICES
        ):
            if any(
                os.path.lexists(
                    os.path.join(unit_dir, name + suffix)
                )
                for suffix in ("", ".d")
            ):
                return False

        return plan.validate_legacy_units(units) is True

    except Exception:
        return False


class OperationalGuards:

    def __init__(
        self, unit_dir, *,
        idle, mount_reader=None
    ):

        self.unit_dir = unit_dir
        self.idle_callback = idle

        self.mount_reader = (
            read_mountinfo
            if mount_reader is None
            else mount_reader
        )

    def idle(self):

        try:
            return self.idle_callback() is True
        except Exception:
            return False

    def mounts_clear(self):

        try:
            return mounts_clear(self.mount_reader())
        except Exception:
            return False

    def layout_verified(self):

        return canonical_unit_layout(self.unit_dir)

    def live_health(self):

        try:
            return legacy_layout_healthy(
                self.mount_reader()
            )
        except Exception:
            return False


def run_live(*, authorized=False, headless=False,
             rpc_call=None, condition=None):

    """Explicit operational entry. Not automatically scheduled."""

    from lib import constants
    from lib import pvr_http
    from lib import rclone_two_mount_normalization_recovery as recovery

    if authorized is not True:
        return "BLOCKED_NOT_AUTHORIZED"

    if os.geteuid() != 0:
        return "BLOCKED_NOT_ROOT"

    if not all(
        getattr(constants, name, False) is True
        for name in (
            "RCLONE_TWO_MOUNT_FEATURE_ALLOWED",
            "RCLONE_TWO_MOUNT_AUTO_RECOVERY_ENABLED",
            "RCLONE_TWO_MOUNT_ROLLBACK_GATE_PASSED",
        )
    ):
        return "BLOCKED_RELEASE_GATES"

    if headless is True:

        idle = lambda: boot_idle(
            pvr_http._tvh_api_get_json
        )

    elif headless is False:

        if not callable(rpc_call) or not callable(condition):
            return "BLOCKED_MISSING_RUNTIME_GUARDS"

        idle = lambda: runtime_idle(
            rpc_call,
            pvr_http._tvh_api_get_json,
            condition
        )

    else:
        return "BLOCKED_INVALID_MODE"

    checks = OperationalGuards(
        stage.LEGACY_UNIT_DIR,
        idle=idle
    )

    return recovery.tick(
        early.live.TXN_PARENT,
        stage.LOCAL_CONF,
        stage.LEGACY_UNIT_DIR,
        rollout.STATE_PATH,
        authorized=True,
        idle=checks.idle,
        mounts_clear=checks.mounts_clear,
        layout_verified=checks.layout_verified,
        live_health=checks.live_health
    )


def run_scheduled(*, headless=False,
                  rpc_call=None, condition=None):

    """Scheduled normalization guarded by independent release approval."""

    from lib import constants

    if getattr(
        constants,
        "RCLONE_TWO_MOUNT_NORMALIZATION_AUTO_ENABLED",
        False
    ) is not True:
        return "DISABLED"

    try:

        return run_live(
            authorized=True,
            headless=headless,
            rpc_call=rpc_call,
            condition=condition
        )

    except Exception:
        return "NORMALIZATION_RECOVERY_REQUIRED"
