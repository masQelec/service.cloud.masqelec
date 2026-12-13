"""Protected runtime adapter for the durable PVR reconnect transaction."""
import json
import time
from pathlib import Path
from collections import Counter

from lib import pvr_native_playlist as native
from lib import pvr_reconnect_transaction as txn

ADDON = "pvr.hts"


def call(rpc, method, params):
    try:
        ok, result, _ = rpc(
            method, params=params,
            retries=0, log_on_error=False
        )
        return result if ok is True else None
    except Exception:
        return None


def read_enabled(rpc):
    result = call(rpc, "Addons.GetAddonDetails", {
        "addonid": ADDON,
        "properties": ["enabled"]
    })

    if not isinstance(result, dict):
        return None

    addon = result.get("addon")

    if not isinstance(addon, dict):
        return None

    value = addon.get("enabled")

    return value if type(value) is bool else None


def complete_rows(result, field):
    if not isinstance(result, dict):
        return None

    rows = result.get(field)
    limits = result.get("limits")

    if (
        not isinstance(rows, list)
        or not isinstance(limits, dict)
        or any(
            type(limits.get(key)) is not int
            for key in ("start", "end", "total")
        )
        or limits.get("start") != 0
        or limits.get("end") != len(rows)
        or limits.get("total") != len(rows)
        or not all(isinstance(row, dict) for row in rows)
    ):
        return None

    return rows


def single_client(rpc):
    result = call(rpc, "Addons.GetAddons", {
        "type": "kodi.pvrclient",
        "enabled": True,
        "properties": ["enabled"]
    })

    rows = complete_rows(result, "addons")

    return (
        rows is not None
        and len(rows) == 1
        and rows[0].get("addonid") == ADDON
        and rows[0].get("enabled") is True
    )


def convergence_state(rpc, expected):
    """True: converged. False: confirmed mismatch. None: unknown."""
    if (
        not isinstance(expected, dict)
        or set(expected) != {"present", "absent", "groups"}
        or not all(
            isinstance(expected[key], list)
            and all(
                isinstance(value, str) and bool(value.strip())
                for value in expected[key]
            )
            for key in ("present", "absent", "groups")
        )
    ):
        return None

    available = call(rpc, "PVR.GetProperties", {
        "properties": ["available"]
    })

    if (
        not isinstance(available, dict)
        or available.get("available") is not True
    ):
        return None

    channels = complete_rows(
        call(rpc, "PVR.GetChannels", {
            "channelgroupid": "alltv"
        }),
        "channels"
    )

    if not channels or not all(
        isinstance(row.get("label"), str)
        for row in channels
    ):
        return None

    names = Counter(row["label"] for row in channels)

    mismatch = (
        any(names[n] != 1 for n in expected["present"])
        or bool(names.keys() & set(expected["absent"]))
    )

    if expected["groups"]:
        groups = complete_rows(
            call(rpc, "PVR.GetChannelGroups", {
                "channeltype": "tv"
            }),
            "channelgroups"
        )

        if groups is None or not all(
            isinstance(row.get("label"), str)
            for row in groups
        ):
            return None

        mismatch |= not set(expected["groups"]) <= {
            row["label"] for row in groups
        }

    return not mismatch


def receipt_path(receipt):
    receipt = Path(receipt)
    return receipt.with_name(
        receipt.name + ".pvr-reconnect"
    )


def transition_id(state):
    return native.digest(json.dumps({
        key: state[key]
        for key in ("approval", "target", "network")
    }, sort_keys=True).encode("ascii"))


def enabled_writer(rpc, wait=time.sleep):
    def write(value):
        result = call(rpc, "Addons.SetAddonEnabled", {
            "addonid": ADDON,
            "enabled": value
        })

        if result != "OK":
            raise RuntimeError("PVR_ENABLE_RPC_UNCONFIRMED")

        for _ in range(20):
            if read_enabled(rpc) is value:
                if value is False:
                    wait(3)
                return
            wait(0.5)

        raise RuntimeError("PVR_ENABLE_STATE_UNCONFIRMED")

    return write


def attempt(receipt, state, expected, rpc,
            idle, recheck, wait=time.sleep):

    if state.get("phase") != "restart_attempted":
        return "BLOCKED_TRANSITION_PHASE"

    def safe_idle():
        recheck()
        return idle() is True and single_client(rpc)

    return txn.run(
        receipt_path(receipt),
        transition_id(state),
        read_enabled=lambda: read_enabled(rpc),
        set_enabled=enabled_writer(rpc, wait),
        idle=safe_idle,
        converged=lambda: convergence_state(
            rpc, expected
        ),
        authorized=True
    )


def recover_pending(receipt, rpc, wait=time.sleep):
    """Restore a claimed client before ordinary maintenance."""
    path = receipt_path(receipt)

    record = native.read_private(path)

    if record is None:
        return "NO_PENDING"

    if (
        set(record) != {"schema", "transition", "phase"}
        or type(record["schema"]) is not int
        or record["schema"] != 1
        or not isinstance(record["transition"], str)
        or not txn.DIGEST.fullmatch(record["transition"])
        or record["phase"] not in ("claimed", "completed")
    ):
        return "BLOCKED_RECEIPT_CONFLICT"

    if record["phase"] == "completed":
        if not Path(receipt).exists():
            path.unlink()
            native.tvheadend_transaction.sync_directory(
                path.parent
            )
        return "NO_PENDING"

    return txn.run(
        path, record["transition"],
        read_enabled=lambda: read_enabled(rpc),
        set_enabled=enabled_writer(rpc, wait),
        idle=lambda: False,
        converged=lambda: None,
        authorized=True
    )
