#!/usr/bin/env python3
"""Explicit Ubuntu-only remote verity/preload experiment; no backend activation."""
import argparse
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import time
import uuid

from lib import native_port_manifest as native
from lib import gaming_squashfs_manifest as sq
from lib import gaming_squashfs_verity as dv
from lib import gaming_squashfs_adaptive as adaptive
from lib.gaming_native_attach import records


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def backing(number):
    native.require(re.fullmatch(r"[0-9]+:[0-9]+", number), "SQUASHFS_DM_DEVICE")
    return (Path("/sys/dev/block")/number/"loop/backing_file").read_text().rstrip("\n")


def readonly(number):
    return (Path("/sys/dev/block")/number/"ro").read_text().strip() == "1"


def mount_rows():
    return records(Path("/proc/self/mountinfo").read_text())


def remote_check(root, image):
    rows = mount_rows()
    matches = [(a, b) for a, b in rows if a[4] == str(root)]
    native.require(len(matches) == 1, "SQUASHFS_REMOTE_MOUNT")
    a, b = matches[0]
    native.require(b[0] == "fuse.rclone" and "ro" in a[5].split(","),
                   "SQUASHFS_REMOTE_READONLY")
    native.require(not any(r[4] != str(root) and r[4].startswith(str(root)+"/")
                          and (str(image) == r[4] or str(image).startswith(r[4]+"/"))
                          for r, _ in rows), "SQUASHFS_REMOTE_NESTED")
    return a[0], a[2], b[1]


def absent(record):
    """Lab proof only: this CLI and its devices share the host mount namespace."""
    work = record["work"]
    if os.path.lexists("/dev/mapper/"+record["mapper"]):
        return False
    if any(a[4] == work or a[4].startswith(work+"/") for a, _ in mount_rows()):
        return False
    for path in Path("/sys/block").glob("dm-*/dm/name"):
        try:
            if path.read_text().strip() == record["mapper"]:
                return False
        except FileNotFoundError:
            continue
    for path in Path("/sys/block").glob("loop*/loop/backing_file"):
        try:
            if path.read_text().rstrip("\n") in (record["image"], work+"/hash.verity"):
                return False
        except FileNotFoundError:
            continue
    return True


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
    public = Path(args.public).read_bytes()
    port = native.authenticate(Path(args.native_manifest).read_bytes(), public)
    raw = Path(args.descriptor).read_bytes()
    body = sq.authenticate(raw, port, public)
    native.require(body["schema"] == sq.VERITY_SCHEMA, "SQUASHFS_VERITY_REQUIRED")
    native.require(args.target in body["profiles"], "SQUASHFS_TARGET")
    config = body["profiles"][args.target]
    native.require(args.phase != "adaptive" or
                   (config["adaptive"] and config["background_bytes_s"] > 0),
                   "SQUASHFS_ADAPTIVE_NOT_SIGNED")
    v, size = body["verity"], body["image"]["bytes"]
    root = Path(args.remote_root).resolve(strict=True)
    image = root/body["image"]["path"]
    native.require(image.resolve(strict=True) == image and image.stat().st_size == size
                   and stat.S_ISREG(image.stat().st_mode), "SQUASHFS_REMOTE_IMAGE")
    receipt = remote_check(root, image)
    cache = Path(args.cache_root).resolve(strict=True)
    token = uuid.uuid4().hex
    record = adaptive.reservation_record(token, native.sha(raw), size,
        args.budget_mib*sq.MIB, args.reserve_mib*sq.MIB+v["tree_bytes"], str(image))
    with adaptive.reservation(cache, record, free=lambda: shutil.disk_usage(cache).free,
                              absent=absent):
        experiment(args, v, size, config, root, image, receipt, cache, record)
    print("RESERVATION_RELEASED=PASS", flush=True)


