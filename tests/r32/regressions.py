import runpy
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

from lib import rclone_two_mount_cutover_engine as engine
from lib import rclone_two_mount_client_worker as oauth
from lib import pvr_native_playlist as native

ns = runpy.run_path(
    "tools/rclone_two_mount_early_boot_run.py"
)

route = ns["recovery_route"]

cases = [
    (
        ("INTERRUPTED", "unsafe", False, True),
        "MIGRATION"
    ),
    (
        ("INTERRUPTED", "unsafe", False, False),
        "MIGRATION"
    ),
    (
        ("INTERRUPTED", "unsafe", True, True),
        "BLOCKED_INCONSISTENT_STATE"
    ),
    (
        ("ACTIVE_NO_RECOVERY", "active", False, True),
        "ACTIVE_NO_RECOVERY"
    ),
    (
        ("ACTIVE_NO_RECOVERY", "active", True, True),
        "CLIENT"
    ),
    (
        ("ACTIVE_NO_RECOVERY", "active", True, False),
        "BLOCKED_FEATURE_DISABLED"
    ),
    (
        ("ACTIVE_NO_RECOVERY", "unsafe", True, True),
        "BLOCKED_INCONSISTENT_STATE"
    ),
    (
        ("NO_PENDING", "legacy", False, True),
        "NO_PENDING"
    ),
    (
        ("NO_PENDING", "legacy", True, True),
        "BLOCKED_INCONSISTENT_STATE"
    ),
    (
        ("BLOCKED_INCONSISTENT_STATE",
         "unsafe", False, True),
        "BLOCKED_INCONSISTENT_STATE"
    ),
    (
        ("BLOCKED_INCONSISTENT_STATE",
         "legacy", False, True, True),
        "NO_PENDING"
    ),
    (
        ("BLOCKED_INCONSISTENT_STATE",
         "legacy", False, True, False),
        "BLOCKED_INCONSISTENT_STATE"
    ),
]

for args, expected in cases:
    assert route(*args) == expected

print("EARLY_BOOT_ROUTING=12_PASS")

# Motor de migración con adaptador simulado.
# Ninguna llamada a systemctl ni a mount.

checks = {
    "legacy_preflight",
    "playback_still_idle",
    "prepare_durable_rollback",
    "legacy_fully_unmounted",
    "fuse_ready",
    "complete_health",
    "new_fully_unmounted",
    "legacy_healthy"
}

class Adapter:
    def __init__(self, failures=()):
        self.failures = set(failures)
        self.calls = []

    def __getattr__(self, name):
        def operation():
            self.calls.append(name)

            if name in self.failures:
                if name in checks:
                    return False
                raise RuntimeError("SIMULATED_FAILURE")

            return True

        return operation

def cutover(failures=(), **options):
    a = Adapter(failures)

    flags = {
        "release_authorized": True,
        "playback_idle": True,
        "rollback_ready": True
    }

    flags.update(options)

    return engine.run(a, **flags), a.calls

result, calls = cutover()

assert result == "ACTIVE"
assert "mark_active" in calls

print("CUTOVER_SUCCESS=PASS")

for failure in (
    "stop_legacy",
    "legacy_fully_unmounted",
    "install_current_v2",
    "start_fuse",
    "fuse_ready",
    "start_binds",
    "complete_health",
    "mark_active"
):
    result, calls = cutover((failure,))

    assert result == "ROLLED_BACK", failure

    assert calls.index("stop_binds") < calls.index(
        "reconcile_and_restore_legacy"
    )

    assert calls.index("start_legacy") < calls.index(
        "mark_legacy_restored"
    )

    print("ROLLBACK_SCENARIO", failure, "PASS")

for failure in (
    "stop_binds",
    "stop_fuse",
    "new_fully_unmounted",
    "reconcile_and_restore_legacy",
    "start_legacy",
    "legacy_healthy"
):
    result, calls = cutover(
        ("complete_health", failure)
    )

    assert result == "MANUAL_RECOVERY_REQUIRED"
    assert "mark_legacy_restored" not in calls

    print("FAIL_CLOSED_SCENARIO", failure, "PASS")

for flag in (
    "release_authorized",
    "playback_idle",
    "rollback_ready"
):
    result, calls = cutover(**{flag: False})

    assert result.startswith("BLOCKED")
    assert not calls

