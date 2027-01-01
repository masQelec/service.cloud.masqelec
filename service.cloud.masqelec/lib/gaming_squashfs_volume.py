"""R01-K1: reusable host-side verified SquashFS volume.

Only a trusted caller with an authenticated descriptor and exclusive lease
may enter this context. No IPC, activation, or new systemd service.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import time
import uuid

from . import native_port_manifest as native
from . import gaming_squashfs_verity as dv, gaming_squashfs_manifest as sq
from . import gaming_squashfs_adaptive as adaptive
from .gaming_native_attach import records
from . import quiesce as q


@dataclass(frozen=True)
class Volume:
    mount: Path
    fd: int
    mount_id: str
    guard: object

    def read(self, offset, count):
        return os.pread(self.fd, count, offset)


def preload(leased, size, config, *, cancelled=lambda: False,
            guard=lambda: None, progress=lambda n: None, batch_blocks=1, telemetry=None):
    """Shared verified preload. Session guard and volume guard both apply."""
    initial, remaining = dv.plan(size, config)

    def check():
        guard()
        leased.guard()

    check()
    done, complete = dv.prefetch(size, initial,
                                 telemetry.reader(leased.read, "INITIAL") if telemetry else leased.read,
                                 cancelled=cancelled, guard=check,
                                 progress=progress, batch_blocks=batch_blocks)
    native.require(complete, "SQUASHFS_CANCELLED")
    check()
    native.require(not cancelled(), "SQUASHFS_CANCELLED")
    return done, remaining


def require_mount(mount, number, expected=None, *, rows=None):
    rows = mount_rows() if rows is None else rows
    matches = [(a,b) for a,b in rows if a[4] == str(mount)]
    native.require(len(matches) == 1, "SQUASHFS_MOUNT_PROOF")
    a,b = matches[0]
    native.require(a[2] == number and a[3] == "/" and
                   {"ro","nosuid","nodev","noexec"} <= set(a[5].split(",")) and
                   b[0] == "squashfs" and "ro" in b[2].split(",") and
                   (expected is None or a[0] == expected) and
                   not any(row[4].startswith(str(mount)+"/") for row,_ in rows),
                   "SQUASHFS_MOUNT_PROOF")
    return a[0]


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def verify_status(name, size):
    """Known corruption must block status even when no speculative read runs."""
    native.require(re.fullmatch(r"masqelec-j4-[a-f0-9]{32}", name)
                   and type(size) is int and size > 0 and size % 512 == 0,
                   "SQUASHFS_DM_STATUS")
    reply = subprocess.run(["dmsetup", "status", name], check=True,
                           capture_output=True, text=True, timeout=1)
    native.require(reply.stdout.split() == ["0", str(size//512), "verity", "V"],
                   "SQUASHFS_DM_STATUS")


def backing(number):
    native.require(re.fullmatch(r"[0-9]+:[0-9]+", number), "SQUASHFS_DM_DEVICE")
    return (Path("/sys/dev/block")/number/"loop/backing_file").read_text().rstrip("\n")


def readonly(number):
    return (Path("/sys/dev/block")/number/"ro").read_text().strip() == "1"


LOOP_RECEIPT = "data-loop-v1"


def ensure_verity():
    def available():
        try:
            return any(line.split()[:1] == ["verity"] for line in run("dmsetup", "targets").splitlines())
        except subprocess.CalledProcessError:
            return False
    if available():
        return
    subprocess.run(["modprobe", "dm_verity"], check=True)
    native.require(available(), "SQUASHFS_VERITY_UNAVAILABLE")


def loop_number(dev, path):
    native.require(re.fullmatch(r"/dev/loop[0-9]+", str(dev)), "SQUASHFS_LOOP")
    info = os.stat(dev)
    number = f"{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}"
    native.require(stat.S_ISBLK(info.st_mode) and readonly(number)
                   and backing(number) == str(path), "SQUASHFS_LOOP")
    sys = Path("/sys/dev/block")/number/"loop"
    native.require(all((sys/k).read_text().strip() == "0" for k in ("offset", "sizelimit")),
                   "SQUASHFS_LOOP_GEOMETRY")
    return number


def detach_loop(dev, number, path):
    native.require(loop_number(dev, path) == number, "SQUASHFS_LOOP_CHANGED")
    native.require(not any((Path("/sys/dev/block")/number/"holders").iterdir())
                   and not any(a[2] == number for a,b in mount_rows()),
                   "SQUASHFS_LOOP_BUSY")
    subprocess.run(["losetup", "--detach", str(dev)], check=True)


def data_receipt(work, record, dev, number):
    q.write_state(work, LOOP_RECEIPT, {"token": record["token"], "image": record["image"],
                                       "device": dev, "number": number})


def recover_data_loop(work, record):
    """No detach without the exact private receipt; a crash before it is fail-closed."""
    row = q.read_state(work, LOOP_RECEIPT)
    matching = []
    for path in Path("/sys/block").glob("loop*/loop/backing_file"):
        try:
            if path.read_text().rstrip("\n").removesuffix(" (deleted)") == record["image"]:
                matching.append("/dev/"+path.parent.parent.name)
        except FileNotFoundError:
            continue
    if not matching:
        return
    native.require(row is not None and set(row) == {"token", "image", "device", "number"}
                   and row["token"] == record["token"] and row["image"] == record["image"]
                   and matching == [row["device"]], "SQUASHFS_RECOVERY_REQUIRED")
    detach_loop(row["device"], row["number"], record["image"])


def wait_absent(record):
    # LOOP teardown can be asynchronous. Never force it.
    for _ in range(20):
        if absent(record):
            return True
        time.sleep(.1)
    return absent(record)


def mount_rows():
    return records(Path("/proc/self/mountinfo").read_text())


def remote_check(root, image, *, rows=None):
    rows = mount_rows() if rows is None else rows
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
            value = path.read_text().rstrip("\n")
            if value.removesuffix(" (deleted)") in (record["image"], work+"/hash.verity"):
                return False
        except FileNotFoundError:
            continue
    return True


@dataclass(frozen=True)
class Admission:
    body: dict
    profile: dict
    root: Path
    image: Path
    receipt: tuple
    cache: Path
    record: dict


@contextmanager
def admitted(raw, native_raw, public, target, remote_root, cache_root, *, budget, floor):
    """Authenticate and reserve before any device creation.

    Roots and key are trusted local configuration, never client IPC fields.
    The existing session owner must additionally fence session/generation.
    """
    port = native.authenticate(native_raw, public)
    body = sq.authenticate(raw, port, public)
    with admitted_body(body, native.sha(raw), target, remote_root, cache_root,
                       budget=budget, floor=floor) as lease:
        yield lease


@contextmanager
def admitted_body(body, digest, target, remote_root, cache_root, *, budget, floor, token=None,
                  reclaim_seconds=0, reclaim_guard=lambda: None):
    """Internal only: body must have been authenticated by the caller."""
    native.require(type(budget) is int and budget >= 0 and type(floor) is int and floor >= 0,
                   "SQUASHFS_STORAGE")
    native.require(native.valid_hash(digest), "SQUASHFS_DESCRIPTOR_PIN")
    native.require(body["schema"] == sq.VERITY_SCHEMA, "SQUASHFS_VERITY_REQUIRED")
    native.require(target in body["profiles"], "SQUASHFS_TARGET")
    root = Path(remote_root).resolve(strict=True)
    cache = Path(cache_root).resolve(strict=True)
    native.require(root.is_dir() and cache.is_dir() and root != cache and
                   not cache.is_relative_to(root) and not root.is_relative_to(cache),
                   "SQUASHFS_ROOTS")
    image = root/body["image"]["path"]
    info = image.stat()
    size = body["image"]["bytes"]
    native.require(image.resolve(strict=True) == image and info.st_size == size
                   and stat.S_ISREG(info.st_mode), "SQUASHFS_REMOTE_IMAGE")
    receipt = remote_check(root, image)
    record = adaptive.reservation_record(token or uuid.uuid4().hex, digest, size,
        budget, floor+body["verity"]["tree_bytes"], str(image))
    with adaptive.reservation(cache, record, free=lambda: shutil.disk_usage(cache).free,
                              absent=absent, reclaim_seconds=reclaim_seconds,
                              reclaim_guard=reclaim_guard):
        yield Admission(body, body["profiles"][target], root, image, receipt, cache, record)


@contextmanager
def volume(v, root, image, receipt, cache, record, tree_source, *, floor,
           cancelled=lambda: False):
    """Own a verified volume until the consumer exits; unmount only our objects."""
    adaptive.validate_record(record)
    native.require(record["image"] == str(image) and
                   record["size"] == v["data_blocks"]*4096 and
                   remote_check(root, image) == receipt,
                   "SQUASHFS_RESERVATION_MISMATCH")
    name = record["mapper"]
    device = Path("/dev/mapper")/name
    # Stage only the small authenticated hash tree, never the data image.
    work = Path(record["work"])
    work.mkdir(mode=0o700)
    tree = work/"hash.verity"
    mounted = opened = False
    mount_id = None
    hash_loop = hash_number = data_loop = data_number = None
    try:
        # Bounded copy even if supplied file grows, no special file/symlink.
        fd = os.open(tree_source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as src, tree.open("xb") as dst:
            native.require(stat.S_ISREG(os.fstat(src.fileno()).st_mode), "SQUASHFS_TREE_TYPE")
            payload = src.read(v["tree_bytes"]+1)
            native.require(len(payload) == v["tree_bytes"], "SQUASHFS_TREE_SIZE")
            dst.write(payload)
        del payload
        dv.tree_check(tree, v)
        if cancelled():
            raise InterruptedError("CANCELLED")
        ensure_verity()
        hash_loop = run("losetup", "--find", "--show", "--read-only", str(tree))
        hash_number = loop_number(hash_loop, tree)
        data_loop = run("losetup", "--find", "--show", "--read-only", str(image))
        data_number = loop_number(data_loop, image)
        data_receipt(work, record, data_loop, data_number)
        native.require(remote_check(root, image) == receipt, "SQUASHFS_REMOTE_CHANGED")
        if cancelled():
            raise InterruptedError("CANCELLED")
        table = dv.direct_table(v, data_number, hash_number)
        native.require(not os.path.lexists(device), "SQUASHFS_MAPPER_RESIDUAL")
        subprocess.run(["dmsetup", "create", name, "--readonly", "--table", table], check=True)
        opened = True
        subprocess.run(["dmsetup", "mknodes", name], check=True)
        table = run("dmsetup", "table", "--showkeys", name)
        dv.table_check(table, v, image, tree, backing, readonly)
        native.require(table.split()[4:6] == [data_number, hash_number], "SQUASHFS_DM_BACKING")
        info = device.stat()
        number = f"{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}"
        native.require(stat.S_ISBLK(info.st_mode) and readonly(number)
                       and (Path("/sys/dev/block")/number/"dm/name").read_text().strip() == name,
                       "SQUASHFS_DM_READONLY")
        mount = work/"mount"
        mount.mkdir()
        subprocess.run(["mount", "-t", "squashfs", "-o", "ro,nosuid,nodev,noexec",
                        str(device), str(mount)], check=True)
        mounted = True
        mount_id = require_mount(mount, number)
        fd = os.open(device, os.O_RDONLY | os.O_CLOEXEC)
        try:
            native.require(os.fstat(fd).st_rdev == info.st_rdev, "SQUASHFS_DM_CHANGED")
            def guard():
                rows = mount_rows()
                native.require(remote_check(root, image, rows=rows) == receipt, "SQUASHFS_REMOTE_CHANGED")
                require_mount(mount, number, mount_id, rows=rows)
                native.require(shutil.disk_usage(cache).free >= floor, "SQUASHFS_SPACE_LOW")
            guard()
            yield Volume(mount, fd, mount_id, guard)
        finally:
            os.close(fd)
    finally:
        # No lazy unmount, forced removal, or touching other mappings.
        # On failure preserve work directory and mapping for operator recovery.
        if mounted:
            native.require(mount_id is not None, "SQUASHFS_RECOVERY_REQUIRED")
            require_mount(mount, number, mount_id)
            subprocess.run(["umount", str(work/"mount")], check=True)
        if opened:
            table = run("dmsetup", "table", "--showkeys", name)
            dv.table_check(table, v, image, tree, backing, readonly)
            native.require(table.split()[4:6] == [data_number, hash_number], "SQUASHFS_DM_BACKING")
            subprocess.run(["dmsetup", "remove", name], check=True)
        native.require(not os.path.lexists(device), "SQUASHFS_MAPPER_RESIDUAL")
        if data_loop is not None:
            native.require(data_number is not None, "SQUASHFS_RECOVERY_REQUIRED")
            detach_loop(data_loop, data_number, image)
        if hash_loop is not None:
            native.require(hash_number is not None, "SQUASHFS_RECOVERY_REQUIRED")
            detach_loop(hash_loop, hash_number, tree)
        native.require(wait_absent(record), "SQUASHFS_RECOVERY_REQUIRED")
        shutil.rmtree(work)
