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
UNITS = ("kodi.service", "masqelec-retro-supervisor.service", "masqelec-retro-frontend.service")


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
             "-p", "MainPID", "-p", "ControlGroup", "-p", "Job", unit], capture_output=True,
            text=True, timeout=1, check=False)
        fields = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
        if result.returncode and not (result.returncode == 1 and fields.get("LoadState") == "not-found"):
            raise ValueError("Unverified systemd status")
        states.append(fields)
    return states


def _processes(groups, proc=Path("/proc")):
    by_group = {group: [] for group in groups}
    for path in proc.iterdir():
        if not path.name.isdecimal():
            continue
        try:
            memberships = [row.split(":", 2)[2] for row in (path / "cgroup").read_text().splitlines()]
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
            by_group[group].append(exe)
    return by_group


def recovery_safe(unit_states=_unit_states, processes=_processes):
    """Prove Kodi returned and no process remains in the supported gaming units."""
    try:
        snapshot = unit_states()
        kodi, *games = snapshot
        if not (kodi["LoadState"] == "loaded" and kodi["ActiveState"] == "active"
                and int(kodi["MainPID"]) > 1 and kodi["ControlGroup"]
                and kodi["Job"] in ("", "0")):
            return False
        groups = [kodi["ControlGroup"]]
        for unit, fields in zip(UNITS[1:], games):
            if (fields["LoadState"] not in ("not-found", "loaded") or
                    fields["ActiveState"] not in ("inactive", "failed") or
                    fields.get("MainPID", "0") != "0" or fields.get("Job", "") not in ("", "0")):
                return False
            groups.append(fields.get("ControlGroup") or "/system.slice/" + unit)
        members = processes(groups)
        return ("kodi.bin" in members[groups[0]] and not any(members[g] for g in groups[1:])
                and unit_states() == snapshot)
    except (OSError, ValueError, KeyError, IndexError, subprocess.SubprocessError):
        return False


def assess(root, session, clock):
    now = clock()
    records = []
    draining = not q.drained(root)
    if draining:
        records = q.active_work(root, now)
        if not records:
            records.append({"id": "unattributed", "worker": "unknown", "phase": "lease",
                            "classification": "DEFER", "age_ms": 0, "reason": "LEASE_UNATTRIBUTED",
                            "cancel": "not_requested", "state": "active", "children": []})
    for job in q.has_kodi_jobs(root):
        records.append({"id": "kodi-" + job["kind"], "worker": "kodi_library",
                        "phase": job["kind"], "classification": "CRITICAL_BLOCKER",
                        "pid": job["pid"], "age_ms": max(0, int((now-job["started"])*1000)),
                        "reason": "KODI_COMPLETION_UNVERIFIED", "cancel": "not_requested",
                        "state": "active", "children": []})
    if not draining and not records:
        return {"result": "READY", "blockers": []}
    critical = any(r["classification"] == "CRITICAL_BLOCKER" for r in records)
    expired = now - session["started"] >= DEADLINE
    return {"result": "BLOCKED" if critical or expired else "DRAINING",
            "reason": "CRITICAL_WORK" if critical else ("DRAIN_DEADLINE" if expired else "ACTIVE_LEASE"),
            "blockers": records}


def command(req, root=q.ROOT, boot=BOOT, clock=time.monotonic, safe=recovery_safe):
    validate(req)
    boot_id = boot.read_text().strip()
    op, sid = req["operation"], req.get("session_id")
    response = {"version": 1, "boot_id": boot_id, "mode": None, "result": "ERROR"}
    if sid:
        response["session_id"] = sid
    if req["boot_id"] != boot_id:
        return {**response, "reason": "BOOT_MISMATCH"}
    if op == "status":
        response["storage"] = storage_observation.read(root)
    # Read-only external proof must not hold the admission lock. A confirm/release
    # race is fenced by re-reading the session under admission below.
    proof_started = clock() if op in ("release", "reconcile") else None
    externally_safe = safe() if proof_started is not None else False
    try:
        with q._lock("admission", fcntl.LOCK_EX | fcntl.LOCK_NB, root):
            return dispatch(req, response, root, clock, proof_started if externally_safe else None)
    except BlockingIOError:
        return {**response, "result": "BLOCKED", "reason": "ADMISSION_BUSY"}


