"""Resumable single-writer import engine. No production CLI until remote qualification.

The transport reads and verifies the actual backend, not a FUSE cache.
No catalogue publication or deletion of original/final files.
"""
from contextlib import contextmanager
from contextvars import ContextVar
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

import gaming_rclone_binary as rb

from gaming_import import (canonical_root, classify, fail, hash_stream, open_source,
                           safe_destination, separate, MAX_FILES, destination_platform, staging_path)

_lease = ContextVar("gaming_import_lease", default=None)


def lease_fds():
    fd = _lease.get()
    return () if fd is None else (fd,)


SHA = re.compile(r"[0-9a-f]{64}")
FIELDS = {"schema", "source_root", "mount_root", "platform", "transfer_authorized",
          "publication_authorized", "files"}
ROW = {"source", "destination", "platform", "size", "sha256", "state"}


def encode(doc):
    return json.dumps(doc, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def fingerprint(doc):
    return hashlib.sha256(encode(doc)).hexdigest()


def validate(doc):
    if (not isinstance(doc, dict) or set(doc) != FIELDS or doc["schema"] != 2
            or doc["transfer_authorized"] is not False
            or doc["publication_authorized"] is not False
            or not isinstance(doc["files"], list) or not 1 <= len(doc["files"]) <= MAX_FILES):
        fail("Invalid import plan")
    source = canonical_root(doc["source_root"])
    mount = canonical_root(doc["mount_root"])
    separate(source, mount)
    seen = set()
    for row in doc["files"]:
        if not isinstance(row, dict) or set(row) != ROW:
            fail("Invalid import row")
        parts = safe_destination(row["destination"])
        if (row["platform"] != destination_platform(parts) or type(row["size"]) is not int
                or row["size"] <= 0 or not isinstance(row["sha256"], str)
                or not SHA.fullmatch(row["sha256"])
                or row["state"] not in ("NEW", "IDENTICAL")
                or (parts[0]=="roms" and classify(parts[-1], row["platform"], verified_archives=True) != "NEW")):
            fail("Import needs review")
        if (doc["platform"]=="ports") != (parts[0] in {"ports","ports_scripts"}):
            fail("Port import requires explicit mode")
        expected = source.joinpath(*(parts if doc["platform"]=="ports" else parts[2:] if doc["platform"] is not None else parts[1:]))
        if (doc["platform"] is not None and doc["platform"] != row["platform"]
                or str(expected) != row["source"]
                or row["destination"].casefold() in seen):
            fail("Import path/identity mismatch")
        if parts[0]=="roms" and Path(parts[-1]).suffix.lower() in {".zip",".7z"}:
            from gaming_import_archives import archive_members
            archive_members(expected, expected_digest=(row["size"],row["sha256"]))
        seen.add(row["destination"].casefold())
    if doc["platform"]=="ports":
        destinations=[r["destination"] for r in doc["files"]]
        if (not any(x.startswith("ports/") for x in destinations)
                or not any(x.startswith("ports_scripts/") for x in destinations)
                or destinations!=sorted(destinations,key=lambda x:(x.startswith("ports_scripts/"),x))):
            fail("Port plan requires ordered data and entrypoint")
    return source, mount


class Rclone:
    """Direct backend adapter. For R26-N17-D only exercised on a local lab."""
    def __init__(self, root, config, binary=None):
        self.root, self.config, self.binary = str(root).rstrip("/"), str(config), binary

    def verify_binding(self, mount):
        # This milestone enables only local rclone. A future remote adapter must
        # qualify the real account/configuration and establish writer exclusion.
        if self.config != "/dev/null" or not self.root.startswith("/"):
            fail("Physical remote qualification pending")
        if canonical_root(self.root) != mount or mount.is_mount():
            fail("Lab destination must match the plan and not be a mount")
        # Never route a lab through a network/FUSE filesystem accidentally.
        # Check the longest containing mount, even for nested directories.
        candidates = []
        for line in Path("/proc/self/mountinfo").read_text().splitlines():
            left, right = line.split(" - ", 1)
            raw = left.split()[4]
            path = Path(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), raw))
            if path == mount or path in mount.parents:
                candidates.append((len(path.parts), right.split()[0]))
        if not candidates or max(candidates)[1] not in {"ext2", "ext3", "ext4", "btrfs", "xfs", "tmpfs", "overlay", "zfs"}:
            fail("Nonlocal lab filesystem")

    def path(self, rel=""):
        return self.root + (("" if self.root.endswith(":") else "/") + rel if rel else "")

    def args(self, command, *args):
        if self.binary is None:
            self.binary = rb.installed()
        return [self.binary, "--config", self.config, "--retries", "1",
                "--low-level-retries", "3", "--contimeout", "20s", "--timeout", "60s",
                command, *map(str, args)]

    def run(self, command, *args):
        result = subprocess.run(self.args(command, *args), stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, check=False)
        if result.returncode:
            raise OSError("Direct rclone operation failed: " + command)
        return result.stdout

    def exists(self, relative):
        # Listing failure is never interpreted as an absent file.
        parts = relative.split("/")
        prefix = ""
        for pos, part in enumerate(parts):
            entries = json.loads(self.run("lsjson", self.path(prefix), "--max-depth", "1"))
            names = [entry for entry in entries if entry["Name"].casefold() == part.casefold()]
            if not names:
                return False
            if len(names) != 1 or names[0]["Name"] != part:
                fail("Remote case collision")
            if names[0]["IsDir"] != (pos < len(parts) - 1):
                fail("Remote path type conflict")
            prefix = "/".join(parts[:pos + 1])
        return True

    def digest(self, relative):
        h, size = hashlib.sha256(), 0
        with subprocess.Popen(self.args("cat", self.path(relative)),
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as child:
            try:
                for block in iter(lambda: child.stdout.read(1024 * 1024), b""):
                    size += len(block)
                    h.update(block)
                if child.wait():
                    raise OSError("Direct rclone read failed")
            except BaseException:
                child.kill()
                child.wait()
                raise
        return size, h.hexdigest()

    def upload(self, snapshot, staging):
        self.run("copyto", snapshot, self.path(staging), "--ignore-existing", "--immutable")

    def promote(self, staging, destination):
        # rclone 1.60.1 single-file moveto can overwrite even with --immutable.
        # --ignore-existing prevents replacing an observed destination; readback
        # is still mandatory. Neither is a distributed compare-and-swap.
        self.run("moveto", self.path(staging), self.path(destination),
                 "--ignore-existing", "--immutable")


def private_dir(path):
    path.mkdir(mode=0o700, exist_ok=True)
    s = path.lstat()
    if (not stat.S_ISDIR(s.st_mode) or s.st_uid != os.geteuid()
            or stat.S_IMODE(s.st_mode) != 0o700):
        fail("Unsafe private import state")
    return path


@contextmanager
def lock(state):
    fd = os.open(state / "import.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        s = os.fstat(fd)
        if not stat.S_ISREG(s.st_mode) or s.st_uid != os.geteuid() or s.st_nlink != 1 or stat.S_IMODE(s.st_mode) != 0o600:
            fail("Unsafe import lock")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        token = _lease.set(fd)
        try:
            yield
        finally:
            _lease.reset(token)
    finally:
        os.close(fd)


def record(job, doc, name="receipt.json"):
    fd, temporary = tempfile.mkstemp(dir=job, prefix=".receipt-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(encode(doc))
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, job / name)
        fd = os.open(job, os.O_DIRECTORY | os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        Path(temporary).unlink(missing_ok=True)


def execute(doc, expected_sha, state, remote, *, authorized=False):
    """Transfer only an explicitly approved exact plan, rechecking remote on resume.

    The caller must exclusively own the remote namespace and bind the adapter
    to the plan's observed mount; the physical remote binding is not qualified
    in this milestone. A reviewed compound/unknown plan cannot execute.
    """
    if authorized is not True or fingerprint(doc) != expected_sha:
        fail("Exact plan approval required")
    source, mount = validate(doc)
    remote.verify_binding(mount)
    state = Path(state).absolute()
    separate(source, state)
    separate(mount, state)
    if canonical_root(state.parent) != state.parent:
        fail("Unsafe state parent")
    private_dir(state)
    with lock(state):
        remote.verify_binding(mount)
        job = private_dir(state / expected_sha)
        # Save the exact approved plan before moving a single byte.
        plan_path = job / "plan.json"
        if plan_path.exists():
            if plan_path.is_symlink() or plan_path.read_bytes() != encode(doc):
                fail("Persisted plan differs")
        else:
            record(job, doc, "plan.json")
        receipt = {"schema": 1, "plan_sha256": expected_sha,
                   "publication_authorized": False, "files": {
                       row["destination"]: {"status": "PENDING_RECHECK",
                           "bytes": row["size"], "sha256": row["sha256"]}
                       for row in doc["files"]}}
        record(job, receipt)
        # Never trust a previous local receipt instead of direct verification.
        for row in doc["files"]:
            dest = row["destination"]
            want = row["size"], row["sha256"]
            staging = staging_path(dest,expected_sha)
            def checkpoint(status):
                receipt["files"][dest] = {"status": status, "bytes": want[0],
                                          "sha256": want[1], "staging": staging}
                record(job, receipt)
            checkpoint("CHECKING")
            try:
                if remote.exists(dest):
                    if remote.digest(dest) != want:
                        fail("Existing final differs")
                    checkpoint("VERIFIED")
                    continue
                # IDENTICAL is not permission to re-create a missing original.
                if row["state"] != "NEW":
                    fail("Previously identical destination disappeared")
                if remote.exists(staging):
                    if remote.digest(staging) != want:
                        fail("Unverified staging requires review")
                else:
                    # Immutable private snapshot. Never pass an unfenced user
                    # pathname to a separate process after hashing it.
                    with tempfile.NamedTemporaryFile(dir=job, prefix=".payload-") as snapshot:
                        with open_source(source, Path(row["source"]).relative_to(source).parts) as f:
                            if hash_stream(f, snapshot) != want:
                                fail("Source changed since plan")
                        snapshot.flush()
                        os.fsync(snapshot.fileno())
                        checkpoint("UPLOADING")
                        remote.upload(snapshot.name, staging)
                    if not remote.exists(staging) or remote.digest(staging) != want:
                        fail("Stage verification failed")
                checkpoint("STAGED")
                # The exact staged SHA belongs to the approved plan. If the
                # source subsequently changes, do not overwrite or import it.
                with open_source(source, Path(row["source"]).relative_to(source).parts) as f:
                    if hash_stream(f) != want:
                        fail("Source changed since plan")
                if remote.exists(dest):
                    if remote.digest(dest) != want:
                        fail("Destination became occupied")
                else:
                    checkpoint("PROMOTING")
                    remote.promote(staging, dest)
                if not remote.exists(dest) or remote.digest(dest) != want:
                    fail("Final readback failed")
                checkpoint("VERIFIED")
            except BaseException:
                checkpoint("RECOVERY_REQUIRED")
                raise
        return receipt
