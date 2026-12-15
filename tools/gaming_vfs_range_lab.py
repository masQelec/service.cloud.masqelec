"""Measure rclone crypt/full VFS against a synthetic loopback Range origin."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import random
import re
import subprocess
from tempfile import TemporaryDirectory
from threading import Lock, Thread
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from lib.gaming_inventory import RemoteProof
from lib.gaming_range_backend import read_only_gaming
from lib.gaming_ranges import RangeIntegrity, RangeReader, build_integrity, open_resource
from lib.gaming_resources import Resource


MiB = 1024 * 1024
ROOT = "roms/psx"
NAMES = tuple(f"{ROOT}/{name}" for name in ("large-a.img", "large-b.img"))
SIZE = 64 * MiB


class Origin:
    def __init__(self, ciphertext, names=NAMES, *, latency_ms=0):
        self.offline = False
        self.latency_ms = latency_ms
        self.blocked = None
        self.events = []
        self.lock = Lock()
        self.ciphertext = ciphertext
        self.files = {"/" + name + ".bin": ciphertext / (name + ".bin") for name in names}
        self.listing = {}
        for file in self.files:
            items = file[1:].split("/")
            for index, name in enumerate(items):
                prefix = "/" + "/".join(items[:index])
                if index:
                    prefix += "/"
                self.listing.setdefault(prefix, set()).add(name + ("/" if index < len(items) - 1 else ""))

    def summary(self):
        with self.lock:
            return {"requests": len(self.events), "range_gets": sum(row[0] == "GET" and row[1] == 206 for row in self.events),
                    "payload_bytes": sum(row[2] for row in self.events),
                    "failures": sum(row[1] == 503 for row in self.events)}

    def handler(self):
        origin = self

        class Handler(BaseHTTPRequestHandler):
            def do_HEAD(self):
                self.serve(False)

            def do_GET(self):
                self.serve(True)

            def serve(self, body):
                sent = 0
                status = 200
                request = self.headers.get("Range")
                start, end = None, None
                started = time.monotonic()
                try:
                    if origin.latency_ms:
                        time.sleep(origin.latency_ms / 1000)
                    if origin.offline or (origin.blocked and origin.blocked(request)):
                        status = 503
                        self.send_error(status)
                        return
                    if self.path in origin.listing:
                        index = "\n".join(f'<a href="{name}">{name}</a>' for name in sorted(origin.listing[self.path])).encode()
                        self.send_response(status)
                        self.send_header("Content-Type", "text/html")
                        self.send_header("Content-Length", str(len(index)))
                        self.end_headers()
                        if body:
                            self.wfile.write(index)
                        return
                    file = origin.files.get(self.path)
                    if file is None:
                        status = 404
                        self.send_error(status)
                        return
                    size = file.stat().st_size
                    start, end = 0, size - 1
                    if request:
                        match = re.fullmatch(r"bytes=(\d+)-(\d*)", request)
                        if match is None or int(match[1]) >= size:
                            status = 416
                            self.send_error(status)
                            return
                        start = int(match[1])
                        end = min(int(match[2]) if match[2] else end, end)
                        status = 206
                    self.send_response(status)
                    self.send_header("Content-Length", str(end - start + 1))
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Last-Modified", "Tue, 01 Dec 2026 12:00:00 GMT")
                    if status == 206:
                        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                    self.end_headers()
                    if body:
                        with file.open("rb") as stream:
                            stream.seek(start)
                            while sent < end - start + 1:
                                data = stream.read(min(16384, end - start + 1 - sent))
                                self.wfile.write(data)
                                sent += len(data)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                finally:
                    with origin.lock:
                        origin.events.append((self.command, status, sent, self.path in origin.listing,
                                              start, end, started, time.monotonic()))

            def log_message(self, *_):
                pass

        return Handler


def metrics(proc, cache, origin):
    status = Path(f"/proc/{proc.pid}/status").read_text()
    stat = Path(f"/proc/{proc.pid}/stat").read_text().rsplit(")", 1)[1].split()
    objects = [path.stat() for path in (cache / "vfs").rglob("*") if path.is_file()]
    return {**origin.summary(), "rss_kib": int(re.search(r"^VmRSS:\s+(\d+)", status, re.M)[1]),
            "cpu_seconds": (int(stat[11]) + int(stat[12])) / os.sysconf("SC_CLK_TCK"),
            "logical_cache_bytes": sum(item.st_size for item in objects),
            "physical_cache_bytes": sum(item.st_blocks * 512 for item in objects)}


def pread_all(fd, count, offset):
    result = bytearray()
    while len(result) < count:
        value = os.pread(fd, count - len(result), offset + len(result))
        if not value:
            break
        result.extend(value)
    return bytes(result)


def exercise(mounted, original, cache, proc, origin):
    report = {}
    offsets = (128 * 1024, 9 * MiB + 17, 32 * MiB + 3, 52 * MiB)

    def show(name):
        time.sleep(0.20)
        report[name] = metrics(proc, cache, origin)

    with (original / NAMES[0]).open("rb") as expected, (mounted / NAMES[0]).open("rb") as player:
        show("opened")
        player.seek(offsets[0])
        assert player.read(4096) == os.pread(expected.fileno(), 4096, offsets[0])
        for offset in reversed(offsets[1:]):
            assert os.pread(player.fileno(), 4096, offset) == os.pread(expected.fileno(), 4096, offset)
        show("cold_random")
        for offset in offsets:
            assert os.pread(player.fileno(), 4096, offset) == os.pread(expected.fileno(), 4096, offset)
        show("warm_random")
        origin.offline = True
        assert os.pread(player.fileno(), 4096, offsets[1]) == os.pread(expected.fileno(), 4096, offsets[1])
        missing = 60 * MiB + 11
        try:
            os.pread(player.fileno(), 4096, missing)
        except OSError:
            pass
        else:
            raise AssertionError("An unverified offline read unexpectedly succeeded")
        show("outage")
        origin.offline = False
        # A fresh open recovers without remounting. The old handle may retain EIO.
        with (mounted / NAMES[0]).open("rb") as reopened:
            assert os.pread(reopened.fileno(), 4096, missing) == os.pread(expected.fileno(), 4096, missing)
            show("recovered")
            try:
                original_read = os.pread(player.fileno(), 4096, 17 * MiB)
                report["original_handle_recovered"] = original_read == os.pread(expected.fileno(), 4096, 17 * MiB)
            except OSError:
                report["original_handle_recovered"] = False
            # While open, a cache can exceed its soft budget. Closing allows LRU.
            request = pread_all(reopened.fileno(), 3 * MiB, 17 * MiB)
            assert request == os.pread(expected.fileno(), len(request), 17 * MiB) and len(request) == 3 * MiB
            show("active_over_budget")
            assert os.pread(reopened.fileno(), 4096, offsets[0]) == os.pread(expected.fileno(), 4096, offsets[0])
    with (mounted / NAMES[1]).open("rb") as alternate, (original / NAMES[1]).open("rb") as expected:
        assert os.pread(alternate.fileno(), 16384, 0) == os.pread(expected.fileno(), 16384, 0)
    # The origin was populated by fixture encryption of this known local source.
    with (original / NAMES[1]).open("rb") as stream:
        resource = Resource(NAMES[1], SIZE, hashlib.file_digest(stream, "sha256").hexdigest())
        stream.seek(0)
        proof = RemoteProof("present", resource.size, resource.sha256)
        blocks = RangeIntegrity.parse(resource, build_integrity(stream, resource, proof))
        reader = RangeReader(open_resource(mounted, resource), resource, blocks)
        try:
            assert reader.pread(19 * MiB + 5, 4096) == os.pread(stream.fileno(), 4096, 19 * MiB + 5)
        finally:
            reader.close()
    show("verified_fuse_read")
    deadline = time.monotonic() + 8
    while True:
        show("after_close_lru")
        if report["after_close_lru"]["physical_cache_bytes"] <= 2 * MiB or time.monotonic() >= deadline:
            break
        time.sleep(0.35)
    cold = report["cold_random"]
    assert 0 < cold["payload_bytes"] < SIZE // 8 and 0 < cold["physical_cache_bytes"] < SIZE // 8
    assert cold["logical_cache_bytes"] >= SIZE and cold["range_gets"] > 0
    assert report["warm_random"]["range_gets"] == cold["range_gets"]
    assert report["outage"]["failures"] > 0
    report["closed_cache_reached_soft_target"] = report["after_close_lru"]["physical_cache_bytes"] <= 2 * MiB
    return report


def run(executable):
    with TemporaryDirectory(prefix="c08-vfs-") as name:
        root = Path(name)
        original, ciphertext, mounted, cache = [root / value for value in ("original", "cipher", "mount", "cache")]
        for folder in (original, ciphertext, mounted, cache):
            folder.mkdir(mode=0o700)
        config = root / "synthetic.conf"
        env = {"PATH": "/usr/bin:/bin", "HOME": name, "LANG": "C"}
        common = [str(executable), "--config", str(config), "--log-level", "ERROR"]
        passwords = [subprocess.check_output([*common, "obscure", "-"], env=env, input=value).decode().strip()
                     for value in (b"fixture-key-only-for-loopback\n", b"fixture-salt-only-for-loopback\n")]
        config.touch(mode=0o600)

        def crypt(remote):
            return (f"[gaming_crypt]\ntype=crypt\nremote={remote}\nfilename_encryption=off\n"
                    f"directory_name_encryption=false\npassword={passwords[0]}\npassword2={passwords[1]}\n")

        (original / ROOT).mkdir(parents=True)
        config.write_text(crypt(ciphertext))
        rng = random.Random(20261215)
        for filename in NAMES:
            with (original / filename).open("wb") as stream:
                for _ in range(SIZE // MiB):
                    stream.write(rng.randbytes(MiB))
            subprocess.run([*common, "copyto", str(original / filename), "gaming_crypt:" + filename], env=env, check=True)
        origin = Origin(ciphertext)
        with ThreadingHTTPServer(("127.0.0.1", 0), origin.handler()) as server:
            Thread(target=server.serve_forever, daemon=True).start()
            config.write_text(crypt("http_fixture:") + f"\n[http_fixture]\ntype=http\nurl=http://127.0.0.1:{server.server_port}/\n")
            help_text = subprocess.check_output([*common, "mount", "--help"], env=env, text=True)
            flags = ["--direct-io"] if "--direct-io" in help_text else []
            command = [*common, "mount", "gaming_crypt:", str(mounted), "--read-only", "--vfs-cache-mode", "full",
                       "--cache-dir", str(cache), "--buffer-size", "64Ki", "--vfs-read-ahead", "64Ki",
                       "--vfs-read-chunk-size", "128Ki", "--vfs-read-chunk-size-limit", "128Ki",
                       "--vfs-cache-max-size", "2Mi", "--vfs-cache-max-age", "4s",
                       "--vfs-cache-poll-interval", "1s", "--poll-interval", "0",
                       "--timeout", "2s", "--low-level-retries", "1", "--retries", "1", *flags]
            if "--vfs-cache-min-free-space" in help_text:
                command += ["--vfs-cache-min-free-space", "16Mi"]
            log = root / "rclone.log"
            try:
                with log.open("wb") as stream, subprocess.Popen(command, env=env, stderr=stream, stdout=stream) as proc:
                    try:
                        deadline = time.monotonic() + 8
                        while not mounted.is_mount() and proc.poll() is None and time.monotonic() < deadline:
                            time.sleep(0.05)
                        if not read_only_gaming(mounted):
                            raise RuntimeError(log.read_text()[-2000:])
                        return {"fixture_logical_bytes": SIZE, "cache_target_bytes": 2 * MiB,
                                "read_only_fuse": True, "kernel_direct_io": bool(flags), **exercise(mounted, original, cache, proc, origin)}
                    finally:
                        if mounted.is_mount():
                            subprocess.run(["fusermount3", "-u", str(mounted)], timeout=4, check=False)
                        if proc.poll() is None:
                            proc.terminate()
            finally:
                server.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rclone", type=Path, default=Path("/usr/bin/rclone"))
    args = parser.parse_args()
    print(json.dumps(run(args.rclone.resolve(strict=True)), sort_keys=True, indent=2))