def dispatch(req, response, root, clock, proof_started):
    op, sid = req["operation"], req.get("session_id")
    session = q.read_state(root, SESSION)
    active = session is not None and session["mode"] != "NORMAL"
    response["mode"] = session["mode"] if active else "NORMAL"
    if q._token(root) is not None:
        response["mode"] = "DRAINING"
        return {**response, "result": "BLOCKED", "reason": "LEGACY_PAUSE_ACTIVE"}
    if op == "capabilities":
        return {**response, "result": "OK", "sources": SOURCES, "deadline_seconds": DEADLINE}
    retired_name = "retired-" + sid
    retired = q.read_state(root, retired_name)
    if active and session["boot_id"] != response["boot_id"]:
        return {**response, "result": "BLOCKED", "reason": "SESSION_BOOT_UNVERIFIED"}
    if (retired is not None and not (active and session["id"] == sid
                                     and op in ("cancel", "release", "reconcile"))):
        if op in ("cancel", "release", "reconcile"):
            return {**response, "result": retired["result"]}
        return {**response, "reason": "SESSION_RETIRED"}
    if active and session["id"] != sid:
        return {**response, "reason": "SESSION_OWNED"}
    if op == "prepare_gaming":
        if active and (session["source"] != req["source"] or session["resources"] != req["resources"]):
            return {**response, "reason": "SESSION_MISMATCH"}
        if req["source"] == "CLOUD":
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
            q.write_state(root, SESSION, session)
            response["mode"] = "DRAINING"
    elif not active:
        return {**response, "reason": "SESSION_UNKNOWN"}
    if op in ("release", "reconcile", "cancel"):
        confirmed = session["mode"] == "GAMING"
        if confirmed and (op == "cancel" or proof_started is None or proof_started < session["confirmed_at"]):
            return {**response, "result": "BLOCKED", "reason": "RECOVERY_UNVERIFIED"}
        if not confirmed and op == "release":
            return {**response, "reason": "SESSION_NOT_CONFIRMED"}
        result = "RELEASED" if confirmed else "CANCELLED"
        q.write_state(root, retired_name, {"result": result})
        q.write_state(root, SESSION, {**session, "mode": "NORMAL"})
        return {**response, "mode": "NORMAL", "result": result}
    if session["mode"] == "GAMING":
        return {**response, "result": "CONFIRMED"}
    outcome = assess(root, session, clock)
    if op == "confirm_gaming" and outcome["result"] == "READY":
        try:
            with q.service(root):
                return {**response, "result": "BLOCKED", "reason": "CLOUD_SERVICE_UNVERIFIED"}
        except BlockingIOError:
            pass
        q.write_state(root, SESSION, {**session, "mode": "GAMING", "confirmed_at": clock()})
        return {**response, "mode": "GAMING", "result": "CONFIRMED"}
    return {**response, **outcome}


def main():
    if os.geteuid() != 0:
        print(json.dumps({"version": 1, "mode": None, "result": "ERROR", "reason": "UNAUTHORIZED"}))
        return 2
    try:
        payload = sys.stdin.buffer.read(8193)
        if len(payload) > 8192:
            raise ValueError
        result = command(json.loads(payload))
    except (ValueError, TypeError):
        result = {"version": 1, "mode": None, "result": "ERROR", "reason": "INVALID_REQUEST_OR_STATE"}
    except (OSError, RuntimeError, KeyError):
        result = {"version": 1, "mode": None, "result": "ERROR", "reason": "CONTROLLER_UNAVAILABLE"}
    print(json.dumps(result))
    return 2 if result["result"] == "ERROR" else 0


if __name__ == "__main__":
    raise SystemExit(main())
