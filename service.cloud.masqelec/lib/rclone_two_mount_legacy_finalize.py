"""Conservative legacy rollback finalization.

No remote requests or service restarts.
Callers must separately coordinate OAuth writers.
"""
import os
import tempfile

from lib import rclone_conf_merge as conf
from lib import rclone_token_policy as policy
from lib import rclone_two_mount_journal as journal
from lib import rclone_two_mount_rollout as rollout
from lib import rclone_two_mount_boot_guard as guard
from lib import rclone_two_mount_startup_stage as stage


def merge_verified(current, recovery):
    """Only merge OneDrive credentials from verified recovery."""
    policy.validate_master_layout(current)
    policy.validate_master_layout(recovery)

    if not conf.same_non_token_settings(current, recovery):
        raise ValueError("RECOVERY_IDENTITY_CHANGED")

    local = policy.sections(current)
    restored = policy.sections(recovery)

    names = {
        name for name, options in local.items()
        if options.get("type", "").lower() == "onedrive"
    }

    if len(names) != 2:
        raise ValueError("INVALID_ONEDRIVE_INVENTORY")

    changed = {
        name for name in names
        if local[name]["token"] != restored[name]["token"]
    }

    merged = (
        policy.tokens_from_master(
            current, recovery, changed,
            allow_same_refresh=True
        )
        if changed else current
    )

    policy.validate_master_layout(merged)

    if not conf.same_non_token_settings(current, merged):
        raise ValueError("MERGE_STATIC_OPTIONS_CHANGED")

    observed = policy.sections(merged)

    for name in local:
        expected = (
            restored[name] if name in names else local[name]
        )

        if observed[name] != expected:
            raise ValueError("MERGE_RESULT_INVALID")

    return merged


def archive_clean_restored(adapter, *, authorized=False):
    """Archive a completed rollback with no recovery overrides.

    Never archive a journal still referenced by legacy mounts.
    Does not normalize or replace any live configuration.
    """
    if authorized is not True or not adapter.enabled:
        return "BLOCKED_NOT_AUTHORIZED"

    try:
        with journal.locked(adapter.txn_parent):

            tx = os.path.join(
                adapter.txn_parent, rollout.CANDIDATE_ID
            )

            if not os.path.lexists(tx):
                return "NO_PENDING"

            if journal.phase(tx) != "legacy_restored":
                return "BLOCKED_PHASE"

            if os.path.lexists(adapter.state_path):
                return "BLOCKED_MARKER"

            if guard.recovery_required(
                parent=adapter.txn_parent,
                state_path=adapter.state_path,
                unit_dir=adapter.unit_dir,
                feature_allowed=True
            ):
                return "BLOCKED_RECOVERY"

            if not adapter.playback_still_idle():
                return "BLOCKED_ACTIVITY"

            if not adapter.new_fully_unmounted():
                return "BLOCKED_V2_MOUNTS"

            if not adapter.legacy_preflight():
                return "BLOCKED_LEGACY_PREFLIGHT"

            if os.path.lexists(os.path.join(
                tx, "canonical-recovery-candidate.conf"
            )):
                return "BLOCKED_RECOVERY_CONFIG"

            baseline = stage._read_file(
                os.path.join(tx, "canonical.conf"),
                confidential=True
            )[0]

            if not conf.same_non_token_settings(
                baseline, adapter.baseline
            ):
                return "BLOCKED_IDENTITY"

            for unit in rollout.LEGACY_SERVICES:
                saved = stage._read_file(
                    os.path.join(tx, unit),
                    confidential=True
                )[0]

                if saved != adapter.units[unit]:
                    return "BLOCKED_UNIT_CHANGED"

            destination = tempfile.mkdtemp(
                prefix="legacy-restored-",
                dir=adapter.txn_parent
            )

            archived = os.path.join(
                destination, rollout.CANDIDATE_ID
            )

            os.rename(tx, archived)

            journal._sync(destination)
            journal._sync(adapter.txn_parent)

            return "ARCHIVED"

    except (OSError, ValueError, RuntimeError,
            TypeError, BlockingIOError):
        return "BLOCKED_LOCAL_ERROR"


