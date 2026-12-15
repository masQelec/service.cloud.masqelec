"""Inject provider loss on the same Freedoom offsets and the real session."""
import argparse
import json
import os
from pathlib import Path
import struct
from time import monotonic

from gaming_doom_vfs_lab import (BenchmarkSelection, mount_backend, producer_inputs, run_doom, sandbox)
from lib import backend_owner, gaming, quiesce
from lib.gaming_projection import Projection
from lib.gaming_range_backend import DaemonRangeAdapter, read_only_gaming
from lib.gaming_ranges import RangeSessions, VERSION


def read_exact(fd, length, offset):
    data = bytearray()
    while len(data) < length:
        chunk = os.pread(fd, length - len(data), offset + len(data))
        if not chunk:
            break
        data.extend(chunk)
    return bytes(data)


def sections(wad):
    with wad.open("rb") as stream:
        signature, lumps, offset = struct.unpack("<4sII", stream.read(12))
        assert signature == b"IWAD"
        return {"header": (0, 12), "directory": (offset, lumps * 16),
                # Twelfth logical read of the accredited producer trace.
                "lump": (23652164, 8776)}


def probe_mount(layout, source, backend, origin, section, ranges):
    mount, _, proc = backend
    path = mount / layout["path"]
    if section == "before-open":
        start = monotonic()
        origin.offline = True
        try:
            path.open("rb").close()
        except OSError as exc:
            code = exc.errno
        else:
            raise AssertionError("Cold mount opened without provider access")
        finally:
            origin.offline = False
        failure = monotonic() - start
        start = monotonic()
        with path.open("rb") as stream:
            assert stream.read(12) == b"IWAD" + read_exact(source, 8, 4)
        return {"error": code, "blocked_s": failure, "recovery_s": monotonic() - start,
                "same_mount": mount.is_mount() and proc.poll() is None}
    offset, length = ranges[section]
    with path.open("rb") as f:
        handle = f.fileno()
        if section == "lump":
            assert read_exact(handle, 12, 0) == read_exact(source, 12, 0)
        origin.offline = True
        try:
            if section == "lump":
                assert read_exact(handle, 12, 0) == read_exact(source, 12, 0)
            start = monotonic()
            try:
                read_exact(handle, length, offset)
            except OSError as exc:
                code = exc.errno
            else:
                raise AssertionError(f"Uncached {section} read unexpectedly succeeded")
            blocked = monotonic() - start
            assert os.fstat(handle).st_size == layout["bytes"]
        finally:
            origin.offline = False
        start = monotonic()
        expected = read_exact(source, length, offset)
        try:
            same_fd = read_exact(handle, length, offset) == expected
        except OSError:
            same_fd = False
        if not same_fd:
            with path.open("rb") as reopened:
                assert read_exact(reopened.fileno(), length, offset) == expected
        return {"error": code, "blocked_s": blocked, "recovery_s": monotonic() - start,
                "same_fd": same_fd, "host_pid": proc.pid,
                "same_mount": mount.is_mount() and proc.poll() is None, "cached_header_read": section == "lump"}


class CutOnLump(Projection):
    def __init__(self, adapter, identity, origin, offset):
        super().__init__(adapter, identity)
        self.origin, self.offset = origin, offset

    async def read(self, inode, offset, count):
        # The WAD header and initial directory are already open when this
        # cold range is reached in the same real timedemo.
        if offset <= self.offset < offset + count:
            self.origin.offline = True
        return await super().read(inode, offset, count)


def consumer_cut(case, descriptor, host, shim, backend, origin, stages):
    mount, _, process = backend
    policy = backend_owner.schedule_path(case)
    state = case / "state"
    if backend_owner.selected(policy) != backend_owner.DAEMON:
        backend_owner.select(policy, backend_owner.DAEMON, state)
    view = case / "projection"
    view.mkdir(mode=0o700, exist_ok=True)
    summary = {}
    with backend_owner.daemon(policy, state) as owner:
        sessions = RangeSessions(mount, read_only_mount=read_only_gaming,
                                 has_reserve=lambda: True, max_resources=1)
        adapter = DaemonRangeAdapter(sessions, owner=owner, boot="doom-lab")
        for stage in stages:
            identity = dict(boot="doom-lab", session=stage, generation=descriptor["sha256"])
            quiesce.write_state(state, gaming.SESSION, {"boot_id": "doom-lab", "mode": "NORMAL"})
            adapter.prepare(VERSION, BenchmarkSelection(descriptor), **identity,
                            system="ports", game_id="chocolate-doom")
            instance = (CutOnLump(adapter, identity, origin, 23652164) if stage == "cut"
                        else Projection(adapter, identity))
            quiesce.write_state(state, gaming.SESSION, {"boot_id": "doom-lab", "mode": "GAMING"})
            start = monotonic()
            try:
                data = run_doom(case / stage, host, shim, view / instance.entrypoint,
                                projection=instance, mount=view, timeout=30)
                if stage == "cut":
                    assert instance.failures and instance.served and not data["ok"]
            finally:
                origin.offline = False
                assert not view.is_mount()
                assert adapter.release(VERSION, **identity, consumer_exited=True)
                quiesce.write_state(state, gaming.SESSION, {"boot_id": "doom-lab", "mode": "NORMAL"})
            summary[stage] = {"ok": data["ok"], "tics": data["tics"], "verified_bytes_before_exit": instance.served,
                              "failed_verified_reads": instance.failures, "elapsed_s": monotonic() - start,
                              "projection_unmounted": not view.is_mount(), "source_pid": process.pid}
    return summary


def run(args):
    host, shim, wad, descriptor, _ = producer_inputs(args.ports, args.lab)
    result = {}
    ranges = sections(wad)
    with sandbox(args.output, args.rclone, wad, descriptor, 60) as (prefix, env, origin), wad.open("rb") as source:
        for section in (() if args.timedemo_only else ("before-open", *ranges)):
            case = args.output / section
            with mount_backend(case, prefix, env, args.profile, handle_caching=args.handle_caching) as backend:
                result[section] = probe_mount(descriptor, source.fileno(), backend, origin, section, ranges)
        case = args.output / "timedemo"
        with mount_backend(case, prefix, env, args.profile, handle_caching=args.handle_caching) as backend:
            result["timedemo"] = consumer_cut(case, descriptor, host, shim, backend, origin, ("cut", "relaunch"))
        if not result["timedemo"]["relaunch"]["ok"]:
            # The failed game has exited and released the lease and projection.
            # Restart only this independent reader, retaining its on-disk cache.
            started = monotonic()
            with mount_backend(case, prefix, env, args.profile, handle_caching=args.handle_caching) as backend:
                recovery = consumer_cut(case, descriptor, host, shim, backend, origin, ("retained-remount",))
            recovery["retained-remount"]["recovery_s"] = monotonic() - started
            result["timedemo"].update(recovery)
            assert result["timedemo"]["retained-remount"]["ok"]
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("ports", "lab", "rclone", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--profile", default="C")
    parser.add_argument("--timedemo-only", action="store_true")
    parser.add_argument("--handle-caching")
    run(parser.parse_args())
