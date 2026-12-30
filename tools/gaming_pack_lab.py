#!/usr/bin/env python3
"""PACK-R01-D: read-only, digest-pinned experimental range cache. Not IPC."""
import argparse
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
import hashlib
import json
import math
import os
from pathlib import Path
import random
import re
import resource
import stat
import threading
import time

MIB = 1024 * 1024
DIGEST = re.compile(r"[0-9a-f]{64}")
INDEX_LIMIT = 8 * MIB


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def pairs(items):
    result = {}
    for key, value in items:
        require(key not in result, "DUPLICATE_KEY")
        result[key] = value
    return result


def path_ok(path):
    return (isinstance(path, str) and len(path) <= 1024 and
            not any(c in path for c in ("\\", "\x00")) and
            all(p not in ("", ".", "..") for p in path.split("/")))


def digest_ok(value):
    return isinstance(value, str) and DIGEST.fullmatch(value) is not None


def load_index(raw, expected):
    require(len(raw) <= INDEX_LIMIT and digest_ok(expected) and sha(raw) == expected,
            "INDEX_DIGEST")
    d = json.loads(raw, object_pairs_hook=pairs)
    require(set(d) == {"schema", "compression", "resource_revision", "pack_bytes",
                      "pack_sha256", "block_bytes", "block_sha256", "directories", "files"},
            "INDEX_FIELDS")
    require(d["schema"] == "masqelec-pack-experimental/1" and d["compression"] == "none",
            "INDEX_SCHEMA")
    require(digest_ok(d["pack_sha256"]) and digest_ok(d["resource_revision"]), "IDENTITY")
    size, block = d["pack_bytes"], d["block_bytes"]
    require(type(size) is int and 0 < size <= 64 * 1024 * MIB and block == MIB, "PACK_SIZE")
    require(isinstance(d["block_sha256"], list) and len(d["block_sha256"]) ==
            (size + block - 1) // block and all(map(digest_ok, d["block_sha256"])), "BLOCK_MAP")
    dirs = d["directories"]
    require(isinstance(dirs, list) and all(map(path_ok, dirs)) and len(set(dirs)) == len(dirs),
            "DIRECTORIES")
    dirs = set(dirs)
    require(all("/" not in p or p.rsplit("/", 1)[0] in dirs for p in dirs), "DIRECTORY_PARENT")
    cursor, names = 0, set()
    require(isinstance(d["files"], list) and bool(d["files"]), "FILES")
    for row in d["files"]:
        require(isinstance(row, dict) and set(row) == {"path", "bytes", "offset", "sha256"}, "ROW")
        name, length, offset = row["path"], row["bytes"], row["offset"]
        require(path_ok(name) and name not in names and name not in dirs and
                ("/" not in name or name.rsplit("/", 1)[0] in dirs), "FILE_PATH")
        require(type(length) is int and length >= 0 and type(offset) is int and
                offset == cursor and cursor + length <= size and digest_ok(row["sha256"]), "FILE_RANGE")
        require(length != 0 or row["sha256"] == sha(b""), "EMPTY_HASH")
        names.add(name)
        cursor += length
    require(cursor == size, "PACK_COVERAGE")
    entries = ([{"kind": "directory", "path": name} for name in dirs] +
               [{"kind": "file", **{k: v for k,v in row.items() if k != "offset"}}
                for row in d["files"]])
    canonical = json.dumps(sorted(entries, key=lambda r:r["path"]), sort_keys=True,
                           ensure_ascii=False, allow_nan=False, separators=(",",":")).encode()
    require(sha(canonical) == d["resource_revision"], "RESOURCE_REVISION")
    return d


class RangeSource:
    """Open exact immutable pack; never write, mount, install or contact a new remote."""
    def __init__(self, path, size):
        self.path = Path(path)
        self.fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW)
        try:
            self.identity = self._identity()
            require(self.identity[2] == size, "SOURCE_SIZE")
        except BaseException:
            os.close(self.fd)
            raise

    def _identity(self):
        s = os.fstat(self.fd)
        require(stat.S_ISREG(s.st_mode), "SOURCE_TYPE")
        return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns

    def check(self):
        require(self.identity == self._identity(), "SOURCE_CHANGED")
        s = self.path.stat(follow_symlinks=False)
        require((s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns) ==
                self.identity, "SOURCE_REPLACED")

    def read(self, offset, length):
        self.check()
        data = os.pread(self.fd, length, offset)
        require(len(data) == length, "SHORT_RANGE")
        self.check()
        return data

    def close(self):
        os.close(self.fd)


