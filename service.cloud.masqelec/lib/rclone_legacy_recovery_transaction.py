"""Durable coordination of legacy storage recovery.

The operational adapter supplies all native observations and actions.
This module never accesses OAuth credentials or systemd directly.
"""

import os
import re
import json
import stat
import uuid
import tempfile

from pathlib import Path

from lib import rclone_two_mount_journal as journal
from lib import rclone_two_mount_writer_fence as fence


PHASES = (
    "PREPARED",
    "STOPPING",
    "QUIESCENT",
    "COMMITTING",
    "COMMITTED",
    "START_REQUESTED",
    "MOUNTS_HEALTHY",
    "MEDIA_VERIFIED",
)

NEXT = dict(zip(PHASES, PHASES[1:]))

STATE_FILE = "transaction.json"

MAX_STATE = 4096

DIGEST = re.compile(r"[0-9a-f]{64}")
IDENTIFIER = re.compile(r"[0-9a-f]{32}")

OBSERVATIONS = (
    "BEFORE",
    "CANDIDATE",
    "REFRESHED",
    "UNKNOWN",
)


def _valid_state(value):

    return (
        isinstance(value, dict)
        and set(value) == {
            "schema", "transaction", "plan", "phase"
        }
        and type(value["schema"]) is int
        and value["schema"] == 1
        and isinstance(value["transaction"], str)
        and IDENTIFIER.fullmatch(value["transaction"])
        and isinstance(value["plan"], str)
        and DIGEST.fullmatch(value["plan"])
        and value["phase"] in PHASES
    )


def _encode(value):

    if not _valid_state(value):
        raise ValueError("Invalid transaction state")

    return (
        json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":")
        ) + "\n"
    ).encode("ascii")


def read_state(folder):

    folder = Path(folder)

    journal._private_dir(str(folder))

    fd = os.open(
        folder / STATE_FILE,
        os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    )

    with os.fdopen(fd, "rb") as stream:

        info = os.fstat(stream.fileno())

        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o600
            or not 0 < info.st_size <= MAX_STATE
        ):
            raise ValueError("Unsafe transaction state")

        raw = stream.read(MAX_STATE + 1)

    if len(raw) > MAX_STATE:
        raise ValueError("Oversized transaction state")

    value = json.loads(raw.decode("ascii"))

    if not _valid_state(value):
        raise ValueError("Invalid transaction state")

    return value


def _advance(folder, previous, phase):

    if NEXT.get(previous["phase"]) != phase:
        raise ValueError("Invalid phase transition")

    if read_state(folder) != previous:
        raise ValueError("Transaction state changed")

    updated = dict(previous, phase=phase)

    journal._replace_private(
        str(folder / STATE_FILE),
        _encode(updated)
    )

    if read_state(folder) != updated:
        raise ValueError("Phase persistence failed")

    return updated


def _prepare(parent, ops, plan):

    current = parent / "current"

    if os.path.lexists(current):
        raise ValueError("Transaction already exists")

    staging = Path(tempfile.mkdtemp(
        prefix=".prepare-",
        dir=parent
    ))

    # prepare() may create only private transaction artifacts.
    # No native service or canonical configuration mutation.
    if ops.prepare(staging, plan) is not True:
        raise ValueError("Preparation not verified")

    if ops.validate(staging, plan) is not True:
        raise ValueError("Invalid prepared transaction")

    if ops.observe(staging, plan) != "BEFORE":
        raise ValueError("Initial state changed")

    value = {
        "schema": 1,
        "transaction": uuid.uuid4().hex,
        "plan": plan,
        "phase": "PREPARED",
    }

    journal._write_new(
        str(staging / STATE_FILE),
        _encode(value)
    )

    journal._sync(str(staging))

    if os.path.lexists(current):
        raise ValueError("Concurrent transaction")

    os.rename(staging, current)

    journal._sync(str(parent))

    return read_state(current)


def _archive(parent, current, value):

    if value["phase"] != "MEDIA_VERIFIED":
        raise ValueError("Transaction not verified")

    if read_state(current) != value:
        raise ValueError("Transaction state changed")

    target = parent / (
        "verified-" + value["transaction"]
    )

    if os.path.lexists(target):
        raise ValueError("Archive already exists")

    os.rename(current, target)

    journal._sync(str(parent))

    return "RECOVERY_COMPLETED"


