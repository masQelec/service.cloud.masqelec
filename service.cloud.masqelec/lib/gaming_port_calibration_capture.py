"""E6 bounded local diagnostic artifacts, without activation or transport."""
import fcntl
import os
from pathlib import Path
import shutil
import stat

from . import gaming_runtime_evidence_export as ex
from . import gaming_port_calibration_wire as w
from .rclone_two_mount_journal import _private_dir, _sync

ROOT = "runtime-calibration-artifacts-v1"
MAX_SESSION = 16 * 1024**2
MAX_TOTAL = 128 * 1024**2
MAX_FILES = 128
MIN_AVAILABLE = 64 * 1024**2
MAX_TEMPERATURE_MC = 85000


def health():
    """Device-only readings, never a port memory or cache measurement."""
    out = dict(memory_used_bytes=None, memory_available_bytes=None,
               temperature_mc=None, io_pressure_ppm=None)
    try:
        with Path("/proc/meminfo").open() as f:
            raw = f.read(16385)
        if len(raw) > 16384:
            raise ValueError("MEMINFO_LIMIT")
        values = {}
        for line in raw.splitlines():
            fields = line.split()
            if len(fields) == 3 and fields[0] in ("MemTotal:", "MemAvailable:") and fields[2] == "kB":
                values[fields[0]] = int(fields[1])*1024
        total, available = values["MemTotal:"], values["MemAvailable:"]
        if 0 <= available <= total:
            out.update(memory_used_bytes=total-available, memory_available_bytes=available)
    except (OSError, ValueError, KeyError):
        pass
    try:
        # Thermal zones are heterogeneous; retain the maximum valid device reading.
        temps = []
        for p in list(Path("/sys/class/thermal").glob("thermal_zone*/temp"))[:64]:
            try:
                n = int(p.read_text().strip())
                if -40000 <= n <= 150000:
                    temps.append(n)
            except (OSError, ValueError):
                pass
        if temps:
            out["temperature_mc"] = max(temps)
    except OSError:
        pass
    try:
        from decimal import Decimal
        with Path("/proc/pressure/io").open() as f:
            lines = f.read(4096).splitlines()
        for line in lines:
            if line.startswith("full "):
                raw = next(x[6:] for x in line.split() if x.startswith("avg10="))
                v = int(Decimal(raw)*10000)
                if 0 <= v <= 1000000:
                    out["io_pressure_ppm"] = v
    except (OSError, ValueError, ArithmeticError, StopIteration):
        pass
    return out


def abort_reason(sample):
    if sample.get("memory_available_bytes") is not None and sample["memory_available_bytes"] < MIN_AVAILABLE:
        return "MEMORY_PRESSURE"
    if sample.get("temperature_mc") is not None and sample["temperature_mc"] >= MAX_TEMPERATURE_MC:
        return "THERMAL_PRESSURE"
    return None


class Capture:
    """Raw accepted trace windows and raw sampled counters, bounded in RAM.
    No raw trace is sent; the sidecar binds immutable local bytes by SHA256.
    """
    def __init__(self):
        self.trace = bytearray()
        self.limited = False

    def append(self, raw, start, end):
        # Trace may contain task names/PIDs; kept locally with private permissions.
        line = ex.canonical(dict(start_monotonic_ns=start, end_monotonic_ns=end, trace=raw))+b"\n"
        if len(self.trace)+len(line) > MAX_SESSION:
            self.limited = True
            return False
        self.trace.extend(line)
        return True

    def items(self, samples, report):
        # Preserve sampled counters exactly, separately from derived metrics.
        counters = ex.canonical(dict(schema="port-calibration-local-counters/1", samples=samples))
        markers = ex.canonical(dict(schema="port-calibration-local-markers/1",
            events=[e for e in report["events"] if e["kind"] in ("phase","session_state")]))
        correlation = ex.canonical(correlate(report))
        result = [("COUNTERS","RAW",counters),("MARKERS","RAW",markers),
                  ("OTHER","RAW",correlation)]
        if self.trace:
            result.append(("TRACE","CANONICAL_NDJSON",bytes(self.trace)))
        return result