def cold_mounts_verified(states, mounts_present,
                         v2_present):
    """Require explicit inactive states and zero writer PIDs."""
    if mounts_present or v2_present:
        return False

    if set(states) != set(rollout.LEGACY_SERVICES):
        return False

    return all(
        state == ("inactive", 0, 0)
        for state in states.values()
    )


def stopped_unit(unit):
    """Unknown systemd state must not be interpreted as stopped."""
    import subprocess

    try:
        result = subprocess.run(
            ["systemctl", "show", unit,
             "-p", "LoadState",
             "-p", "ActiveState",
             "-p", "MainPID",
             "-p", "ControlPID",
             "--no-pager"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=False
        )

        if result.returncode != 0:
            return False

        props = dict(
            line.split("=", 1)
            for line in result.stdout.decode(
                "ascii", "strict"
            ).splitlines()
            if "=" in line
        )

        return (
            props.get("LoadState") in (
                "loaded", "not-found"
            )
            and props.get("ActiveState") == "inactive"
            and props.get("MainPID") == "0"
            and props.get("ControlPID") == "0"
        )

    except (OSError, ValueError, UnicodeError,
            subprocess.SubprocessError):
        return False


def verify_existing_cold(adapter, current,
                         unit_stopped=stopped_unit):
    """Validate an already installed recovery config at cold boot."""
    from lib import rclone_two_mount_plan as plan
    from lib import rclone_two_mount_recovery_units as recovery_units

    if not adapter.enabled:
        raise ValueError("RECOVERY_NOT_AUTHORIZED")

    if journal.phase(adapter.txn) != "rollback_required":
        raise ValueError("RECOVERY_PHASE_INVALID")

    if guard.client_recovery_pending():
        raise ValueError("ACCOUNT_RECOVERY_PENDING")

    if not all(
        unit_stopped(unit) is True
        for unit in (
            rollout.LEGACY_SERVICES
            + rollout.NEW_SERVICES
            + rollout.BIND_SERVICES
        )
    ):
        raise ValueError("WRITER_STATE_NOT_VERIFIED")

    mounts = adapter._mounts()

    if any(
        path in mounts for path in plan.FUSE_ROOTS
    ) or any(
        target in mounts
        for _, _, _, target in plan.BIND_MAP
    ):
        raise ValueError("RECOVERY_MOUNT_CONFLICT")

    if not guard._legacy_recovery_complete(
        adapter.txn, adapter.unit_dir
    ):
        raise ValueError("RECOVERY_OVERRIDES_INVALID")

    candidate = os.path.join(
        adapter.txn, "canonical-recovery-candidate.conf"
    )

    recovered = stage._read_file(
        candidate, confidential=True
    )[0]

    for raw in (
        adapter.baseline,
        adapter.at_stop,
        current,
        recovered
    ):
        policy.validate_master_layout(raw)

        if not conf.same_non_token_settings(
            adapter.baseline, raw
        ):
            raise ValueError("RECOVERY_IDENTITY_CHANGED")

    for unit in rollout.LEGACY_SERVICES:

        folder = os.path.join(
            adapter.unit_dir, unit + ".d"
        )

        if set(os.listdir(folder)) != {
            recovery_units.DROPIN
        }:
            raise ValueError("UNEXPECTED_LEGACY_DROPIN")

        actual = stage._read_file(os.path.join(
            adapter.unit_dir, unit
        ))[0]

        if actual != adapter.units[unit]:
            raise ValueError("LEGACY_UNIT_CHANGED")

    if not all(
        unit_stopped(unit) is True
        for unit in (
            rollout.LEGACY_SERVICES
            + rollout.NEW_SERVICES
            + rollout.BIND_SERVICES
        )
    ):
        raise ValueError("WRITER_STATE_CHANGED")

    return True
