"""Measure the producer's existing Chocolate Doom demo on isolated crypt/VFS."""
import argparse
from contextlib import contextmanager, nullcontext
from dataclasses import asdict
import hashlib
from http.server import ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import re
import subprocess
from threading import Event, Thread
from time import monotonic, process_time, sleep, time

import trio

from gaming_vfs_range_lab import Origin, metrics
from lib import backend_owner, gaming, quiesce
from lib.gaming_projection import Projection, ProjectionIOError, run_projected
from lib.gaming_range_backend import DaemonRangeAdapter, read_only_gaming
from lib.gaming_ranges import RangeSessions, RangeWork, VERSION

PORTS_COMMIT = "539b4b3363fab1d7bda4df17ee27d7b11efea5c8"
SHIM_SHA256 = "c1e613d4b6083bf15b5b1eb1f5d5966e3161c0ad59b2160c53bb619d83693353"
PROFILES = {
    "A": ("off", "1Mi", "256Ki", "1Mi", None),
    "B": ("full", "1Mi", "256Ki", "1Mi", "256Ki"),
    "C": ("full", "2Mi", "1Mi", "4Mi", "1Mi"),
    "D": ("full", "2Mi", "2Mi", "8Mi", "4Mi"),
    "C09-256": ("full", "256Ki", "256Ki", "256Ki", "0"),
    "C09-512": ("full", "256Ki", "512Ki", "1Mi", "0"),
}
READ = re.compile(r"^MQ_WAD_READ (-?\d+) (\d+) (\d+) (OK|EIO)$", re.M)
TIME = re.compile(r"timed (\d+) gametics in (\d+) realtics")


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def producer_inputs(repo, lab):
    def metadata(name):
        return json.loads(subprocess.check_output(
            ["git", "-C", str(repo), "show", f"{PORTS_COMMIT}:evidence/r01-p2/{name}.json"]))
    evidence, pins, bindings = (metadata(name) for name in ("results", "production-pins", "catalog-binding.draft"))
    preview = lab / evidence["preview"]
    index = preview / "SHA256SUMS"
    assert sha(index) == preview.name.removeprefix("gamingcloud-")
    host = lab / "r01-p2/host-final/chocolate-doom"
    shim = lab / evidence["local_host_io"]["workspace"] / "faults.so"
    assert sha(host) == evidence["local_host_io"]["engine_sha256"] and sha(shim) == SHIM_SHA256
    descriptors = []
    code = {}
    for arch in ("ng", "ne"):
        binding = bindings["games"]["chocolate-doom"]["producer"]["manifests"][arch]
        manifest = preview / "GitHub" / binding["path"]
        assert manifest.stat().st_size == binding["bytes"] and sha(manifest) == binding["sha256"]
        declared = json.loads(manifest.read_bytes())
        assert (declared["architecture"], declared["version"], declared["id"]) == (arch, "3.1.1", "chocolate-doom")
        asset, = [item for item in declared["gamingcloud"]["files"] if item["strategy"] == "REMOTE_READ"]
        descriptors.append({**asset, "kind": "port_data"})
        binary = preview / f"OneDrive/ports/chocolate-doom/3.1.1/{arch}/bin/chocolate-doom"
        archive = evidence["targets"][arch]["archive"]
        package = lab / pins["production_runs"]["cached"] / arch / archive["name"]
        assert sha(binary) == evidence["targets"][arch]["elf_sha256"]
        assert package.stat().st_size == archive["bytes"] and sha(package) == archive["sha256"]
        code[arch] = {"binary": sha(binary), "zip": archive["sha256"], "manifest": binding["sha256"]}
    assert descriptors[0] == descriptors[1]
    descriptor = descriptors[0]
    wad = preview / "OneDrive" / descriptor["path"]
    assert sha(wad) == descriptor["sha256"] == evidence["remote_assets"]["sha256"]
    assert wad.stat().st_size == descriptor["bytes"] == evidence["remote_assets"]["bytes"]
    return host, shim, wad, descriptor, code


class BenchmarkSelection:
    """Projection fixture populated only from the pinned producer manifest."""
    def __init__(self, descriptor):
        self.descriptor = descriptor

    def verified_selection(self, system, game_id, *, expected_generation):
        assert (system, game_id, expected_generation) == ("ports", "chocolate-doom", self.descriptor["sha256"])
        return dict(primary="wad", bios=[]), {"wad": self.descriptor}