def _observe(ops, current, plan):

    value = ops.observe(current, plan)

    if value not in OBSERVATIONS:
        raise ValueError("Invalid runtime observation")

    return value


def _run(parent, current, value, ops, lease):

    plan = value["plan"]

    for _ in range(len(PHASES) + 1):

        if not lease.owned():
            return "BLOCKED_WRITER_FENCE"

        if ops.eligible() is not True:
            return "BLOCKED_RECOVERY_CONFLICT"

        if read_state(current) != value:
            return "BLOCKED_RECOVERY_STATE"

        if ops.validate(current, plan) is not True:
            return "BLOCKED_RECOVERY_STATE"

        observed = _observe(
            ops, current, plan
        )

        phase = value["phase"]

        if observed == "UNKNOWN":
            return "BLOCKED_CONFIGURATION_CHANGED"

        if phase == "PREPARED":

            if observed != "BEFORE":
                return "BLOCKED_CONFIGURATION_CHANGED"

            if ops.idle() is not True:
                return "DEFERRED_ACTIVITY"

            value = _advance(
                current, value, "STOPPING"
            )

        elif phase in (
            "STOPPING", "QUIESCENT", "COMMITTING"
        ):

            if observed == "CANDIDATE":

                if phase != "COMMITTING":
                    return "BLOCKED_CONFIGURATION_CHANGED"

                if ops.frozen() is not True:
                    return "BLOCKED_NATIVE_WRITERS"

                value = _advance(
                    current, value, "COMMITTED"
                )

                continue

            if observed != "BEFORE":
                return "BLOCKED_CONFIGURATION_CHANGED"

            if ops.idle() is not True:
                return "DEFERRED_ACTIVITY"

            if ops.frozen() is not True:

                if ops.stop_safe() is not True:
                    return "BLOCKED_NATIVE_WRITERS"

                if ops.stop() is not True:
                    return "DEFERRED_STOP"

                if ops.frozen() is not True:
                    return "BLOCKED_NATIVE_WRITERS"

            if _observe(
                ops, current, plan
            ) != "BEFORE":

                return "BLOCKED_CONFIGURATION_CHANGED"

            if phase == "STOPPING":

                value = _advance(
                    current, value, "QUIESCENT"
                )

            elif phase == "QUIESCENT":

                value = _advance(
                    current, value, "COMMITTING"
                )

            else:

                # Revalidate immediately before installation.
                if (
                    ops.idle() is not True
                    or ops.frozen() is not True
                    or ops.validate(current, plan) is not True
                    or _observe(ops, current, plan) != "BEFORE"
                ):

                    return "BLOCKED_INSTALL_GUARD"

                if ops.install(current, plan) is not True:
                    return "DEFERRED_INSTALL"

                if (
                    _observe(ops, current, plan)
                    != "CANDIDATE"
                ):

                    return "BLOCKED_CONFIGURATION_CHANGED"

                value = _advance(
                    current, value, "COMMITTED"
                )

        elif phase == "COMMITTED":

            if observed != "CANDIDATE":
                return "BLOCKED_CONFIGURATION_CHANGED"

            if ops.frozen() is not True:
                return "BLOCKED_NATIVE_WRITERS"

            if ops.idle() is not True:
                return "DEFERRED_ACTIVITY"

            value = _advance(
                current, value, "START_REQUESTED"
            )

        elif phase == "START_REQUESTED":

            if observed not in (
                "CANDIDATE", "REFRESHED"
            ):

                return "BLOCKED_CONFIGURATION_CHANGED"

            if ops.healthy() is not True:

                if ops.idle() is not True:
                    return "DEFERRED_ACTIVITY"

                if ops.start_safe() is not True:
                    return "BLOCKED_NATIVE_WRITERS"

                # Must start missing services only.
                # Never restart an already healthy service.
                if ops.start_missing() is not True:
                    return "DEFERRED_START"

                if ops.healthy() is not True:
                    return "DEFERRED_MOUNT_HEALTH"

            value = _advance(
                current, value, "MOUNTS_HEALTHY"
            )

        elif phase == "MOUNTS_HEALTHY":

            if observed not in (
                "CANDIDATE", "REFRESHED"
            ):

                return "BLOCKED_CONFIGURATION_CHANGED"

            if ops.healthy() is not True:

                if ops.idle() is not True:
                    return "DEFERRED_ACTIVITY"

                if ops.start_safe() is not True:
                    return "BLOCKED_NATIVE_WRITERS"

                if ops.start_missing() is not True:
                    return "DEFERRED_START"

                if ops.healthy() is not True:
                    return "DEFERRED_MOUNT_HEALTH"

            if (
                ops.eligible() is not True
                or ops.validate(current, plan) is not True
                or _observe(ops, current, plan)
                not in ("CANDIDATE", "REFRESHED")
            ):
                return "BLOCKED_RECOVERY_STATE"

            if ops.media_verified() is not True:
                return "DEFERRED_MEDIA_VERIFICATION"

            value = _advance(
                current, value, "MEDIA_VERIFIED"
            )

        elif phase == "MEDIA_VERIFIED":

            if observed not in (
                "CANDIDATE", "REFRESHED"
            ):

                return "BLOCKED_CONFIGURATION_CHANGED"

            if ops.healthy() is not True:

                if ops.idle() is not True:
                    return "DEFERRED_ACTIVITY"

                if ops.start_safe() is not True:
                    return "BLOCKED_NATIVE_WRITERS"

                if ops.start_missing() is not True:
                    return "DEFERRED_START"

                if ops.healthy() is not True:
                    return "DEFERRED_MOUNT_HEALTH"

            if (
                ops.eligible() is not True
                or ops.validate(current, plan) is not True
                or _observe(ops, current, plan)
                not in ("CANDIDATE", "REFRESHED")
            ):
                return "BLOCKED_RECOVERY_STATE"

            if ops.media_verified() is not True:
                return "DEFERRED_MEDIA_VERIFICATION"

            if (not lease.owned() or ops.eligible() is not True
                    or ops.validate(current, plan) is not True
                    or _observe(ops, current, plan) not in ("CANDIDATE", "REFRESHED")
                    or ops.healthy() is not True):
                return "BLOCKED_RECOVERY_STATE"
            return _archive(
                parent, current, value
            )

    return "BLOCKED_PHASE_LIMIT"


