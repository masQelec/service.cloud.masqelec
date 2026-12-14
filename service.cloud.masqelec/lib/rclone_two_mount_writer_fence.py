"""Cooperative cross-process and cross-thread writer exclusion.

All participants must acquire this fence before entering
a mutable storage lifecycle operation.

Native rclone processes require independent verification.
"""

import os
import threading
from contextlib import contextmanager, nullcontext

from lib import quiesce, rclone_two_mount_journal as journal

FENCE_PARENT = (
    "/storage/.config/masqelec/rclone-writer-fence"
)


class Lease:

    def __init__(self):
        self._pid = os.getpid()
        self._thread = threading.current_thread()
        self._active = True

    def owned(self):
        return (
            self._active
            and self._pid == os.getpid()
            and self._thread is threading.current_thread()
        )

    def _release(self):
        self._active = False


@contextmanager
def hold(parent=None):
    """Acquire the private non-reentrant writer fence.

    BlockingIOError means another participant owns it.
    Acquire this fence before individual transaction locks.

    Never remove the lock file during ordinary operation.
    """
    parent = FENCE_PARENT if parent is None else parent

    admission = quiesce.operation() if parent == FENCE_PARENT else nullcontext()
    with admission, journal.locked(parent):

        lease = Lease()

        try:
            yield lease
        finally:
            lease._release()


def normalization_pending(parent=None, *, allow_rollback=False):
    """Distinguish normalization from unfinished migration rollback."""

    from lib import rclone_two_mount_boot_guard as guard
    from lib import rclone_two_mount_rollout as rollout

    parent = guard.TXN_PARENT if parent is None else parent

    tx = os.path.join(parent, rollout.CANDIDATE_ID)

    def exists_or_unknown(path):
        try:
            os.lstat(path)
            return True
        except FileNotFoundError:
            return False
        except OSError:
            return True

    # These markers always belong to normalization.
    if exists_or_unknown(
        os.path.join(parent, guard.ARCHIVE_PENDING)
    ):
        return True

    if exists_or_unknown(
        os.path.join(tx, "normalization.json")
    ):
        return True

    candidate = os.path.join(
        tx, "canonical-recovery-candidate.conf"
    )

    if not exists_or_unknown(candidate):
        return False

    # An unfinished rollback may already have staged its
    # private recovery config. Let its own coordinator finish.
    # Ordinary workers remain blocked.
    if allow_rollback is True:
        try:
            if journal.phase(tx) == "rollback_required":
                return False
        except (OSError, ValueError, TypeError, UnicodeError):
            return True

    return True


def run_serialized(
    operation, *,
    recovery=False,
    feature_allowed=False,
    parent=None,
    txn_parent=None
):
    """Run one complete worker under the common writer fence.

    Recovery workers may inspect an interrupted migration.
    They must not compete with normalization or client recovery.

    Operation exceptions propagate to the original caller.
    """

    from contextlib import ExitStack
    from lib import rclone_two_mount_boot_guard as guard

    if not callable(operation):
        raise TypeError("Invalid storage operation")

    with ExitStack() as stack:

        try:
            lease = stack.enter_context(hold(parent))
        except BlockingIOError:
            return "DEFERRED_WRITER_BUSY"
        except (OSError, ValueError):
            return "BLOCKED_WRITER_FENCE"

        if not lease.owned():
            return "BLOCKED_WRITER_FENCE"

        if guard.legacy_recovery_pending():
            return "BLOCKED_LEGACY_RECOVERY"

        if normalization_pending(
            txn_parent,
            allow_rollback=recovery is True
        ):
            return "BLOCKED_NORMALIZATION_PENDING"

        if recovery is True:

            if guard.client_recovery_pending():
                return "BLOCKED_CLIENT_RECOVERY"

        else:

            options = {
                "feature_allowed": feature_allowed is True
            }

            if txn_parent is not None:
                options["parent"] = txn_parent

            if guard.recovery_required(**options):
                return "BLOCKED_STORAGE_RECOVERY"

        operation()

        return "EXECUTED"
