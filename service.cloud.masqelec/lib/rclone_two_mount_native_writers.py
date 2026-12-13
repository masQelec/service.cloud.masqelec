"""Read-only native rclone writer inventory.

A process is permitted only when its PID, executable,
arguments and systemd cgroup match a managed service.

No process is stopped or modified by this module.
"""

import os
import subprocess
from pathlib import Path

from lib import rclone_mount_isolation as isolation
from lib import rclone_two_mount_plan as plan
from lib import rclone_two_mount_rollout as rollout

LEGACY = rollout.LEGACY_SERVICES

PROPERTIES = (
    "LoadState",
    "ActiveState",
    "SubState",
    "MainPID",
    "ControlPID",
    "ControlGroup",
    "NeedDaemonReload",
)


def expected_commands(units, recovery_path=None):
    """Build the expected legacy process arguments."""

    plan.validate_legacy_units(units)

    if recovery_path is not None:

        from lib import rclone_two_mount_recovery_units as recovery

        overrides = recovery.overrides(
            units, recovery_path
        )

        units = {
            name: content.replace(
                b"ExecStart=\n", b"", 1
            )
            for name, content in overrides.items()
        }

    return {
        name: tuple(isolation._start_args(units[name]))
        for name in LEGACY
    }


def unit_status(unit):
    """Read systemd properties without exposing command output."""

    if unit not in LEGACY:
        raise ValueError("Unexpected unit")

    result = subprocess.run(
        [
            "systemctl", "show",
            "--no-pager",
            "--property=" + ",".join(PROPERTIES),
            unit,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=5,
        check=False,
    )

    if result.returncode != 0 or len(result.stdout) > 16384:
        raise ValueError("Unknown unit status")

    values = {}

    for line in result.stdout.decode("utf-8").splitlines():

        key, separator, value = line.partition("=")

        if not separator or key in values:
            raise ValueError("Invalid unit properties")

        values[key] = value

    if set(values) != set(PROPERTIES):
        raise ValueError("Incomplete unit properties")

    return values


def _read(path, limit):
    with open(path, "rb") as stream:
        raw = stream.read(limit + 1)

    if len(raw) > limit:
        raise ValueError("Incomplete process inventory")

    return raw


def _generation(directory):
    raw = _read(directory / "stat", 8192)

    # Field 22: process starttime.
    # The comm field can contain spaces and parentheses.
    end = raw.rfind(b")")

    if end < 0:
        raise ValueError("Invalid process stat")

    fields = raw[end + 1:].split()

    if len(fields) < 20:
        raise ValueError("Incomplete process stat")

    return int(fields[19])


def _cgroups(directory):
    raw = _read(
        directory / "cgroup", 65536
    ).decode("utf-8", "strict")

    groups = []

    for line in raw.splitlines():

        parts = line.split(":", 2)

        if len(parts) != 3:
            raise ValueError("Invalid process cgroup")

        number, controllers, group = parts

        if (
            number == "0" and controllers == ""
        ) or "name=systemd" in controllers.split(","):
            groups.append(group)

    if not groups:
        raise ValueError("Unknown systemd cgroup")

    return tuple(groups)


def inventory(expected, proc_root="/proc"):

    root = Path(proc_root)

    binaries = {
        os.path.realpath(args[0])
        for args in expected.values()
    }

    found = {}

    for directory in root.iterdir():

        if not directory.name.isdigit():
            continue

        try:

            before = _generation(directory)

            comm = _read(
                directory / "comm", 256
            ).strip().decode("utf-8", "strict")

            raw = _read(
                directory / "cmdline", 131072
            )

            if not raw:

                if comm.startswith("rclone"):

                    raise ValueError(
                        "Unidentified rclone process"
                    )

                continue

            executable = os.readlink(
                directory / "exe"
            )

            if not os.path.isabs(executable):
                raise ValueError("Unknown executable")

            argv0 = raw.split(
                bytes([0]), 1
            )[0].decode("utf-8", "strict")

            recognized = (
                comm.startswith("rclone")
                or os.path.basename(
                    argv0
                ).startswith("rclone")
                or os.path.basename(
                    executable
                ).startswith("rclone")
                or executable in binaries
            )

            # Exigir identidad estable incluso al
            # descartar un proceso ajeno a rclone.

            if before != _generation(directory):

                raise ValueError(
                    "Process identity changed"
                )

            if not recognized:

                if not raw.endswith(bytes([0])):

                    pass

                continue

            # Para rclone se mantiene la validacion
            # estricta de todos sus argumentos.

            if not raw.endswith(bytes([0])):

                pass

                raise ValueError(
                    "Incomplete rclone command line"
                )

            args = tuple(
                value.decode("utf-8", "strict")
                for value in raw[:-1].split(
                    bytes([0])
                )
            )

            groups = _cgroups(directory)

            after = _generation(directory)

            if before != after:

                raise ValueError(
                    "Process identity changed"
                )

            found[int(directory.name)] = (
                before,
                executable,
                args,
                groups
            )

        except (
            FileNotFoundError,
            ProcessLookupError
        ):

            # Solo aceptar la desaparicion si el PID
            # realmente ya no existe.

            try:

                os.stat(directory)

            except FileNotFoundError:

                pass

                continue

            raise

    return found


def _authorized_pids(expected, allowed, status):

    result = {}

    for unit in LEGACY:

        values = status(unit)

        if set(values) != set(PROPERTIES):
            raise ValueError("Incomplete unit status")

        if (
            values["LoadState"] != "loaded"
            or values["NeedDaemonReload"] not in ("yes", "no")
            or values["ControlPID"] != "0"
        ):
            raise ValueError("Unstable unit status")

        pid_raw = values["MainPID"]

        if not pid_raw.isascii() or not pid_raw.isdigit():
            raise ValueError("Invalid service PID")

        pid = int(pid_raw)

        state = (
            values["ActiveState"],
            values["SubState"],
        )

        if state == ("inactive", "dead") and pid == 0:
            continue

        if (
            unit not in allowed
            or values["NeedDaemonReload"] != "no"
            or state != ("active", "running")
            or pid <= 0
            or pid in result
        ):
            raise ValueError("Unexpected running service")

        group = values["ControlGroup"]

        if (
            not group.startswith("/")
            or group == "/"
            or group.rsplit("/", 1)[-1] != unit
        ):
            raise ValueError("Unexpected service cgroup")

        result[pid] = (
            expected[unit],
            group,
        )

    return result


def verify(expected, allowed=(), *,
           proc_root="/proc", status=None):

    """True only for a consistent, fully identified inventory."""

    status = unit_status if status is None else status

    try:

        if set(expected) != set(LEGACY):
            return False

        if not set(allowed).issubset(LEGACY):
            return False

        before = _authorized_pids(
            expected, allowed, status
        )

        processes = inventory(
            expected, proc_root
        )

        if set(processes) != set(before):
            return False

        for pid, (args, group) in before.items():

            _, executable, actual, groups = processes[pid]

            if actual != tuple(args):
                return False

            if executable != os.path.realpath(args[0]):
                return False

            if group not in groups:
                return False

        # Reject changes while collecting the inventory.
        after = _authorized_pids(
            expected, allowed, status
        )

        if before != after:
            return False

        return processes == inventory(
            expected, proc_root
        )

    except (
        OSError, ValueError, TypeError,
        KeyError, UnicodeError,
        subprocess.TimeoutExpired,
    ):
        return False


def effective_execstart(unit):
    """Read the effective systemd ExecStart without modifying it."""

    if unit not in LEGACY:
        raise ValueError("Unexpected unit")

    result = subprocess.run(
        [
            "systemctl", "show",
            "--no-pager",
            "--property=ExecStart",
            "--value",
            unit,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=5,
        check=False,
    )

    if result.returncode != 0 or len(result.stdout) > 32768:
        raise ValueError("Unknown effective ExecStart")

    return result.stdout.decode("utf-8", "strict").strip()


def matches_execstart(raw, expected):
    """Accept only a single unambiguous command matching saved argv."""

    import re

    if not isinstance(raw, str) or not expected:
        return False

    if not all(
        isinstance(arg, str)
        and re.fullmatch(r"[A-Za-z0-9_./:=,+%@-]+", arg)
        for arg in expected
    ):
        return False

    if not raw.startswith("{ ") or not raw.endswith(" }"):
        return False

    body = raw[2:-2]

    if any(char in body for char in "{}\n\r"):
        return False

    fields = {}

    for part in body.split(" ; "):

        key, sep, value = part.partition("=")

        if not sep or key in fields:
            return False

        fields[key] = value

    return (
        fields.get("path") == expected[0]
        and fields.get("argv[]") == " ".join(expected)
        and fields.get("ignore_errors") == "no"
    )


def verify_effective(expected, *, read=None, status=None):
    """Verify effective canonical commands after daemon-reload."""

    read = effective_execstart if read is None else read
    status = unit_status if status is None else status

    try:

        if set(expected) != set(LEGACY):
            return False

        for unit in LEGACY:

            before = status(unit)

            if (
                before["LoadState"] != "loaded"
                or before["NeedDaemonReload"] != "no"
                or before["ControlPID"] != "0"
            ):
                return False

            if not matches_execstart(
                read(unit), expected[unit]
            ):
                return False

            if before != status(unit):
                return False

        return True

    except (
        OSError, ValueError, TypeError,
        KeyError, UnicodeError,
        subprocess.TimeoutExpired,
    ):
        return False
