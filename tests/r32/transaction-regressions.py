import os
import tempfile
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

from lib import pvr_reconnect_transaction as txn
from lib import pvr_native_playlist as native
from lib import rclone_two_mount_autostart as auto
from lib import rclone_two_mount_rollout as rollout

TRANSITION = "a" * 64

class FakePVR:

    def __init__(self, path, enabled=True):
        self.path = path
        self.enabled = enabled
        self.calls = []
        self.fail_restore = False
        self.fail_disable = False

    def read(self):
        return self.enabled

    def write(self, desired):

        # The claim must exist before every mutation.
        record = native.read_private(self.path)

        assert record["phase"] == "claimed"
        assert record["transition"] == TRANSITION

        self.calls.append(desired)

        if desired and self.fail_restore:
            raise RuntimeError("simulated restore failure")

        if not desired and self.fail_disable:
            raise RuntimeError("simulated disable failure")

        self.enabled = desired

    def run(self, idle=True, converged=False,
            authorized=True, transition=TRANSITION):

        return txn.run(
            self.path, transition,
            read_enabled=self.read,
            set_enabled=self.write,
            idle=lambda: idle,
            converged=lambda: converged,
            authorized=authorized
        )


def exercise(name, scenario):

    with tempfile.TemporaryDirectory(
        prefix="pvr-reconnect-test-"
    ) as folder:

        p = Path(folder) / "receipt.json"
        fake = FakePVR(p)

        scenario(fake)

    print("PVR_TRANSACTION", name, "PASS")


def normal(f):
    assert f.run() == "RECONNECTED_VERIFY_ONLY"
    assert f.enabled
    assert f.calls == [False, True]

    assert native.read_private(
        f.path
    )["phase"] == "completed"


def repeat(f):
    normal(f)

    assert f.run() == "VERIFY_ONLY"
    assert f.calls == [False, True]


def busy(f):
    assert f.run(idle=False) == "DEFERRED_ACTIVITY"
    assert not f.calls
    assert not f.path.exists()


def user_disabled(f):
    f.enabled = False

    assert f.run() == "BLOCKED_USER_DISABLED"
    assert not f.calls
    assert not f.path.exists()


def already_converged(f):
    assert f.run(converged=True) == "NO_ACTION"
    assert not f.calls


def unavailable(f):
    assert f.run(
        converged=None
    ) == "BLOCKED_UNKNOWN_CONVERGENCE"

    assert not f.calls


def unauthorized(f):
    assert f.run(
        authorized=False
    ) == "BLOCKED_NOT_AUTHORIZED"

    assert not f.calls
    assert not f.path.exists()


def restore_failure(f):
    f.fail_restore = True

    assert f.run() == "BLOCKED_TRANSACTION_ERROR"
    assert not f.enabled

    assert native.read_private(
        f.path
    )["phase"] == "claimed"

    f.fail_restore = False

    # Restore even if the device has become busy.
    assert f.run(
        idle=False
    ) == "RESTORED_VERIFY_ONLY"

    assert f.enabled
    assert f.calls == [False, True, True]


def disable_failure(f):
    f.fail_disable = True

    assert f.run() == "BLOCKED_TRANSACTION_ERROR"
    assert f.enabled

    assert native.read_private(
        f.path
    )["phase"] == "claimed"

    assert f.run() == "RESTORED_VERIFY_ONLY"

    assert native.read_private(
        f.path
    )["phase"] == "completed"

    assert f.run() == "VERIFY_ONLY"
    assert f.calls == [False]


def interrupted(f):

    native.write_receipt(f.path, {
        "schema": 1,
        "transition": TRANSITION,
        "phase": "claimed"
    })

    f.enabled = False

    assert f.run() == "RESTORED_VERIFY_ONLY"
    assert f.calls == [True]
    assert f.enabled


def interrupted_before_disable(f):

    native.write_receipt(f.path, {
        "schema": 1,
        "transition": TRANSITION,
        "phase": "claimed"
    })

    assert f.run() == "RESTORED_VERIFY_ONLY"
    assert not f.calls
    assert f.enabled


def conflict(f):

    normal(f)

    assert f.run(
        transition="b" * 64
    ) == "BLOCKED_RECEIPT_CONFLICT"

    assert f.calls == [False, True]


def invalid_receipt(f):

    native.write_receipt(f.path, {
        "schema": 1,
        "transition": TRANSITION,
        "phase": "unknown"
    })

    assert f.run() == "BLOCKED_RECEIPT_CONFLICT"
    assert not f.calls


for scenario in (
    normal,
    repeat,
    busy,
    user_disabled,
    already_converged,
    unavailable,
    unauthorized,
    restore_failure,
    disable_failure,
    interrupted,
    interrupted_before_disable,
    conflict,
    invalid_receipt
):
    exercise(scenario.__name__, scenario)

print("PVR_DURABLE_TRANSACTION=13_PASS")
print("NO_REAL_KODI_RPC=PASS")


def archive_route(result, expected):

    with tempfile.TemporaryDirectory(
        prefix="legacy-routing-test-"
    ) as folder:

        root = Path(folder)

        (root / rollout.CANDIDATE_ID).mkdir()

        adapter = SimpleNamespace(
            txn_parent=str(root)
        )

        with patch.object(
            auto.constants,
            "RCLONE_TWO_MOUNT_FIRST_RUN_ENABLED",
            True
        ), patch.object(
            auto.constants,
            "RCLONE_TWO_MOUNT_FEATURE_ALLOWED",
            True
        ), patch.object(
            auto.constants,
            "RCLONE_TWO_MOUNT_ROLLBACK_GATE_PASSED",
            True
        ), patch.object(
            auto.rollout, "mode",
            return_value="legacy"
        ), patch.object(
            auto.kodi_idle, "is_playback_idle",
            return_value=True
        ), patch.object(
            auto.finalize, "archive_clean_restored",
            return_value=result
        ) as finalize:

            actual = auto.tick(
                lambda request: "",
                adapter_factory=lambda **kw: adapter,
                txn_parent=str(root)
            )

            assert actual == expected
            finalize.assert_called_once_with(
                adapter, authorized=True
            )


archive_route(
    "ARCHIVED",
    "LEGACY_ROLLBACK_ARCHIVED"
)

archive_route(
    "BLOCKED_RECOVERY_CONFIG",
    "BLOCKED_LEGACY_FINALIZATION"
)

archive_route(
    "BLOCKED_UNIT_CHANGED",
    "BLOCKED_LEGACY_FINALIZATION"
)

print("LEGACY_AUTOSTART_INTEGRATION=3_PASS")
print("R25_R26_REGRESSIONS=16_PASS")