def execute(parent, ops, *,
            authorized=False,
            plan=None,
            fence_parent=None, prepare_plan=None):

    """Create or resume a single durable transaction."""

    if authorized is not True:
        return "BLOCKED_NOT_AUTHORIZED"

    parent = Path(parent)

    current = parent / "current"

    try:

        with fence.hold(fence_parent) as lease:

            bind = getattr(ops, "bind_lease", None)
            if callable(bind):
                bind(lease)

            if ops.eligible() is not True:
                return "BLOCKED_RECOVERY_CONFLICT"

            with journal.locked(str(parent)):

                journal._sync(str(parent.parent))

                if os.path.lexists(current):

                    value = read_state(current)

                    if (
                        plan is not None
                        and plan != value["plan"]
                    ):

                        return "BLOCKED_PLAN_CHANGED"

                else:

                    if plan is None and prepare_plan is not None:
                        if not callable(prepare_plan):
                            return "BLOCKED_INVALID_PLAN"
                        if ops.idle() is not True:
                            return "DEFERRED_ACTIVITY"
                        plan = prepare_plan()
                        if plan is None:
                            return "NO_NEW_TRANSACTION"

                    if plan is None:
                        return "NO_PENDING"

                    if (
                        not isinstance(plan, str)
                        or not DIGEST.fullmatch(plan)
                    ):

                        return "BLOCKED_INVALID_PLAN"

                    if ops.idle() is not True:
                        return "DEFERRED_ACTIVITY"

                    value = _prepare(
                        parent, ops, plan
                    )

                return _run(
                    parent, current,
                    value, ops, lease
                )

    except BlockingIOError:

        return "DEFERRED_WRITER_BUSY"

    except (
        OSError, ValueError, TypeError,
        KeyError, RuntimeError
    ):

        # No exception contents or private data in logs.
        return "RECOVERY_REVIEW_REQUIRED"