@contextmanager
def sandbox(area, rclone, wad, descriptor, delay):
    area.mkdir(mode=0o700, parents=True, exist_ok=True)
    env = {"HOME": str(area), "PATH": "/usr/bin:/bin", "LANG": "C"}
    config = area / "lab.conf"
    config.touch(mode=0o600)
    prefix = [str(rclone), "--config", str(config), "--log-level", "ERROR"]
    key = subprocess.check_output([*prefix, "obscure", "-"], input=b"c08-ghi-loopback-only\n", env=env).decode().strip()
    cipher = area / "cipher"

    def crypt(remote):
        return (f"[gaming_crypt]\ntype=crypt\nremote={remote}\nfilename_encryption=off\n"
                f"directory_name_encryption=false\npassword={key}\n")

    config.write_text(crypt(cipher))
    subprocess.run([*prefix, "copyto", str(wad), "gaming_crypt:" + descriptor["path"]], env=env, check=True)
    origin = Origin(cipher, (descriptor["path"],), latency_ms=delay)
    with ThreadingHTTPServer(("127.0.0.1", 0), origin.handler()) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        config.write_text(crypt("origin:") + f"[origin]\ntype=http\nurl=http://127.0.0.1:{server.server_port}/\n")
        try:
            yield prefix, env, origin
        finally:
            server.shutdown()


def profile_flags(profile):
    mode, buffer, chunk, limit, ahead = PROFILES[profile]
    return ["--vfs-cache-mode", mode, "--buffer-size", buffer, "--vfs-read-chunk-size", chunk,
            "--vfs-read-chunk-size-limit", limit, "--vfs-read-chunk-streams", "0",
            *(["--vfs-read-ahead", ahead] if ahead else [])]


@contextmanager
def mount_backend(case, prefix, env, profile, *, direct=True, handle_caching=None):
    mount, cache = case / "fuse", case / "cache"
    for path in (mount, cache):
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    flags = [*profile_flags(profile), "--read-only", "--vfs-cache-max-size", "96Mi",
             "--vfs-cache-min-free-space", "64Mi", "--poll-interval", "0", "--timeout", "3s",
             "--low-level-retries", "1", "--retries", "1", *(["--direct-io"] if direct else [])]
    if handle_caching is not None:
        flags.extend(("--vfs-handle-caching", handle_caching))
    with (case / "rclone.log").open("ab") as log, subprocess.Popen(
            [*prefix, "mount", "gaming_crypt:", str(mount), "--cache-dir", str(cache), *flags],
            stderr=log, env=env) as proc:
        try:
            deadline = monotonic() + 10
            while not read_only_gaming(mount) and proc.poll() is None and monotonic() < deadline:
                sleep(.04)
            if not read_only_gaming(mount):
                raise RuntimeError("experimental FUSE startup failed")
            yield mount, cache, proc
        finally:
            # The consumer and its projection have already been reaped. Ask
            # this dedicated, read-only rclone to unmount itself first.
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=10)
            if mount.is_mount():
                subprocess.run(["fusermount3", "-u", str(mount)], check=True, timeout=5)



def percentile(values, percentile):
    return round(sorted(values)[math.ceil(len(values) * percentile / 100) - 1], 3) if values else None


def smaps(pid):
    try:
        lines = Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines()
        return {key.rstrip(":").lower(): int(value) for key, value, *_ in (line.split() for line in lines[1:])
                if key in ("Rss:", "Pss:")}
    except (OSError, ValueError):
        return {}


