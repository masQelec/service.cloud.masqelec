import os
import json
import tempfile
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

from lib import rclone_two_mount_legacy_finalize as finalize
from lib import rclone_two_mount_journal as journal
from lib import rclone_two_mount_rollout as rollout
from lib import rclone_token_policy as policy
from lib import pvr_reconnect_policy as reconnect

# All OAuth data here is synthetic.
def fixture(one="old", google="local", identity="one1"):
    rows = []

    for name, kind, value in (
        ("one1", "onedrive", one + "-1"),
        ("one2", "onedrive", one + "-2"),
        ("google1", "drive", google + "-1"),
        ("google2", "drive", google + "-2"),
    ):
        rows.extend([
            "[" + name + "]",
            "type = " + kind,
        ])

        if kind == "onedrive":
            rows.extend([
                "drive_id = " + (
                    identity if name == "one1" else name
                ),
                "drive_type = personal",
            ])

        rows.append("token = " + json.dumps({
            "refresh_token": value,
            "access_token": "synthetic"
        }))

        rows.append("")

    return "\n".join(rows).encode()

local = fixture()
recovery = fixture("new", "older-google")

merged = finalize.merge_verified(local, recovery)

before = policy.sections(local)
after = policy.sections(merged)
restored = policy.sections(recovery)

for name in ("one1", "one2"):
    assert after[name] == restored[name]

for name in ("google1", "google2"):
    assert after[name] == before[name]

assert finalize.merge_verified(merged, recovery) == merged

print("ONEDRIVE_MERGE=PASS")
print("GOOGLE_TOKENS_PRESERVED=PASS")
print("IDEMPOTENT_NORMALIZATION=PASS")

for bad in (
    fixture("new", identity="different"),
    b"invalid",
    fixture().replace(b"[one2]", b"[one1]")
):
    try:
        finalize.merge_verified(local, bad)
    except ValueError:
        pass
    else:
        raise AssertionError("Invalid identity accepted")

print("INVALID_IDENTITY_PROTECTION=3_PASS")

# Actual filesystem archive using synthetic private journals.
# No production paths or systemctl calls.

def archive_case(
    phase="legacy_restored",
    marker=False,
    override=False,
    idle=True,
    healthy=True,
    authorized=True,
    expected="ARCHIVED"
):
    with tempfile.TemporaryDirectory(
        prefix="finalize-test-"
    ) as folder:

        root = Path(folder)
        parent = root / "journal"
        units = root / "units"
        state = root / "marker.json"

        parent.mkdir(mode=0o700)
        units.mkdir(mode=0o700)

        tx = parent / rollout.CANDIDATE_ID
        tx.mkdir(mode=0o700)

        journal._write_new(
            str(tx / "phase.json"),
            journal._state_bytes(phase)
        )

        journal._write_new(
            str(tx / "canonical.conf"), local
        )

        unit_data = {}

        for unit in rollout.LEGACY_SERVICES:
            unit_data[unit] = b"synthetic-unit"

            journal._write_new(
                str(tx / unit), unit_data[unit]
            )

        if marker:
            state.write_text("test")

        if override:
            (units / (
                rollout.LEGACY_SERVICES[0] + ".d"
            )).mkdir()

        adapter = SimpleNamespace(
            enabled=True,
            txn_parent=str(parent),
            unit_dir=str(units),
            state_path=str(state),
            baseline=local,
            units=unit_data,
            playback_still_idle=lambda: idle,
            new_fully_unmounted=lambda: True,
            legacy_preflight=lambda: healthy
        )

        with patch.object(
            finalize.guard,
            "client_recovery_pending",
            return_value=False
        ):
            result = finalize.archive_clean_restored(
                adapter,
                authorized=authorized
            )

            assert result == expected, result

            if result == "ARCHIVED":

                assert not tx.exists()

                archives = list(
                    parent.glob("legacy-restored-*")
                )

                assert len(archives) == 1

                saved = (
                    archives[0] / rollout.CANDIDATE_ID
                )

                assert (
                    saved / "canonical.conf"
                ).read_bytes() == local

                assert journal.phase(
                    str(saved)
                ) == "legacy_restored"

                assert finalize.archive_clean_restored(
                    adapter, authorized=True
                ) == "NO_PENDING"

            else:
                assert tx.exists()

archive_case()

archive_case(
    phase="rollback_required",
    expected="BLOCKED_PHASE"
)

archive_case(
    marker=True,
    expected="BLOCKED_MARKER"
)

archive_case(
    override=True,
    expected="BLOCKED_RECOVERY"
)

archive_case(
    idle=False,
    expected="BLOCKED_ACTIVITY"
)

archive_case(
    healthy=False,
    expected="BLOCKED_LEGACY_PREFLIGHT"
)

archive_case(
    authorized=False,
    expected="BLOCKED_NOT_AUTHORIZED"
)

print("JOURNAL_ARCHIVE_REGRESSIONS=7_PASS")
print("PRIVATE_JOURNAL_PRESERVED=PASS")

states = {
    unit: ("inactive", 0, 0)
    for unit in rollout.LEGACY_SERVICES
}

cold = finalize.cold_mounts_verified

assert cold(states, False, False)
assert not cold(states, True, False)
assert not cold(states, False, True)
assert not cold({}, False, False)

for invalid in (
    ("active", 100, 0),
    ("inactive", 100, 0),
    ("inactive", 0, 100),
    ("unknown", 0, 0)
):
    bad = dict(states)
    bad[rollout.LEGACY_SERVICES[0]] = invalid

    assert not cold(bad, False, False)

print("COLD_RECOVERY_GATES=8_PASS")

cases = [
    (
        ("not_started", True, True, False),
        "PERSIST_CLAIM_FIRST"
    ),
    (
        ("not_started", True, False, False),
        "DEFERRED_ACTIVITY"
    ),
    (
        ("not_started", False, True, False),
        "BLOCKED_USER_DISABLED"
    ),
    (
        ("not_started", True, True, True),
        "NO_ACTION"
    ),
    (
        ("not_started", None, True, False),
        "BLOCKED_UNKNOWN_STATE"
    ),
    (
        ("not_started", True, True, None),
        "BLOCKED_UNKNOWN_CONVERGENCE"
    ),
    (
        ("claimed", False, False, False),
        "RESTORE_CLIENT"
    ),
    (
        ("claimed", True, True, False),
        "VERIFY_ONLY"
    ),
    (
        ("completed", True, True, False),
        "VERIFY_ONLY"
    ),
    (
        ("unknown", True, True, False),
        "BLOCKED_UNKNOWN_PHASE"
    ),
]

for args, expected in cases:
    assert reconnect.next_action(*args) == expected

print("PVR_RECONNECTION_POLICY=10_PASS")
print("R23_R24_REGRESSIONS=31_PASS")
