"""Durable normalization coordinator.

Requires an external exclusive lifecycle lock and an explicitly
authorized adapter. Does not execute systemctl or access OAuth directly.
"""

import os
import json

from lib import rclone_two_mount_journal as journal
from lib import rclone_two_mount_startup_stage as stage

MARKER = "normalization.json"

PHASES = (
    "claimed",
    "canonical_committed",
    "canonical_ready",
    "start_authorized",
    "verified",
)


def _path(folder):
    return os.path.join(folder, MARKER)


def read_phase(folder):

    journal._private_dir(folder)

    path = _path(folder)

    if not os.path.lexists(path):
        return None

    raw = stage._read_file(
        path, confidential=True
    )[0]

    if len(raw) > 4096:
        raise ValueError("NORMALIZATION_STATE_TOO_LARGE")

    state = json.loads(raw)

    if (
        not isinstance(state, dict)
        or set(state) != {"schema", "phase"}
        or type(state["schema"]) is not int
        or state["schema"] != 1
        or state["phase"] not in PHASES
    ):
        raise ValueError("INVALID_NORMALIZATION_STATE")

    return state["phase"]


def _store(folder, previous, current):

    if read_phase(folder) != previous:
        raise ValueError("NORMALIZATION_PHASE_CHANGED")

    if previous is None:
        if current != "claimed":
            raise ValueError("INVALID_INITIAL_PHASE")
    else:
        if PHASES.index(current) != PHASES.index(previous) + 1:
            raise ValueError("INVALID_PHASE_TRANSITION")

    raw = (
        json.dumps({
            "schema": 1,
            "phase": current
        }, sort_keys=True) + "\n"
    ).encode()

    if previous is None:
        journal._write_new(_path(folder), raw)
        journal._sync(folder)
    else:
        journal._replace_private(_path(folder), raw)


def run(folder, ops, *, authorized=False):

    if authorized is not True:
        return "BLOCKED_NOT_AUTHORIZED"

    try:

        if journal.phase(folder) != "legacy_restored":
            return "BLOCKED_ROLLBACK_PHASE"

        phase = read_phase(folder)

        if phase is None:

            if ops.preflight() is not True:
                return "BLOCKED_PREFLIGHT"

            if ops.idle() is not True:
                return "DEFERRED_ACTIVITY"

            _store(folder, None, "claimed")
            phase = "claimed"

        if phase == "claimed":

            if ops.idle() is not True:
                return "DEFERRED_ACTIVITY"

            if ops.freeze_writers() is not True:
                return "WRITERS_NOT_FROZEN"

            if ops.writers_frozen() is not True:
                return "WRITERS_NOT_VERIFIED"

            if ops.commit_canonical() is not True:
                return "CANONICAL_COMMIT_PENDING"

            if ops.verify_commit() is not True:
                return "CANONICAL_COMMIT_UNVERIFIED"

            _store(
                folder,
                "claimed",
                "canonical_committed"
            )

            phase = "canonical_committed"

        if phase == "canonical_committed":

            if ops.writers_frozen() is not True:
                return "WRITERS_NOT_VERIFIED"

            if ops.verify_commit() is not True:
                return "CANONICAL_COMMIT_UNVERIFIED"

            if ops.remove_owned_overrides() is not True:
                return "OVERRIDE_REMOVAL_PENDING"

            if ops.canonical_only() is not True:
                return "CANONICAL_LAYOUT_UNVERIFIED"

            _store(
                folder,
                "canonical_committed",
                "canonical_ready"
            )

            phase = "canonical_ready"

        if phase == "canonical_ready":

            # Before granting permission to start any canonical
            # writer, require quiescence and the exact commit.
            if ops.writers_frozen() is not True:
                return "WRITERS_NOT_VERIFIED"

            if ops.verify_commit() is not True:
                return "CANONICAL_COMMIT_UNVERIFIED"

            if ops.canonical_only() is not True:
                return "CANONICAL_LAYOUT_UNVERIFIED"

            _store(
                folder,
                "canonical_ready",
                "start_authorized"
            )

            phase = "start_authorized"

        if phase == "start_authorized":

            # A previous invocation may already have started
            # some or all canonical services.
            # Start must be idempotent; the live adapter must
            # independently verify the service configuration.
            if ops.canonical_only(
                allow_token_refresh=True
            ) is not True:
                return "CANONICAL_LAYOUT_UNVERIFIED"

            if ops.start_canonical() is not True:
                return "LEGACY_START_PENDING"

            if ops.verify_live() is not True:
                return "LEGACY_HEALTH_PENDING"

            _store(
                folder,
                "start_authorized",
                "verified"
            )

            phase = "verified"

        if phase == "verified":

            if ops.canonical_only(
                allow_token_refresh=True
            ) is not True:
                return "CANONICAL_LAYOUT_UNVERIFIED"

            if ops.verify_live() is not True:
                return "LEGACY_HEALTH_PENDING"

            return "READY_TO_ARCHIVE"

        return "BLOCKED_UNKNOWN_PHASE"

    except Exception:
        return "NORMALIZATION_RECOVERY_REQUIRED"
