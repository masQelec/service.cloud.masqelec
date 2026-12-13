# -*- coding: utf-8 -*-
"""Systemd early-boot runner: recovery failure is nonfatal for KodiELEC.

Only an explicitly authorized release can mutate mounts. A nonzero Kodi
startup dependency is intentionally avoided: media is optional.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lib import constants, early_log, status_messages
from lib import rclone_two_mount_client_role as client_role
from lib import rclone_two_mount_early_boot_recovery as early

_ALLOWED = frozenset({
    "NO_PENDING", "ACTIVE_NO_RECOVERY", "ROLLED_BACK",
    "ROLLED_BACK_VERIFIED",
    "BLOCKED_NOT_AUTHORIZED", "BLOCKED_FEATURE_DISABLED",
    "BLOCKED_NOT_ROOT", "BLOCKED_INCONSISTENT_STATE",
    "BLOCKED_KODI_RUNNING_OR_UNKNOWN", "BLOCKED_STATE_CHANGED",
    "MANUAL_RECOVERY_REQUIRED", "BLOCKED_NOT_CLIENT",
    "BLOCKED_NOT_ACTIVE", "BLOCKED_MEDIA",
    "BLOCKED_ROLE_UNAVAILABLE",
    "BLOCKED_WRITER_BUSY",
    "NORMALIZATION_ARCHIVED",
    "BLOCKED_NORMALIZATION_DEFERRED",
    "BLOCKED_NORMALIZATION_PENDING",
})





def recovery_route(state, mode, account_pending,
                   client_enabled, restored_verified=False):
    """Select exactly one recovery path without mutable operations."""
    if state == "INTERRUPTED":
        if mode != "unsafe" or account_pending:
            return "BLOCKED_INCONSISTENT_STATE"
        return "MIGRATION"

    if state == "ACTIVE_NO_RECOVERY":
        if mode != "active":
            return "BLOCKED_INCONSISTENT_STATE"
        if not account_pending:
            return "ACTIVE_NO_RECOVERY"
        if not client_enabled:
            return "BLOCKED_FEATURE_DISABLED"
        return "CLIENT"

    if mode == "legacy" and not account_pending:
        if state == "NO_PENDING" or restored_verified:
            return "NO_PENDING"

    return "BLOCKED_INCONSISTENT_STATE"


def _dispatch_recovery_locked():
    from lib import rclone_two_mount_boot_guard as guard
    from lib import rclone_two_mount_rollout as rollout
    from lib import rclone_two_mount_journal as journal

    if guard.legacy_recovery_pending() is True:
        return "BLOCKED_INCONSISTENT_STATE"

    state = early.interrupted_state(
        early.live.TXN_PARENT, rollout.STATE_PATH
    )
    mode = rollout.mode(True)
    pending = guard.client_recovery_pending()

    restored = False
    if state == "BLOCKED_INCONSISTENT_STATE" and mode == "legacy":
        txn = os.path.join(
            early.live.TXN_PARENT, rollout.CANDIDATE_ID
        )
        if os.path.lexists(txn):
            restored = (
                journal.phase(txn) == "legacy_restored"
                and not guard.recovery_required(
                    feature_allowed=True
                )
            )

    route = recovery_route(
        state, mode, pending,
        getattr(
            constants,
            "RCLONE_TWO_MOUNT_CLIENT_RECOVERY_ENABLED",
            False
        ) is True,
        restored_verified=restored
    )

    if route == "MIGRATION":
        return early.execute(
            authorized=True,
            rollback_verified=getattr(
                constants,
                "RCLONE_TWO_MOUNT_ROLLBACK_GATE_PASSED",
                False
            ) is True
        )

    if route == "CLIENT":
        from lib import rclone_two_mount_client_early_boot as client
        role = client._get_role()

        if role not in ("MASTER", "CLIENT"):
            return "BLOCKED_ROLE_UNAVAILABLE"
        if not client_role.allowed(role):
            return "BLOCKED_NOT_CLIENT"

        return client.execute(authorized=True)

    return route


def dispatch_recovery():
    """Serialize early boot against ordinary storage workers."""

    from lib import rclone_two_mount_writer_fence as fence
    from lib import rclone_two_mount_normalization_guards as normalizer

    normalization = normalizer.run_scheduled(headless=True)

    if normalization == "NORMALIZATION_ARCHIVED":
        return normalization

    if normalization not in ("NO_PENDING", "DISABLED"):

        if normalization.startswith("DEFERRED_"):
            return "BLOCKED_NORMALIZATION_DEFERRED"

        return "BLOCKED_NORMALIZATION_PENDING"

    try:
        with fence.hold() as lease:

            if not lease.owned():
                return "MANUAL_RECOVERY_REQUIRED"

            if fence.normalization_pending(
                allow_rollback=True
            ):
                # R39 will provide the dedicated normalization route.
                return "BLOCKED_INCONSISTENT_STATE"

            return _dispatch_recovery_locked()

    except BlockingIOError:
        return "BLOCKED_WRITER_BUSY"

    except (OSError, ValueError):
        return "MANUAL_RECOVERY_REQUIRED"


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args != ["--recover"]:
        print("MASQELEC_EARLY_BOOT=INVALID_MODE")
        return 0  # Kodi must never be blocked by this optional component.
    # Independent, explicitly opted-in fake data rehearsal. The real
    # migration remains gated off and cannot be authorized by this hook.
    # Rollback gate and feature gates are independent of systemd installation.
    try:
        result = dispatch_recovery()
    except Exception:
        # No traceback or exception text: they might contain path/token data.
        result = "MANUAL_RECOVERY_REQUIRED"
    if result not in _ALLOWED:
        result = "MANUAL_RECOVERY_REQUIRED"
    print("MASQELEC_EARLY_BOOT=" + result)
    if result in ("MANUAL_RECOVERY_REQUIRED", "BLOCKED_INCONSISTENT_STATE"):
        level = "ERROR"
    else:
        level = "WARNING" if result.startswith("BLOCKED") else "INFO"
    _, display = status_messages.mount_status(result)
    early_log.emit(f"Recuperación de montajes. {display}", level)
    return 0  # Media failure must not prevent independent Kodi services.


if __name__ == "__main__":
    sys.exit(main())