class VerifiedCache:
    """Fixed aligned groups, bounded immutable RAM LRU, per-group single flight.

    A digest or source failure poisons the instance. Explicit prefetch only.
    No unbounded queue or persistent data; caller owns source lifecycle.
    """
    def __init__(self, index, source, group=4, budget=64, workers=2):
        require(group in (1, 4, 8, 16, 32) and 1 <= workers <= 4 and
                group <= budget <= 128, "CACHE_LIMIT")
        self.index, self.source = index, source
        self.group, self.budget = group * MIB, budget * MIB
        self.files = {r["path"]: r for r in index["files"]}
        self.lock = threading.Lock()
        self.slots = threading.BoundedSemaphore(workers)
        self.cache, self.pending = OrderedDict(), {}
        self.used, self.failed = 0, False
        self.stats = dict(hits=0, misses=0, coalesced=0, evictions=0,
                          remote_bytes=0, remote_reads=0, peak_cached_bytes=0)

    def group_at(self, offset):
        return offset // self.group * self.group

    def groups(self, row):
        if not row["bytes"]:
            return range(0)
        first = self.group_at(row["offset"])
        last = self.group_at(row["offset"] + row["bytes"] - 1)
        return range(first, last + self.group, self.group)

    def _require_healthy(self):
        require(not self.failed, "CACHE_FAULTED")

    def get(self, start):
        require(type(start) is int and 0 <= start < self.index["pack_bytes"] and
                start % self.group == 0, "GROUP_RANGE")
        # No network or filesystem I/O under the cache mutex.
        with self.lock:
            self._require_healthy()
            if start in self.cache:
                self.stats["hits"] += 1
                self.cache.move_to_end(start)
                return self.cache[start]
            future = self.pending.get(start)
            if future is None:
                future = self.pending[start] = Future()
                leader = True
                self.stats["misses"] += 1
            else:
                leader = False
                self.stats["coalesced"] += 1
        if not leader:
            return future.result()
        try:
            with self.slots:
                with self.lock:
                    self._require_healthy()
                size = min(self.group, self.index["pack_bytes"] - start)
                data = self.source.read(start, size)
                require(len(data) == size, "SHORT_RANGE")
                for i in range(0, size, MIB):
                    require(sha(memoryview(data)[i:i+MIB]) ==
                            self.index["block_sha256"][(start+i)//MIB], "BLOCK_HASH")
                with self.lock:
                    self._require_healthy()
                    self.stats["remote_bytes"] += size
                    self.stats["remote_reads"] += 1
                    while self.used + size > self.budget:
                        _, old = self.cache.popitem(last=False)
                        self.used -= len(old)
                        self.stats["evictions"] += 1
                    self.cache[start] = data
                    self.used += size
                    self.stats["peak_cached_bytes"] = max(self.used, self.stats["peak_cached_bytes"])
                    self.pending.pop(start)
                    future.set_result(data)
                    return data
        except BaseException as exc:
            with self.lock:
                self.failed = True
                self.cache.clear()
                self.used = 0
                self.pending.pop(start, None)
                future.set_exception(exc)
            raise

    def read_file(self, name):
        row = self.files[name]
        # Benchmark only: bound individual materialization to small files.
        require(row["bytes"] <= MIB, "LAB_FILE_TOO_LARGE")
        start, end = row["offset"], row["offset"] + row["bytes"]
        data = bytearray()
        for base in self.groups(row):
            group = self.get(base)
            data.extend(group[max(start-base, 0):min(end-base, len(group))])
        with self.lock:
            self._require_healthy()
            if len(data) != row["bytes"] or sha(data) != row["sha256"]:
                self.failed = True
                self.cache.clear()
                self.used = 0
                raise ValueError("FILE_HASH")
        return len(data)

    def prefetch(self, rows, workers):
        starts = sorted({n for row in rows for n in self.groups(row)})
        require(len(starts) * self.group <= self.budget, "PREFETCH_EXCEEDS_BUDGET")
        with ThreadPoolExecutor(max_workers=workers) as pool:
            # Consume and discard results immediately, no extra retained data list.
            for _ in pool.map(self.get, starts):
                pass


def percentile(values, p):
    return round(sorted(values)[max(0, math.ceil(len(values)*p)-1)] * 1000, 3)


def measure(cache, rows, workers, label):
    def one(row):
        start = time.monotonic()
        size = cache.read_file(row["path"])
        return size, time.monotonic()-start
    before = dict(cache.stats)
    t = time.monotonic()
    cpu = time.process_time()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        result = list(pool.map(one, rows))
    wall = time.monotonic()-t
    values = [x[1] for x in result]
    output = dict(test=label, reads=len(rows), bytes=sum(x[0] for x in result),
                  seconds=round(wall, 3), p50_ms=percentile(values,.5),
                  p95_ms=percentile(values,.95), max_ms=percentile(values,1),
                  cache_bytes=cache.used, cpu_seconds=round(time.process_time()-cpu,3),
                  process_peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    output.update({k:v-before[k] for k,v in cache.stats.items()
                   if k != "peak_cached_bytes"})
    output["peak_cached_bytes"] = cache.stats["peak_cached_bytes"]
    print(json.dumps(output), flush=True)
    return output


def measure_loose(root, rows):
    values = []
    t = time.monotonic()
    cpu = time.process_time()
    for row in rows:
        start = time.monotonic()
        path = root / row["path"]
        with path.open("rb") as f:
            data = f.read(row["bytes"] + 1)
        require(len(data) == row["bytes"] and sha(data) == row["sha256"], "LOOSE_FILE_HASH")
        values.append(time.monotonic()-start)
    output = dict(test="MATCHED_LOOSE_RANDOM", reads=len(rows),
                  bytes=sum(r["bytes"] for r in rows), seconds=round(time.monotonic()-t,3),
                  p50_ms=percentile(values,.5), p95_ms=percentile(values,.95),
                  max_ms=percentile(values,1), cpu_seconds=round(time.process_time()-cpu,3),
                  process_peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    print(json.dumps(output), flush=True)
    return output


def workloads(index, n):
    small = [r for r in index["files"] if 0 < r["bytes"] <= 65536]
    require(len(small) >= n, "NOT_ENOUGH_SMALL_FILES")
    scattered = random.Random(26).sample(small, n)
    windows = {}
    for r in small:
        window = r["offset"] // (32*MIB)
        if (r["offset"]+r["bytes"]-1)//(32*MIB) == window:
            windows.setdefault(window, []).append(r)
    near = max(windows.values(), key=len)
    require(len(near) >= n, "NOT_ENOUGH_LOCALITY")
    return scattered, random.Random(26).sample(near, n)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--index", required=True, type=Path)
    p.add_argument("--index-sha256", required=True)
    p.add_argument("--pack", required=True)
    p.add_argument("--loose-root", type=Path)
    p.add_argument("--output", required=True, type=Path)
    p.add_argument("--samples", type=int, default=16)
    a = p.parse_args()
    require(4 <= a.samples <= 64, "SAMPLE_LIMIT")
    with a.index.open("rb") as f:
        index = load_index(f.read(INDEX_LIMIT+1), a.index_sha256)
    scattered, near = workloads(index, a.samples)
    source = RangeSource(a.pack, index["pack_bytes"])
    results = []
    try:
        if a.loose_root is not None:
            results.append(measure_loose(a.loose_root, scattered))
        # Distinct application caches, but OS/rclone cache never flushed.
        for group in (4,8):
            for workers in (1,2):
                cache = VerifiedCache(index, source, group=group, workers=workers)
                results.append(measure(cache, scattered, workers, f"RANDOM_{group}MiB_{workers}W_COLD"))
                results.append(measure(cache, scattered, workers, f"RANDOM_{group}MiB_{workers}W_REPEAT"))
            cache = VerifiedCache(index, source, group=group)
            t = time.monotonic()
            cpu = time.process_time()
            cache.prefetch(near, 2)
            pre = dict(test=f"LOCALITY_{group}MiB_PREFETCH", seconds=round(time.monotonic()-t,3),
                       cpu_seconds=round(time.process_time()-cpu,3),
                       process_peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                       **cache.stats)
            print(json.dumps(pre), flush=True)
            results.append(pre)
            results.append(measure(cache, near, 1, f"LOCALITY_{group}MiB_WARM"))
        source.check()
        with a.output.open("x") as f:
            json.dump(dict(schema="pack-r01-d/1", index_sha256=a.index_sha256,
                           pack_sha256=index["pack_sha256"], samples=a.samples,
                           os_cache_flushed=False, results=results), f, indent=2)
            f.write("\n")
        print("PACK_R01_D_LAB=PASS; LIVE_PROVIDER=UNCHANGED", flush=True)
    finally:
        source.close()


if __name__ == "__main__":
    main()
