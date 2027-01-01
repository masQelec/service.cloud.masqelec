"""Verity parameters, conservative storage admission and verified range scheduling.

No IPC or systemd integration. Only a proven dm-verity device may supply
the read callback in the experimental consumer.
"""
import hashlib
import os
import re
import stat
import time

from . import gaming_squashfs_manifest as sq
from .native_port_manifest import require


def options(v):
    return ["--no-superblock", "--format=1", "--hash=sha256",
            "--data-block-size=4096", "--hash-block-size=4096",
            "--data-blocks="+str(v["data_blocks"]), "--hash-offset=4096",
            "--salt="+v["salt"]]


def direct_table(v, data, tree):
    """Render only the authenticated, fixed format-1 geometry."""
    require(type(v.get("data_blocks")) is int, "SQUASHFS_VERITY_BLOCKS")
    sq.verity(v, v["data_blocks"]*4096)
    require(all(isinstance(n, str) and re.fullmatch(r"[0-9]+:[0-9]+", n)
                for n in (data, tree)) and data != tree, "SQUASHFS_DM_DEVICE")
    return " ".join(("0", str(v["data_blocks"]*8), "verity", "1", data, tree,
                     "4096", "4096", str(v["data_blocks"]), "1", "sha256",
                     v["root_hash"], v["salt"]))


def tree_check(path, v):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_size == v["tree_bytes"],
                "SQUASHFS_TREE_SIZE")
        digest = hashlib.sha256()
        with os.fdopen(os.dup(fd), "rb") as stream:
            remaining = v["tree_bytes"]
            while remaining:
                chunk = stream.read(min(sq.MIB, remaining))
                require(bool(chunk), "SQUASHFS_TREE_SIZE")
                digest.update(chunk)
                remaining -= len(chunk)
            require(not stream.read(1), "SQUASHFS_TREE_SIZE")
        require(digest.hexdigest() == v["tree_sha256"], "SQUASHFS_TREE_HASH")
        after = os.fstat(fd)
        require((info.st_size, info.st_mtime_ns, info.st_ctime_ns) ==
                (after.st_size, after.st_mtime_ns, after.st_ctime_ns), "SQUASHFS_TREE_CHANGED")
    finally:
        os.close(fd)


def table_check(table, v, image, tree, backing, readonly):
    """Match the whole table, no ignore-corruption or other optional flags."""
    fields = table.split()
    require(len(fields) == 13 and fields[:4] ==
            ["0", str(v["data_blocks"]*8), "verity", "1"], "SQUASHFS_DM_TABLE")
    require(fields[6:] == ["4096", "4096", str(v["data_blocks"]), "1",
                           "sha256", v["root_hash"], v["salt"]], "SQUASHFS_DM_PARAMETERS")
    require(fields[4] != fields[5] and
            backing(fields[4]) == str(image) and backing(fields[5]) == str(tree) and
            readonly(fields[4]) and readonly(fields[5]), "SQUASHFS_DM_BACKING")


def admission(size, *, budget, free, reserve, allocated=0):
    """Conservative admission for one image; allocation is not verified coverage."""
    require(all(type(x) is int and x >= 0 for x in (size, budget, free, reserve, allocated))
            and size > 0 and allocated <= size, "SQUASHFS_STORAGE")
    return size <= budget and free >= reserve + size - allocated


def plan(size, config):
    """Priority blocks first, then sequential prefix until the byte target.
    No duplicated blocks. Initial coverage counts actual block lengths.
    """
    sq.profile(config, size, allow_background_priority=True)
    total = (size + sq.BLOCK - 1)//sq.BLOCK
    if config["strategy"] == "PRELOAD_FULL":
        return tuple(range(total)), ()
    priority = tuple(config["priority_blocks"])
    seen = set(priority)
    initial = list(priority)
    covered = sum(min(sq.BLOCK, size-i*sq.BLOCK) for i in initial)
    for i in range(total):
        if covered >= config["preload_bytes"]:
            break
        if i not in seen:
            initial.append(i)
            seen.add(i)
            covered += min(sq.BLOCK, size-i*sq.BLOCK)
    # The descriptor has already been authenticated by the verity consumer.
    # Initial coverage wins on overlap; all other blocks are still visited.
    remaining = []
    for i in config.get("background_priority_blocks", ()):
        if i not in seen:
            remaining.append(i)
            seen.add(i)
    remaining.extend(i for i in range(total) if i not in seen)
    return tuple(initial), tuple(remaining)


def prefetch(size, indices, read, *, rate=0, cancelled=lambda: False,
             guard=lambda: None, progress=lambda n: None,
             clock=time.monotonic, sleep=time.sleep, batch_blocks=1):
    """Read each requested range from the verified mapper; cancellation is
    cooperative between reads (not a promise to interrupt a kernel I/O).
    """
    require(type(rate) is int and 0 <= rate <= 64*sq.MIB, "SQUASHFS_RATE")
    require(type(batch_blocks) is int and 1 <= batch_blocks <= 2
            and (rate == 0 or batch_blocks == 1), "SQUASHFS_BATCH")
    # Merge only adjacent ranges, preserving the signed priority order.
    # At most 8 MiB per kernel read; never batch the paced background reader.
    indices = tuple(indices)
    done = 0
    seen = set()
    for i in indices:
        require(type(i) is int and 0 <= i < (size+sq.BLOCK-1)//sq.BLOCK and i not in seen,
                "SQUASHFS_RANGE")
        seen.add(i)
    cursor = 0
    while cursor < len(indices):
        if cancelled():
            return done, False
        i = indices[cursor]
        count = 1
        while (count < batch_blocks and cursor+count < len(indices)
               and indices[cursor+count] == i+count):
            count += 1
        guard()
        started = clock()
        offset = i*sq.BLOCK
        length = min(count*sq.BLOCK, size-offset)
        require(len(read(offset, length)) == length, "SQUASHFS_SHORT_READ")
        guard()
        cursor += count
        done += length
        progress(done)
        if rate:
            until = started + length/rate
            while clock() < until:
                if cancelled():
                    return done, False
                sleep(min(.1, max(0, until-clock())))
    return done, not cancelled()
