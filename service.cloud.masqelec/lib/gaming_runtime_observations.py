"""B2: opt-in, bounded diagnostic observations. No RC, mount or policy mutation.
Block trace is attached-main-task context only (includes kernel readahead).
TCP counters are process transport observations, never per-image transfer proof.
"""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import stat
import selectors
import subprocess
import time
import uuid

BLOCK = 4 * 1024**2
ENABLE = "squashfs-evidence-b2-enable-v1"
MAX_SAMPLES = 128
MAX_READS = 4096
MAX_VFS_RANGES = 2048
MAX_TRACE = 256 * 1024
MAX_SS = 512 * 1024
INTERVAL_NS = 5_000_000_000


def bounded(path, limit):
    with path.open("r") as stream:
        raw = stream.read(limit+1)
    if len(raw) > limit:
        raise ValueError("OBSERVATION_LIMIT")
    return raw


def marker(root, state):
    from . import quiesce as q, gaming_squashfs_adaptive as adaptive
    try:
        row = q.read_state(root, ENABLE)
        keys = {"boot", "descriptor_sha256"}
        reference = row.get("reference_link_bps", adaptive.REFERENCE_LINK_BPS)
        if (set(row) in (keys, keys | {"reference_link_bps"})
                and row["boot"] == state["boot"]
                and row["descriptor_sha256"] == state["squashfs_digest"]
                and type(reference) is int
                and 1 <= reference <= 10_000_000_000):
            return reference
    except Exception:
        pass
    return None


