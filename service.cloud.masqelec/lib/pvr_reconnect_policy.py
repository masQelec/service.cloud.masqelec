"""Pure decision policy for one protected PVR reconnection.

The caller must durably persist its claim before disabling
the PVR client and restore it after interruptions.
No RPC or database access here.
"""


def next_action(phase, enabled, idle, converged):
    if type(enabled) is not bool:
        return "BLOCKED_UNKNOWN_STATE"

    if phase == "claimed":
        # A previous attempt owned the initially enabled client.
        # Restore it before any further convergence checks.
        if not enabled:
            return "RESTORE_CLIENT"
        return "VERIFY_ONLY"

    if phase == "completed":
        return "VERIFY_ONLY"

    if phase != "not_started":
        return "BLOCKED_UNKNOWN_PHASE"

    if converged is True:
        return "NO_ACTION"

    if converged is not False:
        return "BLOCKED_UNKNOWN_CONVERGENCE"

    if not enabled:
        return "BLOCKED_USER_DISABLED"

    if idle is not True:
        return "DEFERRED_ACTIVITY"

    return "PERSIST_CLAIM_FIRST"
