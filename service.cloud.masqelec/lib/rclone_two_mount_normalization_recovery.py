"""Dedicated normalization recovery coordinator.

Explicit authorization required.
Common writer fence acquired exactly once.
No automatic activation by importing this module.
"""

import os

from lib import rclone_two_mount_rollout as rollout
from lib import rclone_two_mount_journal as journal
from lib import rclone_two_mount_normalization as norm
from lib import rclone_two_mount_normalization_runtime as runtime
from lib import rclone_two_mount_normalization_systemd as sd
from lib import rclone_two_mount_writer_fence as fence
from lib import rclone_two_mount_boot_guard as guard


ROUTES = frozenset({
    "NORMALIZE",
    "RESUME_NORMALIZATION",
    "RESUME_ARCHIVE",
})


def present(path):
    try:
        os.lstat(path)
        return True
    except FileNotFoundError:
        return False


def classify(parent, state_path, *, client_pending):

    try:

        if not present(parent):
            return "NO_PENDING"

        journal._private_dir(parent)

        folder = os.path.join(
            parent, rollout.CANDIDATE_ID
        )

        destination = runtime._read_archive_pending(parent)

        if not present(folder):

            if destination is None:
                return "NO_PENDING"

            journal._private_dir(destination)

            if (
                journal.phase(destination) != "legacy_restored"
                or norm.read_phase(destination) != "verified"
            ):
                return "BLOCKED_ARCHIVE_STATE"

            route = "RESUME_ARCHIVE"

        else:

            journal._private_dir(folder)

            phase = journal.phase(folder)
            normalization = norm.read_phase(folder)

            recovery_config = present(
                os.path.join(
                    folder,
                    "canonical-recovery-candidate.conf"
                )
            )

            if phase != "legacy_restored":

                if (
                    normalization is not None
                    or destination is not None
                ):
                    return "BLOCKED_CONFLICTING_PHASES"

                # Migration recovery owns this journal.
                return "NO_PENDING"

            if destination is not None:

                if (
                    normalization != "verified"
                    or present(destination)
                    or not recovery_config
                ):
                    return "BLOCKED_ARCHIVE_STATE"

                route = "RESUME_ARCHIVE"

            elif normalization is not None:

                if not recovery_config:
                    return "BLOCKED_RECOVERY_CONFIG"

                route = "RESUME_NORMALIZATION"

            elif recovery_config:

                route = "NORMALIZE"

            else:

                return "NO_PENDING"

        if present(state_path):
            return "BLOCKED_MODE_CONFLICT"

        if client_pending() is not False:
            return "BLOCKED_CLIENT_RECOVERY"

        return route

    except (
        OSError, ValueError, TypeError,
        KeyError, UnicodeError,
    ):
        return "BLOCKED_RECOVERY_STATE"


def tick(
    parent, canonical, unit_dir, state_path,
    *,
    authorized=False,
    fence_parent=None,
    idle=None,
    mounts_clear=None,
    layout_verified=None,
    live_health=None,
    client_pending=None,
    invoke=None
):

    if authorized is not True:
        return "BLOCKED_NOT_AUTHORIZED"

    client_pending = (
        guard.client_recovery_pending
        if client_pending is None
        else client_pending
    )

    invoke = (
        sd.systemd_command
        if invoke is None
        else invoke
    )

    try:

        with fence.hold(fence_parent) as lease:

            if guard.legacy_recovery_pending():
                return "BLOCKED_LEGACY_RECOVERY"

            route = classify(
                parent,
                state_path,
                client_pending=client_pending
            )

            if route not in ROUTES:
                return route

            callbacks = (
                idle,
                mounts_clear,
                layout_verified,
                live_health,
                client_pending,
                invoke,
            )

            if not all(callable(fn) for fn in callbacks):
                return "BLOCKED_MISSING_RUNTIME_GUARDS"

            if not lease.owned():
                return "BLOCKED_WRITER_FENCE"

            if idle() is not True:
                return "DEFERRED_ACTIVITY"

            folder = os.path.join(
                parent, rollout.CANDIDATE_ID
            )

            checks = runtime.NativeChecks(
                folder,
                layout_verified
            )

            # execute() acquires the transaction lock.
            # Do NOT call execute_fenced() here:
            # the common writer fence is already held.
            return runtime.execute(
                parent,
                canonical,
                unit_dir,
                state_path,
                authorized=True,
                archive_verified=True,
                fence_owned=lease.owned,
                idle=idle,
                writers_allowed=checks.writers_allowed,
                mounts_clear=mounts_clear,
                layout_verified=checks.layout_verified,
                live_health=live_health,
                client_pending=client_pending,
                invoke=invoke
            )

    except BlockingIOError:
        return "DEFERRED_WRITER_BUSY"

    except (OSError, ValueError, TypeError):
        return "BLOCKED_WRITER_FENCE"
