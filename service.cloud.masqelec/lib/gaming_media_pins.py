"""Durable editorial media pins, independent of game reservations."""

import os
import re
import secrets
from pathlib import Path

from . import gaming_catalog as c
from .rclone_two_mount_journal import (
    _private_dir,
    _replace_private,
    locked,
)

VERSION = "gaming-media-ro/1"
MEDIA_ROOT = "/run/masqelec-retro-media"
BOOT = Path("/proc/sys/kernel/random/boot_id")
SESSION = re.compile(r"[a-zA-Z0-9_-]{1,128}")
PIN_ID = re.compile(r"[a-f0-9]{64}")


def process_start(pid):
    if type(pid) is not int or pid <= 0:
        raise ValueError("Invalid supervisor PID")

    raw = Path("/proc", str(pid), "stat").read_text()

    # Process names may contain spaces and parentheses.
    fields = raw[raw.rindex(")") + 2:].split()

    return int(fields[19])


def identity(boot, pid, starttime):
    if boot != BOOT.read_text().strip():
        return False

    if type(starttime) is not int or starttime <= 0:
        return False

    try:
        return process_start(pid) == starttime
    except (FileNotFoundError, ProcessLookupError):
        return False


class Pins:
    def __init__(self, directory):
        self.directory = Path(directory)
        _private_dir(self.directory)

        self.path = self.directory / "media-pins.json"
        self.transaction = self.directory / "media-transaction"

    def lock(self):
        return locked(str(self.transaction))

    def load(self):
        from .gaming_storage import read_private

        try:
            state = c.decode(read_private(self.path))
        except FileNotFoundError:
            return {}

        if not isinstance(state, dict):
            raise ValueError("Invalid media pin registry")

        for session, pin in state.items():
            if (
                not SESSION.fullmatch(session)
                or not isinstance(pin, dict)
                or set(pin) != {
                    "pin_id", "generation",
                    "boot_id", "pid", "starttime",
                }
                or not isinstance(pin["pin_id"], str)
                or not PIN_ID.fullmatch(pin["pin_id"])
                or not isinstance(pin["generation"], str)
                or not c.SHA.fullmatch(pin["generation"])
                or not isinstance(pin["boot_id"], str)
                or type(pin["pid"]) is not int
                or pin["pid"] <= 0
                or type(pin["starttime"]) is not int
                or pin["starttime"] <= 0
            ):
                raise ValueError("Invalid durable media pin")

        return state

    def save(self, state):
        _replace_private(self.path, c.encode(state))

    def acquire(self, *, session, generation,
                boot_id, pid, starttime, verify):

        if (
            not isinstance(session, str)
            or not SESSION.fullmatch(session)
            or not isinstance(generation, str)
            or not c.SHA.fullmatch(generation)
            or not identity(boot_id, pid, starttime)
        ):
            raise ValueError("Invalid media pin identity")

        with self.lock():
            state = self.load()

            owner = {
                "generation": generation,
                "boot_id": boot_id,
                "pid": pid,
                "starttime": starttime,
            }

            previous = state.get(session)

            if previous is not None:
                if any(previous[key] != value
                       for key, value in owner.items()):
                    return {"result": "CONFLICT"}

                pin = previous

            else:
                result = verify(generation)

                if result != "OK":
                    return {"result": result}

                if not identity(boot_id, pid, starttime):
                    return {"result": "NOT_READY"}

                pin = {
                    **owner,
                    "pin_id": secrets.token_hex(32),
                }

                state[session] = pin
                self.save(state)

            return {
                "result": "OK",
                "pin_id": pin["pin_id"],
                "generation": generation,
                "media_root": MEDIA_ROOT,
            }

    def release(self, *, session, pin_id,
                boot_id, pid, starttime):

        if (
            not isinstance(session, str)
            or not SESSION.fullmatch(session)
            or not isinstance(pin_id, str)
            or not PIN_ID.fullmatch(pin_id)
            or not identity(boot_id, pid, starttime)
        ):
            return {"result": "BLOCKED"}

        with self.lock():
            state = self.load()
            pin = state.get(session)

            if pin is None:
                return {"result": "RELEASED"}

            expected = (pin_id, boot_id, pid, starttime)
            actual = (
                pin["pin_id"], pin["boot_id"],
                pin["pid"], pin["starttime"],
            )

            if actual != expected:
                return {"result": "BLOCKED"}

            del state[session]
            self.save(state)

            return {"result": "RELEASED"}

    def generations(self):
        # Caller must hold the shared media transaction lock.
        return {
            pin["generation"]
            for pin in self.load().values()
        }


    def reconcile(self):
        """Remove only pins whose supervisor is provably gone."""
        with self.lock():
            state = self.load()
            current_boot = BOOT.read_text().strip()
            retired = []

            for session, pin in state.items():
                if pin["boot_id"] != current_boot:
                    retired.append(session)
                    continue

                try:
                    current_start = process_start(pin["pid"])
                except (FileNotFoundError, ProcessLookupError):
                    retired.append(session)
                    continue
                except (OSError, ValueError, IndexError):
                    # Ambiguous observation: retain protection.
                    continue

                if current_start != pin["starttime"]:
                    retired.append(session)

            for session in retired:
                del state[session]

            if retired:
                self.save(state)

            return len(retired)


def handle_request(request, *, peer=None):
    """Authenticate the real socket peer before accepting a media pin."""
    from . import gaming_navigation as nav

    if not isinstance(request, dict):
        return {"result": "BLOCKED"}

    if peer is None or len(peer) != 3:
        return {"result": "BLOCKED"}

    peer_pid, peer_uid, _ = peer

    if peer_uid != 0:
        return {"result": "BLOCKED"}

    op = request.get("operation")

    common = {
        "version", "operation", "session",
        "boot_id", "pid", "starttime",
    }

    if op == "pin":
        expected = common | {"generation"}
    elif op == "release":
        expected = common | {"pin_id"}
    else:
        return {"result": "BLOCKED"}

    if set(request) != expected or request["version"] != VERSION:
        return {"result": "BLOCKED"}

    if type(request["pid"]) is not int or request["pid"] != peer_pid:
        return {"result": "BLOCKED"}

    owner = {
        key: request[key]
        for key in ("session", "boot_id", "pid", "starttime")
    }

    try:
        if not identity(
            owner["boot_id"], owner["pid"], owner["starttime"],
        ):
            return {"result": "BLOCKED"}

        store = nav.Store(nav.PROFILE)

        # Recover before entering the shared media lock.
        if os.path.lexists(store.directory / "view-pending.json"):
            store.recover_activation()

        pins = store.media_pins()

        if op == "release":
            return pins.release(
                **owner,
                pin_id=request["pin_id"],
            )

        def verify(generation):
            # acquire() already holds the shared activation lock.
            # Do not call Store.read(), which can recover recursively.
            view = store._read_uncached()

            if not view or "binding" not in view:
                return "NOT_READY"

            if view["manifest"]["generation"] != generation:
                return "STALE"

            if not store.media_ready(view["index"]):
                return "NOT_READY"

            return "OK"

        return pins.acquire(
            **owner,
            generation=request["generation"],
            verify=verify,
        )

    except BlockingIOError:
        return {"result": "BUSY"}

    except (OSError, ValueError, TypeError, KeyError, IndexError):
        return {"result": "NOT_READY"}