def cache_ranges(cache, remote, relative, size, mtime):
    """Stable metadata snapshot only, not a read result or transfer counter."""
    try:
        relative = Path(relative)
        if relative.is_absolute() or ".." in relative.parts:
            return None
        data = cache/"vfs"/remote/relative
        meta = cache/"vfsMeta"/remote/relative
        if data.resolve(strict=True) != data or meta.resolve(strict=True) != meta:
            return None
        def stamp(s):
            return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)
        d = data.lstat()
        if not stat.S_ISREG(d.st_mode) or d.st_uid != os.geteuid() or d.st_size != size:
            return None
        fd = os.open(meta, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as f:
            m = os.fstat(f.fileno())
            if not stat.S_ISREG(m.st_mode) or m.st_uid != os.geteuid() or m.st_size > 65536:
                return None
            raw = f.read(65537)
            after = os.fstat(f.fileno())
        if (len(raw) > 65536 or stamp(m) != stamp(after)
                or stamp(m) != stamp(meta.lstat()) or stamp(d) != stamp(data.lstat())):
            return None
        dt = datetime.fromtimestamp(mtime, timezone.utc)
        row = json.loads(raw)
        fingerprint = str(size)+","+dt.strftime("%Y-%m-%d %H:%M:%S +0000 UTC")
        if (dt.microsecond or type(row.get("Size")) is not int or row["Size"] != size
                or row.get("Dirty") is not False or row.get("Fingerprint") != fingerprint):
            return None
        rs = row["Rs"]
        if not isinstance(rs, list) or len(rs) > 256:
            return None
        ranges, last = [], 0
        for r in rs:
            if not isinstance(r, dict) or set(r) != {"Pos","Size"}:
                return None
            pos, length = r["Pos"], r["Size"]
            if (type(pos) is not int or type(length) is not int
                    or pos < last or length <= 0 or pos+length > size):
                return None
            last = pos+length
            if ranges and ranges[-1][0]+ranges[-1][1] == pos:
                ranges[-1][1] += length
            else:
                ranges.append([pos,length])
        full = []
        for pos, length in ranges:
            first = (pos+BLOCK-1)//BLOCK
            end = (pos+length)//BLOCK
            if pos+length == size and size % BLOCK:
                end += 1
            if first < end:
                full.append([first,end])
        return {"ranges": ranges, "covered_bytes": sum(n for _,n in ranges),
                "full_block_runs": full}
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return None


HEADER = re.compile(r"entries-in-buffer/entries-written:\s*(\d+)\s*/\s*(\d+)")
TRACE = re.compile(r"-(\d+)\s+\[\d+\]\s+\S+\s+(\d+)\.(\d{1,9}):\s+block_bio_queue:\s+(\d+,\d+)\s+(\S+)\s+(\d+)\s+\+\s+(\d+)\s+\[")


def trace_reads(raw, device, pid, size, start_ns, end_ns):
    """Reject lost/unknown events or geometry. No PID/comm is exported."""
    header = HEADER.search(raw)
    if not header or int(header[1]) > int(header[2]):
        raise ValueError("TRACE_LOSS")
    if int(header[1]) < int(header[2]):
        raise ValueError("TRACE_OVERFLOW")
    if int(header[1]) > MAX_READS:
        raise ValueError("TRACE_LIMIT")
    events, last = [], start_ns-1000
    count = 0
    for line in raw.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = TRACE.search(line)
        if not m or int(m[1]) != pid or m[4] != device.replace(":", ","):
            raise ValueError("TRACE_IDENTITY")
        count += 1
        ns = int(m[2])*10**9+int(m[3].ljust(9,"0"))
        if not last <= ns <= end_ns+1000:
            raise ValueError("TRACE_CLOCK")
        last = ns
        if not m[5].startswith("R"):
            continue
        off, length = int(m[6])*512, int(m[7])*512
        if length <= 0 or off+length > size:
            raise ValueError("TRACE_GEOMETRY")
        events.append({"mono_ns": ns, "offset_bytes": off, "length_bytes": length,
                       "first_block": off//BLOCK, "last_block": (off+length-1)//BLOCK})
    if count != int(header[1]):
        raise ValueError("TRACE_COUNT")
    return events


class TraceCleanupError(RuntimeError):
    pass


class TraceWindow:
    """Only our newly created tracefs instance; never global trace settings."""
    def __init__(self, device, pid, size, *, roots=(Path("/sys/kernel/tracing"),
                 Path("/sys/kernel/debug/tracing")), clock=time.monotonic_ns):
        self.path = None
        self.device, self.pid, self.size, self.clock = device, pid, size, clock
        major, minor = map(int, device.split(":"))
        if not (0 <= major < 4096 and 0 <= minor < 2**20 and pid > 1):
            raise ValueError("TRACE_DEVICE")
        root = next(r/"instances" for r in roots if (r/"instances").is_dir())
        path = root/("mqe-o12-"+uuid.uuid4().hex)
        path.mkdir()
        self.path = path
        try:
            self.write("tracing_on", "0")
            if bounded(path/"events/enable", 32).strip() != "0":
                raise ValueError("TRACE_SHARED")
            self.write("buffer_size_kb", "16")
            if bounded(path/"buffer_size_kb", 64).strip() != "16":
                raise ValueError("TRACE_BUFFER")
            self.write("trace_clock", "mono")
            if "[mono]" not in bounded(path/"trace_clock", 1024):
                raise ValueError("TRACE_CLOCK")
            event = "events/block/block_bio_queue/"
            self.write(event+"filter", f"dev == {(major<<20)|minor} && common_pid == {pid}")
            actual = bounded(path/(event+"filter"), 1024)
            expected = f"dev == {(major<<20)|minor} && common_pid == {pid}"
            if re.sub(r"[()\s]", "", actual) != re.sub(r"[()\s]", "", expected):
                raise ValueError("TRACE_FILTER")
            self.write(event+"enable", "1")
            self.write("trace", "\n")
            self.start = clock()
            self.write("tracing_on", "1")
        except BaseException:
            self.close()
            raise

    def write(self, name, value):
        (self.path/name).write_text(value)

    def take(self):
        self.write("tracing_on", "0")
        end = self.end = self.clock()
        self.raw = bounded(self.path/"trace", MAX_TRACE)
        return trace_reads(self.raw, self.device, self.pid, self.size, self.start, end)

    def close(self):
        if self.path is None:
            return
        path, self.path = self.path, None
        try:
            try:
                (path/"tracing_on").write_text("0")
            finally:
                # tracefs instances are removed with rmdir, never recursive deletion.
                path.rmdir()
        except OSError as exc:
            raise TraceCleanupError("TRACE_CLEANUP") from exc


def process_stamp(pid):
    return (Path("/proc")/str(pid)/"stat").read_text().rsplit(")",1)[1].split()[19]


def socket_inodes(pid):
    result = set()
    for i, p in enumerate((Path("/proc")/str(pid)/"fd").iterdir()):
        if i >= 4096:
            raise ValueError("FD_LIMIT")
        try:
            m = re.fullmatch(r"socket:\[(\d+)\]", os.readlink(p))
            if m:
                result.add(int(m[1]))
        except FileNotFoundError:
            continue
    return result


def parse_ss(raw, pid, inodes):
    """Key by kernel socket inode+cookie; omit shared or unknown counters."""
    result = {}
    rows = re.split(r"\n(?=\S)", raw.strip())
    for row in rows:
        owners = {int(x) for x in re.findall(r"\bpid=(\d+)", row)}
        if owners != {pid}:
            continue
        inode = re.search(r"\bino:(\d+)\b", row)
        cookie = re.search(r"\bsk:([0-9a-fA-F]+)\b", row)
        rx = re.search(r"\bbytes_received:(\d+)\b", row)
        tx = re.search(r"\bbytes_sent:(\d+)\b", row)
        if not all((inode,cookie,rx,tx)) or int(inode[1]) not in inodes:
            continue
        key = (int(inode[1]),cookie[1])
        if key in result:
            raise ValueError("SS_DUPLICATE")
        result[key] = (int(rx[1]),int(tx[1]))
    return result


def ss_output():
    # Bound output as it is read, not after buffering arbitrary netlink output.
    with subprocess.Popen(["ss","-tinpeH"], stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as process:
        try:
            deadline = time.monotonic()+1
            result = bytearray()
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                while True:
                    remaining = deadline-time.monotonic()
                    if remaining <= 0 or not selector.select(remaining):
                        raise TimeoutError("SS_TIMEOUT")
                    chunk = os.read(process.stdout.fileno(), min(65536, MAX_SS+1-len(result)))
                    if not chunk:
                        break
                    result.extend(chunk)
                    if len(result) > MAX_SS:
                        raise ValueError("SS_LIMIT")
            if process.wait(timeout=max(.001,deadline-time.monotonic())) != 0:
                raise ValueError("SS_FAILED")
            return result.decode("utf-8")
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()


def tcp_snapshot(pid, start, group):
    from . import gaming
    def valid():
        proc = Path("/proc")/str(pid)
        with (proc/"cmdline").open("rb") as stream:
            argv0 = stream.read(4096).split(b"\0",1)[0]
        return (Path(os.fsdecode(argv0)).name == "rclone" and process_stamp(pid) == start
                and gaming.pid_in_group(pid, group))
    if not valid():
        return None
    before = socket_inodes(pid)
    # No invocation via shell or enabling RC. Read-only netlink diagnostic.
    raw = ss_output()
    if not valid():
        return None
    after = socket_inodes(pid)
    if not valid():
        return None
    return parse_ss(raw, pid, before & after)


def tcp_delta(before, after):
    if before is None or after is None:
        return None
    common = before.keys() & after.keys()
    good = [k for k in common if all(b >= a for a,b in zip(before[k],after[k]))]
    if not good:
        return None
    return {"received_bytes": sum(after[k][0]-before[k][0] for k in good),
            "sent_bytes": sum(after[k][1]-before[k][1] for k in good),
            "matched_sockets": len(good), "unmatched_sockets": len(before.keys() | after.keys())-len(good)}


class Collector:
    """Diagnostics are independently best effort. No exceptions escape tick/close."""
    def __init__(self, recorder, reference, cache, tcp, proof, *, clock=time.monotonic_ns, raw_sink=None, tail_proof=None):
        self.raw_sink = raw_sink
        self.tail_proof = tail_proof
        self.failure_reason = None
        self.rec, self.cache, self.tcp, self.proof, self.clock = recorder, cache, tcp, proof, clock
        self.window = None
        self.window_identity = None
        self.previous = None
        self.previous_ns = None
        self.last = -INTERVAL_NS
        self.was_running = False
        self.trace_disabled = False
        self.vfs_ranges = 0
        self.result = {"reference_link_bps": reference, "samples": [], "foreground_context_reads": [], "trace_windows": [],
                       "discarded_trace_windows": 0, "trace_unavailable": False,
                       "trace_cleanup_failed": False, "sample_limit_reached": False,
                       "vfs_range_limit_reached": False}
        recorder.report["producer"] = "R01-O12-B2"
        recorder.report["observations"] = self.result

    def attempt(self, fn):
        try:
            return fn()
        except Exception:
            return None

    def close_window(self):
        if self.window is not None:
            try:
                self.window.close()
            except Exception:
                self.result["trace_cleanup_failed"] = True
                self.trace_disabled = True
            self.window = None
            self.window_identity = None

    def omit_tail(self):
        # No end-of-window identity proof after leaving RUNNING. Retain the
        # omission explicitly, but distinguish lifecycle closure from loss.
        if self.window:
            self.result["discarded_trace_windows"] += 1
            self.result["unverified_tail_windows"] = self.result.get("unverified_tail_windows", 0)+1
        self.close_window()

    def tick(self, running=False, *, force=False):
        try:
            now = self.clock()
            if not running and self.window:
                self.omit_tail()
            entering = running and not self.was_running
            self.was_running = running
            if not force and not entering and now-self.last < INTERVAL_NS:
                return
            self.last = now
            if len(self.result["samples"]) >= MAX_SAMPLES:
                self.result["sample_limit_reached"] = True
                if self.window:
                    self.result["discarded_trace_windows"] += 1
                self.close_window()
                return
            identity = self.attempt(self.proof) if running else None
            if self.window:
                try:
                    if identity != self.window_identity:
                        if identity is None and self.tail_proof and self.attempt(
                                lambda: self.tail_proof(self.window_identity)) is True:
                            raise ValueError("TRACE_EXIT_TAIL")
                        raise ValueError("TRACE_IDENTITY")
                    reads = self.window.take()
                    after = self.attempt(self.proof)
                    if after != identity:
                        if after is None and self.tail_proof and self.attempt(
                                lambda: self.tail_proof(self.window_identity)) is True:
                            raise ValueError("TRACE_EXIT_TAIL")
                        raise ValueError("TRACE_IDENTITY")
                    target = self.result["foreground_context_reads"]
                    if len(target)+len(reads) > MAX_READS:
                        self.result["sample_limit_reached"] = True
                        raise ValueError("TRACE_LIMIT")
                    for row in reads:
                        row["t_ns"] = max(0,row.pop("mono_ns")-self.rec.origin)
                    if self.raw_sink is not None and not self.raw_sink(
                            self.window.raw, self.window.start, self.window.end):
                        self.result["sample_limit_reached"] = True
                        self.trace_disabled = True
                    target.extend(reads)
                    self.result["trace_windows"].append({
                        "start_ns": max(0,self.window.start-self.rec.origin),
                        "end_ns": max(0,self.window.end-self.rec.origin),
                        "reads": len(reads)})
                except Exception as exc:
                    self.result["discarded_trace_windows"] += 1
                    if str(exc) == "TRACE_EXIT_TAIL":
                        self.result["unverified_tail_windows"] = self.result.get("unverified_tail_windows", 0)+1
                        identity = None
                    else:
                        self.failure_reason = self.failure_reason or {
                            "TRACE_OVERFLOW": "TRACE_OVERFLOW",
                            "TRACE_IDENTITY": "IDENTITY_MISMATCH",
                            "TRACE_LIMIT": "CAPTURE_LIMIT",
                        }.get(str(exc), "OTHER")
                finally:
                    self.close_window()
            current = self.attempt(self.tcp)
            sampled_ns = self.clock()
            delta = tcp_delta(self.previous, current)
            if delta is not None:
                delta["interval_ns"] = sampled_ns-self.previous_ns
            self.previous, self.previous_ns = current, sampled_ns
            vfs = self.attempt(self.cache)
            if vfs is not None:
                count = len(vfs["ranges"])
                if self.vfs_ranges+count > MAX_VFS_RANGES:
                    self.result["vfs_range_limit_reached"] = True
                    vfs = None
                else:
                    self.vfs_ranges += count
            self.result["samples"].append({"t_ns": max(0,now-self.rec.origin),
                  "running_at_sample": running,
                  "tcp_sample_ns": max(0,sampled_ns-self.rec.origin),
                  "vfs_sample_ns": max(0,self.clock()-self.rec.origin),
                  "vfs": vfs, "tcp_delta": delta})
            if running and identity and not self.trace_disabled and not self.result["sample_limit_reached"]:
                try:
                    device,pid,_,_ = identity
                    self.window = TraceWindow(device,pid,self.rec.report["identity"]["image_bytes"],clock=self.clock)
                    self.window_identity = identity
                except Exception as exc:
                    self.result["trace_unavailable"] = True
                    if isinstance(exc, TraceCleanupError):
                        self.result["trace_cleanup_failed"] = True
                    self.trace_disabled = True
        except Exception:
            self.rec.failed = True
            self.close_window()

    def close(self):
        self.omit_tail()