def retain(profile, items):
    """Content-addressed, atomic, replay-safe, fail closed on quota/foreign entries."""
    root = ex.private_profile(profile)/ROOT
    try:
        root.mkdir(mode=0o700)
        _sync(root.parent)
    except FileExistsError:
        pass
    _private_dir(root)
    fd = os.open(root/".lock", os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK, 0o600)
    try:
        st = os.fstat(fd)
        w.need(stat.S_ISREG(st.st_mode) and st.st_uid==os.geteuid() and stat.S_IMODE(st.st_mode)==0o600,"ARTIFACT_LOCK")
        fcntl.flock(fd,fcntl.LOCK_EX)
        known = {}
        for path in root.iterdir():
            if path.name == ".lock":
                continue
            # Interrupted writes are recoverable only for an identical input below.
            name = path.name.removeprefix(".pending-")
            w.digest(name)
            data = ex.private_read(path, MAX_SESSION)
            if path.name == name:
                w.need(w.sha(data)==name,"ARTIFACT_CORRUPT")
            known[path.name] = len(data)
        refs = []
        unique = {}
        for kind,fmt,raw in items:
            w.need(type(raw) is bytes and 0<len(raw)<=MAX_SESSION,"ARTIFACT_SIZE")
            sha = w.sha(raw)
            w.need(sha not in unique,"ARTIFACT_DUPLICATE")
            unique[sha] = raw
            refs.append(dict(kind=kind,format=fmt,sha256=sha,size_bytes=len(raw)))
        w.need(sum(map(len,unique.values())) <= 128*1024**2,"ARTIFACT_SESSION")
        new = {sha:raw for sha,raw in unique.items() if sha not in known}
        for name in known:
            if name.startswith(".pending-"):
                sha = name[9:]
                w.need(sha in unique and unique[sha].startswith(ex.private_read(root/name,MAX_SESSION)),"ARTIFACT_PENDING")
        w.need(len(known)+len(new)<=MAX_FILES and
               sum(known.values())+sum(map(len,new.values()))<=MAX_TOTAL and
               shutil.disk_usage(root).free>=ex.MIN_FREE+sum(map(len,new.values())),"ARTIFACT_QUOTA")
        for sha,raw in unique.items():
            dest, pending = root/sha, root/(".pending-"+sha)
            if dest.exists():
                w.need(ex.private_read(dest,MAX_SESSION)==raw,"ARTIFACT_CONFLICT")
            else:
                if pending.exists() and ex.private_read(pending,MAX_SESSION)!=raw:
                    pending.unlink()
                    _sync(root)
                if not pending.exists():
                    ex._write_new(pending,raw)
                os.link(pending,dest,follow_symlinks=False)
                _sync(root)
            if pending.exists():
                pending.unlink()
                _sync(root)
        return sorted(refs,key=lambda r:r["sha256"])
    finally:
        os.close(fd)


def correlate(report):
    """Cross-layer diagnostic only; not hit/miss, useful payload, or attribution.
    Compare each verified LOOP event against the last stable VFS snapshot.
    Snapshot overlap may have changed before the BIO and is never a cache hit.
    """
    obs=report.get("observations",{})
    snapshots=[(s["vfs_sample_ns"],s["vfs"]) for s in obs.get("samples",[]) if s["vfs"] is not None]
    snapshots.sort(key=lambda x:x[0])
    rows=[]
    for r in obs.get("foreground_context_reads",[]):
        preceding=next(((t,v) for t,v in reversed(snapshots) if t<=r["t_ns"]),None)
        overlap=None
        age=None
        if preceding:
            t,v=preceding
            age=r["t_ns"]-t
            a,b=r["offset_bytes"],r["offset_bytes"]+r["length_bytes"]
            overlap=sum(max(0,min(b,o+n)-max(a,o)) for o,n in v["ranges"])
        rows.append(dict(t_ns=r["t_ns"],offset_bytes=r["offset_bytes"],length_bytes=r["length_bytes"],
                         prior_vfs_overlap_bytes=overlap,prior_vfs_age_ns=age))
    scheduler={}
    for e in report["events"]:
        if e["kind"]=="scheduler_read" and e["result"]=="OK":
            scheduler[e["source"]]=scheduler.get(e["source"],0)+e["returned_bytes"]
    return dict(schema="port-calibration-local-correlation/1",classification="ESTIMATED",
        scope="LOOP_AND_VFS_SNAPSHOT_ONLY",loop_rows=rows,scheduler_verified_bytes=scheduler,
        logical_read_bytes=None,rclone_remote_bytes=None,cache_hit_count=None,cache_miss_count=None)
