"""Legacy normalization systemd controller.

Not wired to production startup.

Requires external lifecycle ownership, writer inventory,
durable start authorization and effective unit validation.
"""

import subprocess

from lib import rclone_two_mount_rollout as rollout

LEGACY = rollout.LEGACY_SERVICES
V2 = rollout.NEW_SERVICES + rollout.BIND_SERVICES

PROPERTIES = (
    "LoadState",
    "ActiveState",
    "SubState",
    "MainPID",
    "ControlPID",
    "UnitFileState",
    "NeedDaemonReload",
)


def systemd_command(args):
    return subprocess.run(
        args,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=30,
        check=False,
    )


def parse_status(result):
    if result.returncode != 0:
        raise ValueError("SYSTEMD_QUERY_FAILED")

    if len(result.stdout) > 16384:
        raise ValueError("SYSTEMD_RESPONSE_TOO_LARGE")

    values = {}

    for line in result.stdout.decode(
        "ascii", "strict"
    ).splitlines():

        key, sep, value = line.partition("=")

        if not sep or key not in PROPERTIES or key in values:
            raise ValueError("INVALID_SYSTEMD_RESPONSE")

        values[key] = value

    if set(values) != set(PROPERTIES):
        raise ValueError("INCOMPLETE_SYSTEMD_RESPONSE")

    for key in ("MainPID", "ControlPID"):
        value = values[key]

        if not value.isascii() or not value.isdecimal():
            raise ValueError("INVALID_SYSTEMD_PID")

        values[key] = int(value)

    return values


def stopped(status):
    return (
        status["ActiveState"] == "inactive"
        and status["SubState"] == "dead"
        and status["MainPID"] == 0
        and status["ControlPID"] == 0
    )


def running(status):
    return (
        status["LoadState"] == "loaded"
        and status["ActiveState"] == "active"
        and status["SubState"] == "running"
        and status["MainPID"] > 0
        and status["ControlPID"] == 0
    )


class NormalizationSystemd:

    def __init__(
        self, *,
        enabled=False,
        exclusive=None,
        writers_allowed=None,
        mounts_clear=None,
        start_authorized=None,
        canonical_safe=None,
        layout_verified=None,
        live_health=None,
        invoke=None,
    ):
        self.enabled = enabled is True
        self.exclusive = exclusive
        self.writers_allowed = writers_allowed
        self.mounts_clear = mounts_clear
        self.start_authorized = start_authorized
        self.canonical_safe = canonical_safe
        self.layout_verified = layout_verified
        self.live_health = live_health

        self.invoke = (
            systemd_command if invoke is None else invoke
        )

    @staticmethod
    def _confirmed(callback, *args):
        return callable(callback) and callback(*args) is True

    def _owned(self):
        return (
            self.enabled
            and self._confirmed(self.exclusive)
        )

    def _status(self, unit):
        if not self._owned():
            raise PermissionError("LIFECYCLE_NOT_OWNED")

        if unit not in LEGACY + V2:
            raise ValueError("UNMANAGED_UNIT")

        args = ["systemctl", "show", unit]

        for prop in PROPERTIES:
            args.extend(["-p", prop])

        args.append("--no-pager")

        return parse_status(self.invoke(args))

    def _control(self, operation, unit=None):
        if not self._owned():
            return False

        if operation == "daemon-reload":

            if unit is not None:
                raise ValueError("UNEXPECTED_UNIT")

            args = ["systemctl", operation]

        else:

            if (
                operation not in (
                    "disable", "stop", "enable", "start"
                )
                or unit not in LEGACY
            ):
                raise ValueError("FORBIDDEN_SYSTEMD_OPERATION")

            args = ["systemctl", operation, unit]

        return self.invoke(args).returncode == 0

    def _v2_idle(self):
        for unit in V2:

            status = self._status(unit)

            if not stopped(status):
                return False

            if status["LoadState"] == "not-found":

                if status["UnitFileState"] not in (
                    "", "not-found"
                ):
                    return False

            elif status["LoadState"] == "loaded":

                if status["UnitFileState"] != "disabled":
                    return False

            else:
                return False

        return True

    def _legacy_inventory(self):
        states = {}

        for unit in LEGACY:

            status = self._status(unit)

            if (
                status["LoadState"] != "loaded"
                or status["UnitFileState"] not in (
                    "enabled", "disabled"
                )
                or not (
                    stopped(status) or running(status)
                )
            ):
                raise ValueError("UNVERIFIED_LEGACY_UNIT")

            states[unit] = status

        return states

    def writers_frozen(self):
        try:
            if not self._owned() or not self._v2_idle():
                return False

            states = self._legacy_inventory()

            return (
                all(
                    stopped(state)
                    and state["UnitFileState"] == "disabled"
                    for state in states.values()
                )
                and self._confirmed(
                    self.writers_allowed, ()
                )
                and self._confirmed(self.mounts_clear)
            )

        except Exception:
            return False

    def freeze_writers(self):
        try:
            if not self._owned() or not self._v2_idle():
                return False

            states = self._legacy_inventory()

            if not self._confirmed(
                self.writers_allowed, LEGACY
            ):
                return False

            # Prevent ordinary boot activation before stopping.
            # External lifecycle fencing must also prevent
            # competing starts and unmanaged writers.
            for unit, state in states.items():

                if state["UnitFileState"] == "enabled":

                    if not self._control("disable", unit):
                        return False

            for unit in LEGACY:

                if not stopped(self._status(unit)):

                    if not self._control("stop", unit):
                        return False

            return self.writers_frozen()

        except Exception:
            return False

    def _start_gate(self):
        return (
            self._owned()
            and self._confirmed(self.start_authorized)
            and self._v2_idle()
            and self._confirmed(
                self.writers_allowed, LEGACY
            )
            and self._confirmed(self.canonical_safe)
        )

    def start_canonical(self):
        try:
            if not self._start_gate():
                return False

            # Validate the complete inventory before mutation.
            self._legacy_inventory()

            if not self._control("daemon-reload"):
                return False

            if not self._confirmed(
                self.layout_verified
            ):
                return False

            states = self._legacy_inventory()

            if any(
                state["NeedDaemonReload"] != "no"
                for state in states.values()
            ):
                return False

            for unit in LEGACY:

                if not self._start_gate():
                    return False

                if not self._confirmed(
                    self.layout_verified
                ):
                    return False

                state = self._legacy_inventory()[unit]

                if state["NeedDaemonReload"] != "no":
                    return False

                if state["UnitFileState"] == "disabled":

                    if not self._control("enable", unit):
                        return False

                state = self._status(unit)

                if state["UnitFileState"] != "enabled":
                    return False

                if stopped(state):

                    if not self._control("start", unit):
                        return False

                elif not running(state):
                    return False

            return True

        except Exception:
            return False

    def verify_live(self):
        try:
            if not self._start_gate():
                return False

            if not self._confirmed(
                self.layout_verified
            ):
                return False

            states = self._legacy_inventory()

            return (
                all(
                    running(state)
                    and state["UnitFileState"] == "enabled"
                    and state["NeedDaemonReload"] == "no"
                    for state in states.values()
                )
                and self._confirmed(self.live_health)
            )

        except Exception:
            return False
