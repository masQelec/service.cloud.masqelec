"""Authenticated local Cloud Gaming controller. No Kodi or network imports."""
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid

from lib import quiesce as q, storage_observation

OPS = {"capabilities", "status", "prepare_gaming", "confirm_gaming", "cancel", "release", "reconcile"}
SOURCES = ("LOCAL", "USB")
DEADLINE = 15
BOOT = Path("/proc/sys/kernel/random/boot_id")
SESSION = "session-v1"
MIXED_GAME = "mixed-game-v1"
MIXED_VIEW = "mixed-view-v1"
UNITS = ("kodi.service", "masqelec-retro-supervisor.service", "masqelec-retro-frontend.service")
GROUPS = tuple("/system.slice/" + unit for unit in UNITS)
NO_JOB = ("", "0", "[0 /]")


def uuid_text(value):
    return isinstance(value, str) and str(uuid.UUID(value)) == value


def validate(req):
    if (not isinstance(req, dict) or type(req.get("version")) is not int or req["version"] != 1
            or not isinstance(req.get("operation"), str) or req["operation"] not in OPS
            or not uuid_text(req.get("boot_id"))):
        raise ValueError("INVALID_REQUEST")
    op = req["operation"]
    fields = {"version", "operation", "boot_id"}
    if op != "capabilities":
        fields.add("session_id")
        if not uuid_text(req.get("session_id")):
            raise ValueError("INVALID_REQUEST")
    if op == "prepare_gaming":
        fields.update(("source", "resources"))
        source, resources = req.get("source"), req.get("resources")
        if (source not in (*SOURCES, "CLOUD") or not isinstance(resources, list) or len(resources) > 16
                or any(not isinstance(x, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", x) for x in resources)
                or len(set(resources)) != len(resources) or bool(resources) != (source == "CLOUD")):
            raise ValueError("INVALID_REQUEST")
    if set(req) != fields:
        raise ValueError("INVALID_REQUEST")


def _unit_states():
    states = []
    for unit in UNITS:
        result = subprocess.run(
            ["/usr/bin/systemctl", "show", "--all", "-p", "LoadState", "-p", "ActiveState",
             "-p", "MainPID", "-p", "ControlGroup", "-p", "Job", "-p", "InvocationID", unit], capture_output=True,
            text=True, timeout=1, check=False)
        fields = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
        if result.returncode and not (result.returncode == 1 and fields.get("LoadState") == "not-found"):
            raise ValueError("Unverified systemd status")
        states.append(fields)
    return states


def pid_in_group(pid, group, proc=Path("/proc")):
    """Positive membership proof needs only the nominated PID, not all tasks."""
    if type(pid) is not int or pid <= 0:
        return False
    try:
        rows = (proc / str(pid) / "cgroup").read_text().splitlines()
        memberships = [entry for hierarchy, controller, entry in
                       (row.split(":", 2) for row in rows)
                       if (hierarchy, controller) == ("0", "") or controller == "name=systemd"]
        return any(entry == group or entry.startswith(group + "/") for entry in memberships)
    except (OSError, ValueError):
        return False


def _processes(groups, proc=Path("/proc")):
    by_group = {group: [] for group in groups}
    for path in proc.iterdir():
        if not path.name.isdecimal():
            continue
        try:
            entries = [row.split(":", 2) for row in (path / "cgroup").read_text().splitlines()]
            # Match systemd's hierarchy on v1 or the unified hierarchy on v2.
            memberships = [entry for hierarchy, controller, entry in entries
                           if (hierarchy, controller) == ("0", "") or controller == "name=systemd"]
            if not memberships:
                raise ValueError("Missing systemd cgroup membership")
            matched = {group for group in groups
                       if any(entry == group or entry.startswith(group + "/") for entry in memberships)}
            if not matched:
                continue
            try:
                exe = (path / "exe").readlink().name
            except FileNotFoundError:
                # A zombie is still a member if its cgroup file survives.
                if not (path / "cgroup").exists():
                    continue
                exe = ""
        except (FileNotFoundError, ProcessLookupError):
            continue
        for group in matched:
            by_group[group].append((int(path.name), exe))
    return by_group


def _kodi_proof(require_idle, unit_states, processes, identity):
    try:
        snapshot = unit_states()
        if len(snapshot) != len(UNITS):
            return None
        kodi, *games = snapshot
        pid = int(kodi["MainPID"])
        invocation = kodi["InvocationID"]
        if not (kodi["LoadState"] == "loaded" and kodi["ActiveState"] == "active"
                and pid > 1 and kodi["ControlGroup"] == GROUPS[0]
                and kodi["Job"] in NO_JOB and re.fullmatch(r"[a-f0-9]{32}", invocation)
                and invocation != "0" * 32):
            return None
        before = identity(pid)
        if before is None:
            return None
        groups = GROUPS if require_idle else GROUPS[:1]
        if require_idle:
            for group, fields in zip(GROUPS[1:], games):
                if (fields["LoadState"] not in ("not-found", "loaded") or
                        fields["ActiveState"] not in ("inactive", "failed") or
                        fields.get("MainPID", "0") != "0" or fields.get("Job", "") not in NO_JOB
                        or fields.get("ControlGroup", "") not in ("", group)):
                    return None
        members = processes(groups)
        if (pid not in {member for member, _ in members[groups[0]]}
                or not any(exe == "kodi.bin" for _, exe in members[groups[0]])
                or any(members[group] for group in groups[1:])
                or unit_states() != snapshot or identity(pid) != before):
            return None
        return invocation
    except (OSError, ValueError, KeyError, IndexError, subprocess.SubprocessError):
        return None


def kodi_instance():
    return _kodi_proof(False, _unit_states, _processes, q.process_identity)


def recovery_safe(unit_states=_unit_states, processes=_processes, identity=q.process_identity):
    """Return the restored Kodi invocation only when gaming cgroups are empty."""
    return _kodi_proof(True, unit_states, processes, identity)


def assess(root, session, clock):
    now = clock()
    records = []
    from . import gaming_timing as timing
    with timing.stage("drain-check"):
        draining = not q.drained(root)
    if draining:
        records = q.active_work(root, now)
        if not records:
            records.append({"id": "unattributed", "worker": "unknown", "phase": "lease",
                            "classification": "DEFER", "age_ms": 0, "reason": "LEASE_UNATTRIBUTED",
                            "cancel": "not_requested", "state": "active", "children": []})
    with timing.stage("kodi-jobs"):
        jobs = q.has_kodi_jobs(root)
    for job in jobs:
        records.append({"id": "kodi-" + job["kind"], "worker": "kodi_library",
                        "phase": job["kind"],
                        "classification": (
                            "DEFER" if job.get("cooperative") is True
                            and job["kind"] in ("scan", "clean")
                            else "CRITICAL_BLOCKER"
                        ),
                        "pid": job["pid"], "age_ms": max(0, int((now-job["started"])*1000)),
                        "reason": "KODI_COMPLETION_UNVERIFIED", "cancel": "not_requested",
                        "state": "active", "children": []})
    if not draining and not records:
        return {"result": "READY", "blockers": []}
    critical = any(r["classification"] == "CRITICAL_BLOCKER" for r in records)
    expired = now - session["started"] >= DEADLINE
    return {"result": "BLOCKED" if critical or expired else "DRAINING",
            "reason": ("CRITICAL_WORK" if critical else
                       ("FUSE_CHILD_STILL_ACTIVE" if expired and any(
                           record["reason"] == "FUSE_CHILD_STILL_ACTIVE" for record in records) else
                        ("DRAIN_DEADLINE" if expired else "ACTIVE_LEASE"))),
            "blockers": records}


def command(req, root=q.ROOT, boot=BOOT, clock=time.monotonic, safe=recovery_safe,
            instance=kodi_instance, *, pilot=None):
    validate(req)
    boot_id = boot.read_text().strip()
    op, sid = req["operation"], req.get("session_id")
    response = {"version": 1, "boot_id": boot_id, "mode": None, "result": "ERROR"}
    if sid:
        response["session_id"] = sid
    if req["boot_id"] != boot_id:
        return {**response, "reason": "BOOT_MISMATCH"}
    if op == "status":
        # The daemon's internal observation may grow independently. The
        # published v1 storage schema forbids additional properties.
        observed = storage_observation.read(root)
        response["storage"] = {
            key: observed[key] for key in (
                "link", "route", "internet", "dns", "config_https",
                "onedrive_https", "oauth", "presence", "mount_health")
        }
    # Read-only external proof must not hold the admission lock. A confirm/release
    # race is fenced by re-reading the session under admission below.
    check_exit = op in ("release", "reconcile") or (op == "cancel" and pilot is not None)
    proof_started = clock() if check_exit else None
    restored = safe() if proof_started is not None else None
    mixed_view = q.read_state(root, MIXED_VIEW) if restored else None
    if mixed_view and (mixed_view.get("boot"), mixed_view.get("session")) == (boot_id, sid):
        from .gaming_mixed import game_unit

        try:
            if game_unit()[0] != "EXITED":
                restored = None
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            restored = None
    original = instance() if op == "confirm_gaming" else None
    try:
        with q._lock("admission", fcntl.LOCK_EX | fcntl.LOCK_NB, root):
            return dispatch(req, response, root, clock, proof_started, restored, original, pilot=pilot)
    except BlockingIOError:
        return {**response, "result": "BLOCKED", "reason": "ADMISSION_BUSY"}


def dispatch(req, response, root, clock, proof_started, restored, original, *, pilot=None):
    op, sid = req["operation"], req.get("session_id")
    session = q.read_state(root, SESSION)
    active = session is not None and session["mode"] != "NORMAL"
    response["mode"] = session["mode"] if active else "NORMAL"
    if q._token(root) is not None:
        response["mode"] = "DRAINING"
        return {**response, "result": "BLOCKED", "reason": "LEGACY_PAUSE_ACTIVE"}
    if op == "capabilities":
        sources = SOURCES if pilot is None else (*SOURCES, "CLOUD")
        return {**response, "result": "OK", "sources": sources, "deadline_seconds": DEADLINE}
    retired_name = "retired-" + sid
    retired = q.read_state(root, retired_name)
    if active and session["boot_id"] != response["boot_id"]:
        return {**response, "result": "BLOCKED", "reason": "SESSION_BOOT_UNVERIFIED"}
    if retired is not None:
        if active and session["id"] == sid:
            if op not in ("cancel", "release", "reconcile"):
                return {**response, "result": "BLOCKED", "reason": "RETIREMENT_PENDING"}
        elif op in ("cancel", "release", "reconcile"):
            return {**response, "result": retired["result"]}
        else:
            return {**response, "reason": "SESSION_RETIRED"}
    if active and session["id"] != sid:
        return {**response, "reason": "SESSION_OWNED"}
    if op == "prepare_gaming":
        if active and (session["source"] != req["source"] or session["resources"] != req["resources"]):
            return {**response, "reason": "SESSION_MISMATCH"}
        cloud = req["source"] == "CLOUD"
        if cloud and (pilot is None or not pilot.ready(sid, req["resources"])):
            return {**response, "result": "BLOCKED", "reason": "CLOUD_RESOURCE_UNVERIFIED",
                    "resources": req["resources"]}
        if not active:
            try:
                with q.service(root):
                    return {**response, "result": "BLOCKED", "reason": "CLOUD_SERVICE_UNVERIFIED"}
            except BlockingIOError:
                pass
            session = {"id": sid, "boot_id": response["boot_id"], "mode": "DRAINING",
                       "source": req["source"], "resources": req["resources"], "started": clock()}
            if cloud:
                session["generation"] = pilot.generation
                session["local_pilot"] = True
            q.write_state(root, SESSION, session)
            response["mode"] = "DRAINING"
    elif not active:
        return {**response, "reason": "SESSION_UNKNOWN"}
    if op in ("release", "reconcile", "cancel"):
        if q.read_state(root, MIXED_GAME) is not None:
            return {**response, "result": "BLOCKED", "reason": "GAME_RESERVATION_ACTIVE"}
        confirmed = session["mode"] == "GAMING"
        if confirmed and (op == "cancel" or not restored or not session.get("kodi_invocation")
                          or restored == session["kodi_invocation"] or proof_started < session["confirmed_at"]):
            return {**response, "result": "BLOCKED", "reason": "RECOVERY_UNVERIFIED"}
        if not confirmed and op == "release":
            return {**response, "reason": "SESSION_NOT_CONFIRMED"}
        local_pilot = session.get("local_pilot") is True
        if local_pilot:
            if (pilot is None or session.get("generation") != pilot.generation or not restored
                    or proof_started is None or proof_started < session["started"]):
                return {**response, "result": "BLOCKED", "reason": "RECOVERY_UNVERIFIED"}
        result = "RELEASED" if confirmed else "CANCELLED"
        # Fence off handoff before unpinning, including when recovery is interrupted.
        q.write_state(root, retired_name, {"result": result})
        if local_pilot:
            pilot.retire(sid)
        q.write_state(root, SESSION, {**session, "mode": "NORMAL"})
        return {**response, "mode": "NORMAL", "result": result}
    if session.get("source") == "CLOUD" and (
            pilot is None or session.get("local_pilot") is not True
            or session.get("generation") != pilot.generation or not pilot.ready(sid, session["resources"])):
        return {**response, "result": "BLOCKED", "reason": "CLOUD_RESOURCE_UNVERIFIED",
                "resources": session["resources"]}
    if session["mode"] == "GAMING":
        return {**response, "result": "CONFIRMED"}
    outcome = assess(root, session, clock)
    if op == "confirm_gaming" and outcome["result"] == "READY":
        if not original:
            return {**response, "result": "BLOCKED", "reason": "KODI_INSTANCE_UNVERIFIED"}
        try:
            with q.service(root):
                return {**response, "result": "BLOCKED", "reason": "CLOUD_SERVICE_UNVERIFIED"}
        except BlockingIOError:
            pass
        q.write_state(root, SESSION, {**session, "mode": "GAMING", "confirmed_at": clock(),
                                      "kodi_invocation": original})
        return {**response, "mode": "GAMING", "result": "CONFIRMED"}
    return {**response, **outcome}


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate JSON fields")
    return fields


def handle_request(request):
    try:
        from . import gaming_local_pilot

        pilot = gaming_local_pilot.configured(BOOT.read_text().strip())
        return command(request, pilot=pilot)
    except (ValueError, TypeError):
        return {"version": 1, "mode": None, "result": "ERROR", "reason": "INVALID_REQUEST_OR_STATE"}
    except (OSError, RuntimeError, KeyError, subprocess.SubprocessError):
        return {"version": 1, "mode": None, "result": "ERROR", "reason": "CONTROLLER_UNAVAILABLE"}


def main():
    if os.geteuid() != 0:
        print(json.dumps({"version": 1, "mode": None, "result": "ERROR", "reason": "UNAUTHORIZED"}))
        return 2
    try:
        payload = sys.stdin.buffer.read(8193)
        if len(payload) > 8192:
            raise ValueError
        result = handle_request(json.loads(payload, object_pairs_hook=_unique_fields))
    except (ValueError, TypeError):
        result = {"version": 1, "mode": None, "result": "ERROR", "reason": "INVALID_REQUEST_OR_STATE"}
    print(json.dumps(result))
    return 2 if result["result"] == "ERROR" else 0


if __name__ == "__main__":
    raise SystemExit(main())

