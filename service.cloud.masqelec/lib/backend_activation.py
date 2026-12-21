"""Activate the one managed backend at idle Kodi startup, with fenced fallback."""
import json
import os
import socket
import struct
import subprocess
import time

from . import backend_install as install, backend_owner as owner
from . import cloud_daemon, gaming_ipc, quiesce

ERRORS = (OSError, ValueError, RuntimeError, EOFError, KeyError, TypeError, subprocess.SubprocessError)
NO_JOB = ("", "0", "[0 /]")


def eligible():
    from . import constants, gaming_editorial, rclone_runtime_update as runtime
    from . import rclone_two_mount_rollout as rollout
    return (constants.RCLONE_TWO_MOUNT_FEATURE_ALLOWED is True
            and runtime.qualified_ng() and runtime.slot3_ready()
            and rollout.mode(True) == "active"
            and gaming_editorial.role() in ("MASTER", "CLIENT"))


def properties(run):
    path = install.UNIT_DIR / install.UNIT_NAME
    if not install._exact(path):
        raise ValueError("Unmanaged Cloud unit")
    raw = run("show", install.UNIT_NAME, "-p", "LoadState", "-p", "FragmentPath",
              "-p", "DropInPaths", "-p", "ActiveState", "-p", "MainPID",
              "-p", "Job", "-p", "UnitFileState", "--no-pager")
    state = dict(line.split("=", 1) for line in raw.splitlines() if "=" in line)
    if (state.get("LoadState") != "loaded" or state.get("FragmentPath") != str(path)
            or state.get("DropInPaths") != ""):
        raise ValueError("Unmanaged Cloud unit")
    return state


def stopped(state):
    return (state.get("ActiveState") in ("inactive", "failed")
            and state.get("MainPID") == "0" and state.get("Job") in NO_JOB)


def active_pid(state):
    if state.get("ActiveState") != "active" or state.get("Job") not in NO_JOB:
        return 0
    return max(0, int(state["MainPID"]))


def _connect(client, root, name, pid):
    client.settimeout(0.5)
    client.connect(str(root / name))
    peer, uid, _ = struct.unpack("iII", client.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    if uid != 0 or peer != pid:
        raise PermissionError("Unexpected Cloud IPC peer")


def ready(root, pid, version):
    """Prove both listeners belong to systemd's actual root MainPID."""
    if pid <= 1:
        return False
    try:
        with socket.socket(socket.AF_UNIX) as client:
            _connect(client, root, cloud_daemon.SOCKET, pid)
            client.sendall(b"status\n")
            response = cloud_daemon.receive_line(client, 8192, timeout=0.5)
            if not response.endswith(b"\n"):
                return False
            status = json.loads(response)
            if (not isinstance(status, dict) or status.get("version") != 1
                    or status.get("mode") != "NORMAL" or not status.get("ticks")
                    or not isinstance(status.get("storage"), dict)):
                return False
        with socket.socket(socket.AF_UNIX) as client:
            _connect(client, root, gaming_ipc.NAME, pid)
            raw = gaming_ipc.encode({"transport": gaming_ipc.VERSION, "id": "activation",
                "protocol": "transport/1", "request": {"operation": "capabilities"}})
            client.sendall(struct.pack("!I", len(raw)) + raw)
            deadline = time.monotonic() + 0.5
            size, = struct.unpack("!I", gaming_ipc._read_exact(client, 4, deadline))
            if not 0 < size <= gaming_ipc.MAX_CONTROL:
                return False
            reply = gaming_ipc.decode(gaming_ipc._read_exact(client, size, deadline))
            if not isinstance(reply, dict):
                return False
            caps = reply.get("response")
            return (reply.get("transport") == gaming_ipc.VERSION
                    and reply.get("id") == "activation" and isinstance(caps, dict)
                    and caps.get("result") == "OK" and caps.get("cloud_version") == version
                    and caps.get("protocols") == {p: list(ops) for p, ops in gaming_ipc.OPS.items()}
                    and "prepare-resolves-direct" in caps.get("features", []))
    except ERRORS:
        return False


def activate(path, version, root=quiesce.ROOT, *, run=install._systemctl,
             register=install.ensure_installed, check=eligible, inspect=properties,
             probe=ready, clock=time.monotonic, sleep=time.sleep):
    """Never stop a pre-existing active daemon; rollback only our own start."""
    def wait(predicate, seconds):
        deadline = clock() + seconds
        while True:
            state = inspect(run)
            if predicate(state):
                return state
            if clock() >= deadline:
                return None
            sleep(0.2)

    def listening(state):
        pid = active_pid(state)
        return pid > 1 and probe(root, pid, version)

    try:
        if not check():
            return "DEFERRED_BACKEND_RUNTIME"
        with quiesce._lock("backend-activation", owner.EXCLUSIVE, root), \
                quiesce.service(root), quiesce._lock("admission", owner.EXCLUSIVE, root):
            if quiesce.closed(root) or not quiesce.drained(root) or quiesce.has_kodi_jobs(root):
                return "DEFERRED_BACKEND_BUSY"
            registration = register()
            if registration != "BACKEND_UNIT_READY":
                return registration
            current = owner.selected(path)
            state = inspect(run)
            if current == owner.DAEMON and listening(state):
                # A healthy running backend is never restarted on Kodi return.
                if state.get("UnitFileState") != "enabled":
                    run("enable", install.UNIT_NAME)
                state = inspect(run)
                return ("BACKEND_ACTIVE" if state.get("UnitFileState") == "enabled"
                        and listening(state) else "BLOCKED_BACKEND_ENABLE")
            if not stopped(state):
                return "BLOCKED_BACKEND_EXISTING_UNIT"
            with quiesce._lock("backend", owner.EXCLUSIVE, root):
                if current != owner.DAEMON:
                    quiesce.write_state(path, owner.SELECTOR, {"version": 1, "owner": owner.DAEMON})
            try:
                run("start", "--no-block", install.UNIT_NAME)
                if wait(listening, 10) is None:
                    raise RuntimeError("Backend not ready")
                if inspect(run).get("UnitFileState") != "enabled":
                    run("enable", install.UNIT_NAME)
                state = inspect(run)
                if state.get("UnitFileState") != "enabled" or not listening(state):
                    raise RuntimeError("Backend enable/readiness failed")
                return "BACKEND_ACTIVE"
            except ERRORS:
                # The activation lock suppresses new daemon maintenance while
                # we cancel only the unit we started. Do not touch mounts.
                try:
                    inspect(run)
                    run("stop", "--no-block", install.UNIT_NAME)
                    if wait(stopped, 12) is None:
                        return "BLOCKED_BACKEND_ROLLBACK"
                    with quiesce._lock("backend", owner.EXCLUSIVE, root):
                        if not stopped(inspect(run)):
                            return "BLOCKED_BACKEND_ROLLBACK"
                        quiesce.write_state(path, owner.SELECTOR, {"version": 1, "owner": owner.ADDON})
                    return "BACKEND_ADDON_FALLBACK"
                except ERRORS:
                    return "BLOCKED_BACKEND_ROLLBACK"
    except BlockingIOError:
        return "DEFERRED_BACKEND_BUSY"
    except ERRORS:
        return "BLOCKED_BACKEND_ACTIVATION"
