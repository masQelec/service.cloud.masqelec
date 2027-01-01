"""E2/G8B candidate proof of exact data bindings in the game's mount namespace."""
import os
from pathlib import Path
import re
import subprocess

from . import gaming, gaming_mixed as mixed

FLAGS = {"ro", "noexec", "nosuid", "nodev"}
LANE = re.compile(r"(/run/masqelec-native-[0-9a-f]{16})/(gamedata|embedded)")


def require(ok):
    if not ok:
        raise mixed.Denied("NATIVE_PROJECTION_UNVERIFIED")


def records(raw):
    result = []
    for line in raw.splitlines():
        left, sep, right = line.partition(" - ")
        a, b = left.split(), right.split()
        require(sep and len(a) >= 6 and len(b) >= 3)
        result.append((a, b))
    require(result)
    return result


def bindings(host_raw, game_raw, projection, source):
    host = [(a,b) for a,b in records(host_raw)
            if a[4] == projection["root"] or b[1] == source]
    require(len(host) == 1)
    a,b = host[0]
    require(a[0] == str(projection["mount_id"]) and a[3] == "/" and
            a[4] == projection["root"] and b[0].startswith("fuse") and
            b[1] == source and FLAGS <= set(a[5].split(",")))
    device, filesystem = a[2], b[0]
    paths, lane = {}, None
    game = records(game_raw)
    for a,b in game:
        if b[1] != source and a[2] != device:
            continue
        target = LANE.fullmatch(a[4])
        require(target is not None and b[1] == source and a[2] == device and
                b[0] == filesystem and FLAGS <= set(a[5].split(",")))
        base, name = target.groups()
        require(a[3] == "/" + name and name not in paths and (lane is None or lane == base))
        lane = base
        paths[name] = a[4]
    require(set(paths) == {"gamedata", "embedded"})
    # Even a mount from another filesystem under a data bind is disallowed.
    for path in paths.values():
        require(sum(a[4] == path for a,b in game) == 1 and
                not any(a[4].startswith(path + "/") for a,b in game))
    return lane


def systemd_pid():
    reply = subprocess.run(["/usr/bin/systemctl", "show", "--all", "-p", "MainPID",
                            "-p", "InvocationID", "-p", "ControlGroup",
                            "-p", "LoadState", "-p", "ActiveState", "-p", "Job", mixed.UNIT],
                           check=True, capture_output=True, text=True, timeout=1)
    fields = dict(line.split("=", 1) for line in reply.stdout.splitlines() if "=" in line)
    require(fields.get("ControlGroup") == mixed.GROUP and fields.get("MainPID", "").isdigit()
            and fields.get("LoadState") == "loaded" and fields.get("ActiveState") == "active"
            and fields.get("Job") in gaming.NO_JOB
            and re.fullmatch(r"[a-f0-9]{32}", fields.get("InvocationID", ""))
            and fields["InvocationID"] != "0"*32)
    return int(fields["MainPID"]), fields.get("InvocationID")


def stamp(proc):
    # /proc/PID/stat field 22; comm may contain spaces and parentheses.
    stat = (proc / "stat").read_text().rsplit(")", 1)[1].split()
    return (stat[19], os.readlink(proc / "ns/mnt"))


def prove(owner, state, observed):
    """Double full active-unit observation around mountinfo.
    The default probe has already run; the second active-unit snapshot here
    proves the same invocation, group and idle job without another two calls.
    Preserve an injected/nonstandard probe as an additional independent fence.
    """
    pid, invocation = systemd_pid()
    require(pid > 0 and observed == ("RUNNING", invocation))
    proc = Path("/proc") / str(pid)
    before = stamp(proc)
    require(gaming.pid_in_group(pid, mixed.GROUP))
    host = Path("/proc/self/mountinfo").read_text()
    raw = (proc / "mountinfo").read_text()
    from . import gaming_native_protocol as protocol
    if protocol.squash(state):
        from . import gaming_squashfs_session as sq
        lane = sq.bindings(host, raw, state["native_projection"])
    else:
        lane = bindings(host, raw, state["native_projection"],
                        owner.projector.identity(state["reservation"]))
    require(before == stamp(proc) and (pid, invocation) == systemd_pid() and
            (owner.probe is mixed.game_unit or owner.probe() == observed)
            and gaming.pid_in_group(pid, mixed.GROUP)
            and raw == (proc / "mountinfo").read_text())
    return {"pid": pid, "start": before[0], "namespace": before[1], "lane":lane}