print("CUTOVER_AUTHORIZATION=3_PASS")
print("CUTOVER_ENGINE=18_PASS")

# OAuth: simular respuestas sin utilizar tokens reales.

def oauth_case(states, expected, recovery=None):

    calls = []

    def recover(**kwargs):
        calls.append(kwargs["account_index"])
        assert kwargs["auth_status"] == "auth"
        return "SIMULATED_RECOVERY"

    with patch.object(
        oauth, "_last_attempt", None
    ), patch.object(
        oauth, "_auth_state",
        side_effect=lambda i, account: states[i]
    ), patch.object(
        oauth.constants, "CLOUD_BRANCH", "21"
    ), patch.object(
        oauth.constants,
        "RCLONE_TWO_MOUNT_FEATURE_ALLOWED", True
    ), patch.object(
        oauth.constants,
        "RCLONE_TWO_MOUNT_CLIENT_RECOVERY_ENABLED",
        True
    ), patch.object(
        oauth.rollout, "mode", return_value="active"
    ), patch.object(
        oauth.guard, "client_recovery_pending",
        return_value=False
    ), patch.object(
        oauth.apply.kodi_idle, "is_playback_idle",
        return_value=True
    ), patch.object(
        oauth.apply, "recover_one",
        side_effect=recover
    ):
        result = oauth.tick(
            lambda request: "",
            authorized=True,
            now=10000,
            read_sources=lambda: (
                b"test", (b"test1", b"test2")
            ),
            transport=SimpleNamespace(
                head=lambda: "",
                get=lambda path: None
            ),
            key=b"test",
            known=("test1", "test2"),
            role="CLIENT"
        )

    assert result == expected

    assert calls == (
        [] if recovery is None else [recovery]
    )

oauth_case(("ok", "ok"), "OAUTH_HEALTHY")
oauth_case(("ok", "rate_limited"), "OAUTH_RATE_LIMITED")
oauth_case(("rate_limited", "rate_limited"), "OAUTH_RATE_LIMITED")
oauth_case(("ok", "unavailable"), "OAUTH_UNAVAILABLE")
oauth_case(("unavailable", "unavailable"), "OAUTH_UNAVAILABLE")
oauth_case(("rate_limited", "unavailable"), "OAUTH_MIXED_UNAVAILABLE")
oauth_case(("ok", "unknown"), "OAUTH_UNAVAILABLE")
oauth_case(("auth", "ok"), "SIMULATED_RECOVERY", 0)
oauth_case(("ok", "auth"), "SIMULATED_RECOVERY", 1)
oauth_case(("auth", "auth"), "SIMULATED_RECOVERY", 0)

print("OAUTH_REGRESSIONS=10_PASS")
print("NO_REAL_OAUTH_OPERATIONS=PASS")

# Convergencia Kodi: probar criterios de aceptación.

expected = {
    "present": ["Alpha", "Beta"],
    "absent": ["Obsolete"],
    "groups": ["IPTV"]
}

def convergence(names, groups, available=True):
    def rpc(method, **kwargs):
        if not available:
            return False, {}, None

        if method == "PVR.GetProperties":
            return True, {"available": True}, None

        if method == "PVR.GetChannels":
            field = "channels"
            rows = [{"label": n} for n in names]

        elif method == "PVR.GetChannelGroups":
            field = "channelgroups"
            rows = [{"label": n} for n in groups]

        else:
            raise AssertionError(method)

        return True, {
            field: rows,
            "limits": {
                "start": 0,
                "end": len(rows),
                "total": len(rows),
            },
        }, None

        raise AssertionError(method)

    return native.kodi_converged(rpc, expected)

assert convergence(["Alpha", "Beta"], ["IPTV"])
assert not convergence(["Alpha"], ["IPTV"])
assert not convergence(
    ["Alpha", "Beta", "Obsolete"], ["IPTV"]
)
assert not convergence(
    ["Alpha", "Alpha", "Beta"], ["IPTV"]
)
assert not convergence(["Alpha", "Beta"], [])
assert not convergence(
    ["Alpha", "Beta"], ["IPTV"], False
)

print("KODI_CONVERGENCE_REGRESSIONS=6_PASS")
print("NO_REAL_PVR_OPERATIONS=PASS")

print("TOTAL_SIMULATED_REGRESSIONS=46_PASS")
