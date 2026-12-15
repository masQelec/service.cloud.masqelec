"""Read-only acceptance probe for the C10 fixture on an authorised MASTER."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
from time import monotonic

from lib.gaming_range_backend import CacheProfile, read_only_gaming
from lib.gaming_storage import RCLONE as MEDIA_RCLONE
from lib.rclone_two_mount_plan import GAMING_CONF, GAMING_ROOT
from tools.gaming_c10_probe import EXPECTED, NAME, SIZE

WINDOWS = (
    (0, "abf93d2b14db375796fa8bc51616ee676f6a6ceb2e5c6bb8c49d637890ae78b7"),
    (2816, "043be1549b4e0b6412be51ae0240eacd45132cfa1f6fdbe6843467a974308810"),
    (7680, "0d843e9a892901e35c29247a47187bd93a71af2780b42bfc5e634f5d29866227"),
)


def command(profile, executable, cache, capacity, reserve):
    if executable.resolve() == Path(MEDIA_RCLONE).resolve():
        raise ValueError("The pilot uses a dedicated Gaming rclone")
    if profile == "C09-512":
        options = dict(chunk_bytes=512*1024, chunk_limit_bytes=1024**2, buffer_bytes=256*1024,
                       ahead_bytes=0, handle_cache_seconds=0)
    else:
        options = dict(chunk_bytes=1024**2, chunk_limit_bytes=4*1024**2, buffer_bytes=2*1024**2,
                       ahead_bytes=1024**2)
    result = CacheProfile(cache, capacity, reserve, **options).command(executable, GAMING_ROOT, GAMING_CONF)
    if profile == "C":
        result.append("--direct-io")
    return result


def resources(pid):
    process = Path("/proc") / str(pid)
    args = (process / "cmdline").read_bytes().split(b"\0")
    if os.fsencode(GAMING_ROOT) not in args or b"mount" not in args:
        raise ValueError("Selected process does not own the Gaming slot")
    rss = {}
    for line in (process / "smaps_rollup").read_text().splitlines():
        key, _, value = line.partition(":")
        if key in {"Rss", "Pss"}:
            rss[key.lower() + "_kib"] = int(value.split()[0])
    fields = (process / "stat").read_text().rsplit(")", 1)[1].split()
    rss["cpu_seconds"] = (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")
    rss["mem_available_kib"] = next(int(line.split()[1]) for line in Path("/proc/meminfo").read_text().splitlines()
                                    if line.startswith("MemAvailable:"))
    return rss


def read_probe(phase, pid=None):
    if not read_only_gaming(GAMING_ROOT):
        raise ValueError("Slot 3 is not a read-only Gaming crypt mount")
    before = resources(pid) if pid is not None else None
    directory = os.open(GAMING_ROOT, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        # The C10 profile pins the shared folder as the remote root.
        fd = os.open(NAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            metadata = os.fstat(stream.fileno())
            if (not stat.S_ISREG(metadata.st_mode) or metadata.st_size != SIZE
                    or metadata.st_dev != os.fstat(directory).st_dev):
                raise ValueError("Unexpected Gaming fixture")
            started = monotonic()
            if phase == "sha256":
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
                if digest != EXPECTED:
                    raise ValueError("Gaming SHA-256 mismatch")
                result = {"sha256": digest, "bytes": SIZE}
            else:
                for block, expected in WINDOWS:
                    data = os.pread(stream.fileno(), 4096, block * 4096)
                    if len(data) != 4096 or hashlib.sha256(data).hexdigest() != expected:
                        raise ValueError("Gaming window SHA-256 mismatch")
                result = {"windows": len(WINDOWS), "bytes": len(WINDOWS) * 4096}
    finally:
        os.close(directory)
    if not read_only_gaming(GAMING_ROOT):
        raise ValueError("Gaming mount changed during read")
    result.update(seconds=round(monotonic() - started, 6), read_only_fuse=True)
    if before is not None:
        result.update(resources_before=before, resources_after=resources(pid))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="action", required=True)
    plan = modes.add_parser("command")
    plan.add_argument("--profile", choices=("C09-512", "C"), default="C09-512")
    plan.add_argument("--executable", type=Path, required=True)
    plan.add_argument("--cache", type=Path, required=True)
    plan.add_argument("--capacity-bytes", type=int, required=True)
    plan.add_argument("--reserve-bytes", type=int, required=True)
    probe = modes.add_parser("probe")
    probe.add_argument("--phase", choices=("partial", "sha256"), default="partial")
    probe.add_argument("--pid", type=int)
    args = parser.parse_args()
    if args.action == "command":
        result = command(args.profile, args.executable, args.cache, args.capacity_bytes, args.reserve_bytes)
    else:
        result = read_probe(args.phase, args.pid)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, StopIteration) as error:
        print(json.dumps({"status": "NOT_CONFIRMED", "reason": type(error).__name__}))
        raise SystemExit(2) from None
