"""Read-only loop mount evidence for the future native session integration."""
import os
from pathlib import Path
import re
import stat

from .gaming_native_attach import FLAGS, records
from .native_port_manifest import require


def descriptor(raw, target, image, backing, device_number):
    """Pure proof: exact root mount, kernel loop backing and no nested mounts.

    backing(device) and device_number(device) are kernel observation callbacks,
    not caller-provided IPC fields. Never detach based on this evidence alone.
    """
    target = str(target)
    image = str(image)
    rows = records(raw)
    matches = [(a, b) for a, b in rows if a[4] == target]
    require(len(matches) == 1, "SQUASHFS_MOUNT_COUNT")
    a, b = matches[0]
    dev = b[1]
    require(a[3] == "/" and b[0] == "squashfs" and
            re.fullmatch(r"/dev/loop[0-9]+", dev) and
            FLAGS <= set(a[5].split(",")) and "ro" in b[2].split(","),
            "SQUASHFS_MOUNT_FLAGS")
    require(not any(row[4].startswith(target+"/") for row, _ in rows),
            "SQUASHFS_NESTED_MOUNT")
    require(a[2] == device_number(dev) and backing(dev) == image, "SQUASHFS_BACKING")
    return {"root": target, "mount_id": int(a[0]), "device": dev, "image": image}


def observe(target, image):
    def backing(device):
        return (Path("/sys/block") / Path(device).name / "loop/backing_file").read_text().rstrip("\n")
    def device_number(device):
        info = os.stat(device)
        require(stat.S_ISBLK(info.st_mode), "SQUASHFS_DEVICE")
        return f"{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}"
    before = Path("/proc/self/mountinfo").read_text()
    result = descriptor(before, Path(target), Path(image).resolve(strict=True), backing, device_number)
    require(before == Path("/proc/self/mountinfo").read_text(), "SQUASHFS_MOUNT_CHANGED")
    return result
