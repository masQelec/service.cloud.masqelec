import tempfile
from pathlib import Path
from unittest.mock import patch

from lib import pvr_reconnect_runtime as runtime
from lib import pvr_native_playlist as native

EXPECTED = {
    "present": ["Alpha", "Beta"],
    "absent": ["Obsolete"],
    "groups": ["IPTV"]
}

STATE = {
    "approval": "a" * 64,
    "target": "b" * 64,
    "network": "c" * 32,
    "phase": "restart_attempted"
}


class FakeKodi:
    def __init__(self):
        self.enabled = True
        self.available = True
        self.complete = True
        self.clients = 1
        self.names = ["Alpha", "Beta", "Obsolete"]
        self.writes = []

    def grid(self, field, rows):
        return {
            field: rows,
            "limits": {
                "start": 0,
                "end": len(rows),
                "total": len(rows) + (
                    0 if self.complete else 1
                )
            }
        }

    def rpc(self, method, params=None, **kw):
        if method == "Addons.GetAddonDetails":
            result = {
                "addon": {"enabled": self.enabled}
            }

        elif method == "Addons.GetAddons":
            rows = [{
                "addonid": "pvr.hts",
                "enabled": True
            }]
            if self.clients > 1:
                rows.append({
                    "addonid": "other",
                    "enabled": True
                })
            result = self.grid("addons", rows)

        elif method == "PVR.GetProperties":
            result = {
                "available": self.available
            }

        elif method == "PVR.GetChannels":
            result = self.grid("channels", [
                {"label": n} for n in self.names
            ])

        elif method == "PVR.GetChannelGroups":
            result = self.grid(
                "channelgroups", [{"label": "IPTV"}]
            )

        elif method == "Addons.SetAddonEnabled":
            self.enabled = params["enabled"]
            self.writes.append(self.enabled)
            result = "OK"

        else:
            raise AssertionError(method)

        return True, result, None


def exercise(name, configure, expected, writes):

    with tempfile.TemporaryDirectory(
        prefix="pvr-runtime-"
    ) as folder:

        receipt = Path(folder) / "transition.json"

        fake = FakeKodi()
        idle = configure(fake)

        result = runtime.attempt(
            receipt, STATE, EXPECTED,
            fake.rpc, lambda: idle,
            lambda: None,
            wait=lambda seconds: None
        )

        assert result == expected, (name, result)
        assert fake.writes == writes
        assert fake.enabled

        if writes:
            assert runtime.attempt(
                receipt, STATE, EXPECTED,
                fake.rpc, lambda: idle,
                lambda: None,
                wait=lambda seconds: None
            ) == "VERIFY_ONLY"

            assert fake.writes == writes

    print("PVR_RUNTIME", name, "PASS")


def normal(fake):
    return True


def busy(fake):
    return False


def unavailable(fake):
    fake.available = False
    return True


def incomplete(fake):
    fake.complete = False
    return True


def multiple(fake):
    fake.clients = 2
    return True


def converged(fake):
    fake.names = ["Alpha", "Beta"]
    return True


exercise(
    "confirmed_mismatch", normal,
    "RECONNECTED_VERIFY_ONLY", [False, True]
)

exercise(
    "activity_block", busy,
    "DEFERRED_ACTIVITY", []
)

exercise(
    "unavailable_api", unavailable,
    "BLOCKED_UNKNOWN_CONVERGENCE", []
)

exercise(
    "incomplete_inventory", incomplete,
    "BLOCKED_UNKNOWN_CONVERGENCE", []
)

exercise(
    "multiple_clients", multiple,
    "DEFERRED_ACTIVITY", []
)

exercise(
    "already_converged", converged,
    "NO_ACTION", []
)

with tempfile.TemporaryDirectory(
    prefix="pvr-crash-"
) as folder:

    receipt = Path(folder) / "transition.json"

    native.write_receipt(
        runtime.receipt_path(receipt),
        {
            "schema": 1,
            "transition": runtime.transition_id(STATE),
            "phase": "claimed"
        }
    )

    fake = FakeKodi()
    fake.enabled = False

    assert runtime.recover_pending(
        receipt, fake.rpc,
        wait=lambda seconds: None
    ) == "RESTORED_VERIFY_ONLY"

    assert fake.enabled
    assert fake.writes == [True]

print("PVR_RUNTIME_RECOVERY=PASS")
print("PVR_RUNTIME_REGRESSIONS=7_PASS")