def run_doom(case, host, shim, wad, *, projection=None, mount=None, timeout=130, engine_prefix=(),
             startup_probe=False):
    case.mkdir(mode=0o700)
    for name in ("saves", "config", "tmp", "data"):
        (case / name).mkdir(mode=0o700)
    config = case / "config/chocolate-doom.cfg"
    config.write_text("use_vsync 0\nforce_software_renderer 1\nsmooth_pixel_scaling 0\nstartup_delay 0\n")
    env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "SDL_VIDEODRIVER": "dummy", "SDL_AUDIODRIVER": "dummy",
           "XDG_DATA_HOME": str(case / "data"), "XDG_CONFIG_HOME": str(case / "config"),
           "TMPDIR": str(case / "tmp")}
    if shim is not None:
        env.update(LD_PRELOAD=str(shim), MQ_TEST_WAD=str(wad))
    trace = case / "io.log"
    command = ["/usr/bin/strace", "--kill-on-exit", "-ttt", "-T", "-yy", "-qq", "-e",
               "trace=openat,read,lseek,pread64", "-P", str(wad), "-o", str(trace),
               *engine_prefix, str(host), "-iwad", str(wad), "-window", "-width", "640", "-height", "480",
               "-config", str(case / "config/default.cfg"), "-extraconfig", str(config),
               "-savedir", str(case / "saves"), "-noautoload", "-nosound", "-nodraw", "-timedemo", "demo1"]
    if startup_probe:
        # Keep the game's regular stdio tracing separate from the matrix.
        # ST_Init is the last init marker before the benchmark game loop.
        output_log = case / "engine-stdout.log"
        output_log.touch(mode=0o600)
        target_index = command.index(str(host))
        command[command.index("trace=openat,read,lseek,pread64")] += ",write"
        command[target_index:target_index] = ["-P", str(output_log), "/usr/bin/stdbuf", "-oL"]
        command = ["/bin/sh", "-c", 'exec "$@" > "$0"', str(output_log), *command]
    epoch = time()
    started = monotonic()
    try:
        if projection is None:
            result = subprocess.run(command, env=env, cwd=case / "data", capture_output=True, timeout=timeout)
        else:
            result = trio.run(lambda: run_projected(projection, mount, command, env=env, cwd=case / "data",
                                                    timeout=timeout))
        output, error = result.stdout.decode(errors="replace"), result.stderr.decode(errors="replace")
        if startup_probe:
            output = output_log.read_text(errors="replace")
        code = result.returncode
    except (ProjectionIOError, subprocess.TimeoutExpired) as exc:
        output, error, code = "", type(exc).__name__, None
    wall = monotonic() - started
    (case / "stdout.log").write_text(output)
    (case / "stderr.log").write_text(error)
    reads = [(int(off), int(size), int(got)) for off, size, got, _ in READ.findall(error)]
    tics = TIME.search(error)
    io = trace.read_text().splitlines() if trace.exists() else []
    timed = [(line, match) for line in io if (match := re.search(r"<([\d.]+)>$", line))]
    latencies = [float(match[1]) * 1000 for line, match in timed if re.search(r" (read|pread64)\(", line)]
    opens = [float(match[1]) * 1000 for line, match in timed if " openat(" in line]
    marker = next((line for line in io if " write(" in line and "ST_Init: Init status bar." in line), None)
    startup = round(float(marker.split()[0]) - epoch, 4) if marker else None
    return {"startup_marker_s": startup, "ok": code == 255 and tics is not None and int(tics[1]) == 2664 and "Freedoom: Phase 2" in output,
            "exit": code, "seconds": round(wall, 4), "tics": int(tics[1]) if tics else None,
            "timedemo_realtics": int(tics[2]) if tics else None, "logical_reads": len(reads),
            "backward_seeks": sum(b[0] < a[0] for a, b in zip(reads, reads[1:])),
            "engine_bytes": sum(item[1] for item in reads), "wad_open_ms": opens,
            "read_ms": {f"p{p}": percentile(latencies, p) for p in (50, 95, 99)},
            "read_syscalls": len(latencies)}


def http_since(origin, before):
    with origin.lock:
        events = origin.events[before:]
    ranges = [(row[4], min(row[5], row[4] + row[2] - 1)) for row in events
              if row[0] == "GET" and row[1] == 206 and row[2]]
    return {"requests": len(events), "range_requests": sum(row[1] == 206 for row in events),
            "metadata": sum(row[0] == "HEAD" or row[3] for row in events),
            "status": {str(code): sum(row[1] == code for row in events) for code in (200, 206, 429, 503)},
            "bytes": sum(row[2] for row in events), "ciphertext_ranges": ranges}


