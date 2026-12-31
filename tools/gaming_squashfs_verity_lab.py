#!/usr/bin/env python3
"""Explicit Ubuntu-only remote verity/preload experiment; no backend activation."""
import argparse
import os
from pathlib import Path
import signal
import time

from lib import native_port_manifest as native
from lib import gaming_squashfs_manifest as sq
from lib import gaming_squashfs_verity as dv
from lib import gaming_squashfs_adaptive as adaptive
from lib.gaming_squashfs_volume import admitted, volume


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("descriptor", "native-manifest", "public", "tree", "remote-root", "cache-root"):
        p.add_argument("--"+name, required=True)
    p.add_argument("--target", default="Amlogic-ng.arm")
    p.add_argument("--phase", choices=("preload", "full", "adaptive"), default="preload")
    p.add_argument("--budget-mib", type=int, default=6144)
    p.add_argument("--reserve-mib", type=int, default=4096)
    p.add_argument("--lab-activity-file", type=Path,
                   help="Explicit Ubuntu simulation: IDLE, MEDIA or FOREGROUND")
    p.add_argument("--background-blocks", type=int, default=0,
                   help="Bound adaptive lab window; zero means all remaining blocks")
    args = p.parse_args()
    native.require(0 <= args.background_blocks <= 16384, "SQUASHFS_WINDOW")
    native.require(args.phase != "adaptive" or args.lab_activity_file is not None,
                   "SQUASHFS_LAB_ACTIVITY_REQUIRED")
    native.require(os.geteuid() == 0, "SQUASHFS_LAB_ROOT_REQUIRED")
    with admitted(Path(args.descriptor).read_bytes(), Path(args.native_manifest).read_bytes(),
                  Path(args.public).read_bytes(), args.target, args.remote_root, args.cache_root,
                  budget=args.budget_mib*sq.MIB, floor=args.reserve_mib*sq.MIB) as selected:
        config = selected.profile
        native.require(args.phase != "adaptive" or
                       (config["adaptive"] and config["background_bytes_s"] > 0),
                       "SQUASHFS_ADAPTIVE_NOT_SIGNED")
        experiment(args, selected.body["verity"], selected.body["image"]["bytes"],
                   config, selected.root, selected.image, selected.receipt,
                   selected.cache, selected.record)
    print("RESERVATION_RELEASED=PASS", flush=True)


def experiment(args, v, size, config, root, image, receipt, cache, record):
    print(f"LAB_WORK={record['work']} MAPPER={record['mapper']}", flush=True)
    cancelled = False
    def stop(*_):
        nonlocal cancelled
        cancelled = True
    previous = {sig: signal.signal(sig, stop) for sig in (signal.SIGTERM, signal.SIGINT)}
    try:
        with volume(v, root, image, receipt, cache, record, args.tree,
                    floor=args.reserve_mib*sq.MIB, cancelled=lambda: cancelled) as leased:
            print("VERIFIED_SQUASHFS_MOUNT=PASS", flush=True)
            before = time.monotonic()
            initial, remaining = dv.plan(size, config)
            guard = leased.guard
            read = leased.read
            def progress(n, base=0):
                print(f"VERIFIED_BYTES={base+n} IMAGE_BYTES={size} ELAPSED={time.monotonic()-before:.2f}", flush=True)
            done, complete = dv.prefetch(size, initial, read, cancelled=lambda: cancelled,
                                         guard=guard, progress=progress)
            native.require(complete, "SQUASHFS_CANCELLED")
            print("PRELOAD_READY=PASS", flush=True)
            if args.phase == "adaptive":
                selected = remaining[:args.background_blocks] if args.background_blocks else remaining
                cpu = adaptive.CpuPressure()
                def observe():
                    try:
                        activity = args.lab_activity_file.read_text().strip()
                    except OSError:
                        activity = ""
                    busy, waiting = cpu.sample()
                    return dict(media_idle=activity in ("IDLE", "FOREGROUND"),
                                foreground_busy=activity != "IDLE", cpu=busy, iowait=waiting,
                                adaptive=config["adaptive"])
                more, complete = adaptive.background(size, selected, read,
                    cap=config["background_bytes_s"], observe=observe,
                    cancelled=lambda: cancelled, guard=guard,
                    progress=lambda n: progress(n, done),
                    on_state=lambda rate, reason: print(
                        f"BACKGROUND_STATE={reason} RATE_BYTES_S={rate}", flush=True))
                native.require(complete, "SQUASHFS_BACKGROUND_INTERRUPTED")
                print(f"BACKGROUND_WINDOW=PASS VERIFIED_BYTES={done+more}", flush=True)
                if done+more == size:
                    print("FULL_VERIFIED=PASS", flush=True)
            if args.phase == "full":
                native.require(not remaining or config["background_bytes_s"] > 0, "SQUASHFS_BACKGROUND_DISABLED")
                more, complete = dv.prefetch(size, remaining, read,
                    rate=config["background_bytes_s"], cancelled=lambda: cancelled,
                    guard=guard, progress=lambda n: progress(n, done))
                native.require(complete and done+more == size, "SQUASHFS_INCOMPLETE")
                print("FULL_VERIFIED=PASS", flush=True)
        print("LAB_CLEANUP=PASS", flush=True)
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


if __name__ == "__main__":
    main()