def experiment(args, v, size, config, root, image, receipt, cache, record):
    name = record["mapper"]
    device = Path("/dev/mapper")/name
    # Stage only the small authenticated hash tree, never the data image.
    work = Path(record["work"])
    work.mkdir(mode=0o700)
    tree = work/"hash.verity"
    mounted = opened = False
    hash_loop = None
    print(f"LAB_WORK={work} MAPPER={name}", flush=True)
    cancelled = False
    def stop(*_):
        nonlocal cancelled
        cancelled = True
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        # Bounded copy even if supplied file grows, no special file/symlink.
        fd = os.open(args.tree, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as src, tree.open("xb") as dst:
            native.require(stat.S_ISREG(os.fstat(src.fileno()).st_mode), "SQUASHFS_TREE_TYPE")
            payload = src.read(v["tree_bytes"]+1)
            native.require(len(payload) == v["tree_bytes"], "SQUASHFS_TREE_SIZE")
            dst.write(payload)
        del payload
        dv.tree_check(tree, v)
        if cancelled:
            raise InterruptedError("CANCELLED")
        hash_loop = run("losetup", "--find", "--show", "--read-only", str(tree))
        native.require(re.fullmatch(r"/dev/loop[0-9]+", hash_loop), "SQUASHFS_HASH_LOOP")
        info = os.stat(hash_loop)
        hash_number = f"{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}"
        native.require(stat.S_ISBLK(info.st_mode) and readonly(hash_number)
                       and backing(hash_number) == str(tree), "SQUASHFS_HASH_LOOP")
        subprocess.run(["veritysetup", *dv.options(v), "open", str(image), name,
                        hash_loop, v["root_hash"]], check=True)
        opened = True
        table = run("dmsetup", "table", "--showkeys", name)
        dv.table_check(table, v, image, tree, backing, readonly)
        info = device.stat()
        number = f"{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}"
        native.require(stat.S_ISBLK(info.st_mode) and readonly(number), "SQUASHFS_DM_READONLY")
        mount = work/"mount"
        mount.mkdir()
        subprocess.run(["mount", "-t", "squashfs", "-o", "ro,nosuid,nodev,noexec",
                        str(device), str(mount)], check=True)
        mounted = True
        rows = [(a,b) for a,b in mount_rows() if a[4] == str(mount)]
        native.require(len(rows) == 1 and rows[0][0][2] == number and rows[0][0][3] == "/"
                       and {"ro","nosuid","nodev","noexec"} <= set(rows[0][0][5].split(","))
                       and rows[0][1][0] == "squashfs", "SQUASHFS_MOUNT_PROOF")
        print("VERIFIED_SQUASHFS_MOUNT=PASS", flush=True)
        before = time.monotonic()
        initial, remaining = dv.plan(size, config)
        def guard():
            native.require(remote_check(root, image) == receipt, "SQUASHFS_REMOTE_CHANGED")
            native.require(shutil.disk_usage(cache).free >= args.reserve_mib*sq.MIB,
                           "SQUASHFS_SPACE_LOW")
        def progress(n, base=0):
            print(f"VERIFIED_BYTES={base+n} IMAGE_BYTES={size} ELAPSED={time.monotonic()-before:.2f}", flush=True)
        fd = os.open(device, os.O_RDONLY)
        try:
            read = lambda off, count: os.pread(fd, count, off)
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
        finally:
            os.close(fd)
    finally:
        # No lazy unmount, forced removal, or touching other mappings.
        # On failure preserve work directory and mapping for operator recovery.
        if mounted:
            subprocess.run(["umount", str(work/"mount")], check=True)
        if opened:
            subprocess.run(["veritysetup", "close", name], check=True)
        native.require(not device.exists(), "SQUASHFS_MAPPER_RESIDUAL")
        if hash_loop is not None:
            native.require(backing(hash_number) == str(tree) and readonly(hash_number),
                           "SQUASHFS_HASH_LOOP_CHANGED")
            subprocess.run(["losetup", "--detach", hash_loop], check=True)
        shutil.rmtree(work)
        print("LAB_CLEANUP=PASS", flush=True)


if __name__ == "__main__":
    main()
