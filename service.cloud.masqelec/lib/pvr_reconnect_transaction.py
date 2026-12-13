"""One durable PVR reconnect attempt per approved transition.

Requires an external lifecycle lock and verified callbacks.
Never accesses Kodi RPC or its database directly.
"""
from pathlib import Path
import re

from lib import pvr_native_playlist as native
from lib import pvr_reconnect_policy as policy

DIGEST = re.compile(r"[0-9a-f]{64}")


def run(path, transition, *,
        read_enabled, set_enabled,
        idle, converged, authorized=False):

    if authorized is not True:
        return "BLOCKED_NOT_AUTHORIZED"

    if (
        type(transition) is not str
        or not DIGEST.fullmatch(transition)
    ):
        return "BLOCKED_INVALID_TRANSITION"

    path = Path(path)

    def persist(phase):
        native.write_receipt(path, {
            "schema": 1,
            "transition": transition,
            "phase": phase,
        })

    def restore():
        observed = read_enabled()

        if observed is False:
            set_enabled(True)

        return read_enabled() is True

    try:
        record = native.read_private(path)

        if record is None:
            phase = "not_started"
        else:
            if (
                set(record) != {
                    "schema", "transition", "phase"
                }
                or type(record["schema"]) is not int
                or record["schema"] != 1
                or record["transition"] != transition
                or record["phase"] not in (
                    "claimed", "completed"
                )
            ):
                return "BLOCKED_RECEIPT_CONFLICT"

            phase = record["phase"]

        enabled = read_enabled()

        # Restore an interrupted attempt before new checks.
        if phase == "claimed":
            if type(enabled) is not bool:
                return "BLOCKED_UNKNOWN_STATE"

            if not restore():
                return "RESTORE_PENDING"

            persist("completed")
            return "RESTORED_VERIFY_ONLY"

        if phase == "completed":
            return "VERIFY_ONLY"

        action = policy.next_action(
            phase, enabled, idle(), converged()
        )

        if action != "PERSIST_CLAIM_FIRST":
            return action

        # Recheck immediately before the durable claim.
        if idle() is not True:
            return "DEFERRED_ACTIVITY"

        if read_enabled() is not True:
            return "BLOCKED_CLIENT_STATE_CHANGED"

        # Kodi may have converged during the activity check.
        latest = converged()

        if latest is True:
            return "NO_ACTION"

        if latest is not False:
            return "BLOCKED_UNKNOWN_CONVERGENCE"

        persist("claimed")

        attempted = False
        disable_confirmed = False

        try:
            if idle() is True:
                attempted = True
                set_enabled(False)

                if read_enabled() is not False:
                    return "DISABLE_NOT_CONFIRMED"

                disable_confirmed = True

        finally:
            # Even on exceptions, restore an initially enabled client.
            restored = restore()

            # An ambiguous disable may have been accepted by Kodi.
            # Keep its claim for independent recovery on the next tick.
            if restored and (
                not attempted or disable_confirmed
            ):
                persist("completed")

        record = native.read_private(path)

        if record["phase"] != "completed":
            return "RESTORE_PENDING"

        return (
            "RECONNECTED_VERIFY_ONLY" if attempted
            else "DEFERRED_AFTER_CLAIM"
        )

    except Exception:
        # Keep a durable outstanding claim for later restoration.
        return "BLOCKED_TRANSACTION_ERROR"