def phase(case, host, shim, descriptor, origin, provider, mode, owner=None, name="cold", *, startup_probe=False):
    directory, cache, proc = provider
    wad = directory / descriptor["path"]
    before = len(origin.events)
    cpu = metrics(proc, cache, origin)["cpu_seconds"]
    fsview, adapter, identity, work = None, None, {}, None
    if mode == "verified":
        view = case / "view"
        view.mkdir(mode=0o700, exist_ok=True)
        work = RangeWork()
        sessions = RangeSessions(directory, read_only_mount=read_only_gaming,
                                 has_reserve=lambda: os.statvfs(cache).f_bavail * os.statvfs(cache).f_frsize >= 64 * 1024**2,
                                 max_resources=1, work=work)
        adapter = DaemonRangeAdapter(sessions, owner=owner, boot="doom-lab")
        identity = dict(boot="doom-lab", session="timedemo-" + name, generation=descriptor["sha256"])
        quiesce.write_state(owner.root, gaming.SESSION, {"boot_id": "doom-lab", "mode": "NORMAL"})
        adapter.prepare(VERSION, BenchmarkSelection(descriptor), **identity, system="ports", game_id="chocolate-doom")
        fsview = Projection(adapter, identity)
        wad = view / fsview.entrypoint
        quiesce.write_state(owner.root, gaming.SESSION, {"boot_id": "doom-lab", "mode": "GAMING"})
    sample, done = {}, Event()

    def memory():
        while not done.is_set():
            process_metrics = [("rclone", smaps(proc.pid)), ("owner", smaps(os.getpid()))]
            roots = set()
            for item in Path("/proc/self/task").glob("*/children"):
                try:
                    roots.update(int(value) for value in item.read_text().split())
                except FileNotFoundError:
                    pass
            for pid in roots:
                try:
                    children = Path(f"/proc/{pid}/task/{pid}/children").read_text().split()
                    for child in children:
                        if Path(f"/proc/{child}/comm").read_text().strip() == "chocolate-doom":
                            process_metrics.append(("chocolate_doom", smaps(child)))
                except (FileNotFoundError, ProcessLookupError):
                    pass
            for name, values in process_metrics:
                history = sample.setdefault(name, {})
                for key, value in values.items():
                    history[key] = max(history.get(key, 0), value)
            done.wait(.12)

    monitor = Thread(target=memory, daemon=True)
    monitor.start()
    try:
        started_cpu = process_time()
        result = run_doom(case / name, host, shim, wad, projection=fsview, mount=view if fsview is not None else None, timeout=80, startup_probe=startup_probe)
    finally:
        done.set()
        monitor.join()
        if adapter is not None:
            assert not view.is_mount() and adapter.release(VERSION, **identity, consumer_exited=True)
    sleep(.15)
    end = metrics(proc, cache, origin)
    result.update(http=http_since(origin, before), rclone_peak_kib=sample.get("rclone", {}), process_peaks_kib=sample, rclone_cpu_s=round(end["cpu_seconds"] - cpu, 3),
                  physical_bytes=end["physical_cache_bytes"], apparent_bytes=end["logical_cache_bytes"])
    if fsview is not None:
        result["projection_reads"], result["projection_io_failures"] = fsview.reads, fsview.failures
        result["range_work"] = asdict(work)
        result["owner_cpu_s"] = round(process_time() - started_cpu, 3)
    return result


def compare(args):
    host, shim, wad, descriptor, artifacts = producer_inputs(args.ports, args.lab)
    args.output.mkdir(mode=0o700, parents=True, exist_ok=True)
    help_text = subprocess.check_output([args.rclone, "mount", "--help"], text=True)
    assert all(flag in help_text for profile in PROFILES for flag in profile_flags(profile) if flag.startswith("--"))
    assert "--direct-io" in help_text
    report = {"artifacts": artifacts, "latency_ms": args.delay, "source_kernel_cache": args.kernel_cache,
              "handle_caching": args.handle_caching, "results": {}}
    if args.baseline:
        report["local"] = run_doom(args.output / "local", host, shim, wad)
    base = args.output / "owner"
    policy = backend_owner.schedule_path(base)
    state = base / "run"
    backend_owner.select(policy, backend_owner.DAEMON, state)
    with sandbox(args.output, args.rclone, wad, descriptor, args.delay) as (prefix, env, origin):
        for profile in args.profiles:
            for mode in args.modes:
                case = args.output / (profile + "-" + mode)
                phases = report["results"][profile + "-" + mode] = {"flags": profile_flags(profile)}
                with mount_backend(case, prefix, env, profile, direct=not args.kernel_cache,
                                   handle_caching=args.handle_caching) as provider, (
                        backend_owner.daemon(policy, state) if mode == "verified" else nullcontext()) as owner:
                    for name in ("cold", "warm"):
                        phases[name] = phase(case, host, shim, descriptor, origin, provider, mode, owner, name, startup_probe=args.startup_probe)
                        if not phases[name]["ok"]:
                            break
                if args.remount and phases.get("warm", {}).get("ok"):
                    with mount_backend(case, prefix, env, profile, direct=not args.kernel_cache,
                                   handle_caching=args.handle_caching) as provider, (
                            backend_owner.daemon(policy, state) if mode == "verified" else nullcontext()) as owner:
                        phases["remount"] = phase(case, host, shim, descriptor, origin, provider, mode, owner, "remount")
                (args.output / "summary.json").write_text(json.dumps(report, indent=2))
    print(json.dumps({key: {phase: (value.get("ok"), value.get("seconds"), value.get("http", {}).get("requests"))
                            for phase, value in data.items() if isinstance(value, dict)}
                      for key, data in report["results"].items()}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("ports", "lab", "rclone", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--delay", type=int, default=60)
    parser.add_argument("--profiles", nargs="+", choices=PROFILES, default=["A", "B", "C", "D"])
    parser.add_argument("--modes", nargs="+", choices=("raw", "verified"), default=["raw"])
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--remount", action="store_true")
    parser.add_argument("--kernel-cache", action="store_true")
    parser.add_argument("--handle-caching")
    parser.add_argument("--startup-probe", action="store_true")
    compare(parser.parse_args())
