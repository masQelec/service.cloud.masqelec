"""Private, signed download manifests. No implicit content enumeration or publication."""
from base64 import b64decode, b64encode
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess
import threading
import unicodedata
from tempfile import TemporaryDirectory

from . import firmware_signature, gaming_catalog as c, gaming_direct_policy as policy
from . import gaming_discs, gaming_navigation as nav, gaming_remote_direct as direct
from .gaming_ranges import RangeIntegrity
from .gaming_resources import Resource, relative_path, SHA256
from .rclone_two_mount_journal import _private_dir, _replace_private

VERSION = "gaming-download/1"
DOMAIN = b"masqelec-gaming-download-manifest-v1\0"
CHUNK = 1024 * 1024
MAX_MANIFEST = 8 * 1024 * 1024
PAGE = 32 * 1024
MAX_RESOURCES = policy.MAX_FILES
GAME_ID = re.compile(r"gc-[0-9a-f]{32}")
RESOURCE_ID = re.compile(r"r-[0-9a-f]{32}")
# Standalone cartridges only. Optical discs, ports, archives and ambiguous
# BIOS requirements must have an explicit signed dependency policy.
STANDALONE = {"nes", "snes", "gb", "gbc", "gba", "megadrive", "genesis",
              "mastersystem", "sms", "gamegear", "sega32x", "n64", "nds"}
ROLES = {"primary", "parent", "arcade_bios", "chd", "track", "bios"}


def require(condition, reason="MANIFEST_INVALID"):
    if not condition:
        raise ValueError(reason)


def resource_id(path):
    return "r-" + c.digest(path.encode("utf-8"))[:32]


def closure(doc, gid, rules):
    """Select the exact live authenticated closure, never infer missing dependencies."""
    require(nav.fullmatch(GAME_ID, gid), "GAME_UNKNOWN")
    require("resolver" in doc and "binding" in doc, "NAVIGATION_UNAVAILABLE")
    row = doc["index"]["games"].get(gid)
    path = doc["resolver"]["paths"].get(gid)
    require(row is not None and path is not None and nav.game_id(path) == gid,
            "GAME_UNKNOWN")
    revision = row.get("resource_revision")
    require(nav.fullmatch(SHA256, revision), "REVISION_UNVERIFIED")
    entry = policy.selection(doc, gid, rules)
    declared = rules is not None and gid in rules["body"]["games"]
    if entry is not None:
        policy.validate_entry(gid, entry)
        return row["platform"], entry["romset"], revision, entry["files"]
    require(not declared and row["platform"] in STANDALONE and direct.eligible(row),
            "DEPENDENCIES_UNVERIFIED")
    return row["platform"], None, revision, [
        {"path": path, "kind": "primary", "revision": revision, "bytes": None, "sha256": None}]


def signing_bytes(body):
    return DOMAIN + c.digest(c.encode(body)).encode("ascii")


def validate(body):
    require(isinstance(body, dict) and set(body) == {
        "schema", "library", "game_id", "resource_revision", "system", "romset",
        "entrypoint", "total_bytes", "resources"})
    require(body["schema"] == VERSION and body["library"] == nav.LIBRARY
            and nav.fullmatch(GAME_ID, body["game_id"])
            and nav.fullmatch(SHA256, body["resource_revision"])
            and nav.fullmatch(nav.PLATFORM, body["system"])
            and (body["romset"] is None or nav.text(body["romset"], 64))
            and type(body["total_bytes"]) is int and 0 < body["total_bytes"] <= 2**53-1
            and isinstance(body["resources"], list) and 1 <= len(body["resources"]) <= MAX_RESOURCES)
    paths, ids, total = set(), set(), 0
    for i, item in enumerate(body["resources"]):
        require(isinstance(item, dict) and set(item) == {
            "id", "path", "kind", "bytes", "revision", "sha256", "range_integrity"})
        path = relative_path(item["path"])
        require(path.split("/")[0] in {"roms", "bios"} and
                not any(p.startswith(".") or p.casefold() in nav.REDACTED_DIRS for p in path.split("/")))
        # Reject case collisions on removable filesystems, even on ext4 producers.
        portable = unicodedata.normalize("NFC", path).casefold()
        require(portable not in paths and item["id"] not in ids
                and item["id"] == resource_id(path) and item["kind"] in ROLES
                and (item["kind"] == "primary") == (i == 0)
                and nav.fullmatch(SHA256, item["revision"]))
        resource = Resource(path, item["bytes"], item["sha256"])
        require(resource.size <= 2**53-1)
        integrity = RangeIntegrity.parse(resource, item["range_integrity"])
        require(integrity.chunk_bytes == CHUNK)
        require(not any(portable.startswith(old + "/") or old.startswith(portable + "/") for old in paths))
        paths.add(portable)
        ids.add(item["id"])
        total += resource.size
    first = body["resources"][0]
    require(total == body["total_bytes"] and first["path"] == body["entrypoint"]
            and nav.game_id(first["path"]) == body["game_id"]
            and first["revision"] == body["resource_revision"])
    return body


def matches(body, selected):
    system, romset, revision, files = selected
    require((body["system"], body["romset"], body["resource_revision"]) ==
            (system, romset, revision) and len(body["resources"]) == len(files), "CONTENT_CHANGED")
    for item, expected in zip(body["resources"], files):
        require(all(item[k] == expected[k] for k in ("path", "kind", "revision"))
                and (expected["bytes"] is None or item["bytes"] == expected["bytes"])
                and (expected["sha256"] is None or item["sha256"] == expected["sha256"]),
                "CONTENT_CHANGED")


@dataclass(frozen=True)
class Verified:
    raw: bytes
    body: dict
    digest: str


def authenticate(raw, key):
    require(isinstance(raw, bytes) and 0 < len(raw) <= MAX_MANIFEST)
    envelope = c.decode(raw)
    require(isinstance(envelope, dict) and set(envelope) == {"body", "signature"}
            and c.encode(envelope) == raw)
    body = validate(envelope["body"])
    signature = b64decode(envelope["signature"], validate=True)
    require(b64encode(signature).decode("ascii") == envelope["signature"])
    firmware_signature.verify_signature(signing_bytes(body), signature, key)
    return Verified(raw, body, c.digest(raw))


def sign(body, private, public):
    validate(body)
    with TemporaryDirectory(prefix="masqelec-download-sign-") as directory:
        root = Path(directory)
        key = root / "key.pem"
        fd = os.open(key, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(private)
        message = root / "message"
        message.write_bytes(signing_bytes(body))
        result = subprocess.run(["/usr/bin/openssl", "pkeyutl", "-sign", "-rawin",
                                 "-inkey", str(key), "-in", str(message)],
                                check=True, capture_output=True, timeout=10)
    return authenticate(c.encode({"body": body, "signature": b64encode(result.stdout).decode("ascii")}), public)


def build(gid, selected, source):
    """Hash only the explicitly selected, revision-fenced closure, one pass."""
    system, romset, revision, files = selected
    resources = []
    observations = []
    planned_blocks = 0
    for item in files:
        path = relative_path(item["path"])
        before = source.identity(path)
        size = before[2]
        require(size > 0 and policy.revision(path, before) == item["revision"]
                and (item["bytes"] is None or size == item["bytes"]), "CONTENT_CHANGED")
        planned_blocks += (size + CHUNK - 1) // CHUNK
        require(planned_blocks <= MAX_MANIFEST // 66, "MANIFEST_LIMIT")
        descriptor = item["kind"] == "primary" and policy.suffix(path) in {"cue", "gdi"}
        whole, blocks = hashlib.sha256(), []
        remaining = size
        with source.open(path, before) as stream:
            while remaining:
                count = min(CHUNK, remaining)
                data = stream.read(count)
                require(len(data) == count, "CONTENT_CHANGED")
                whole.update(data)
                blocks.append(c.digest(data))
                if descriptor:
                    gaming_discs.verify_descriptor(path, [f["path"] for f in files if f["kind"] == "track"], data)
                remaining -= count
            require(not stream.read(1), "CONTENT_CHANGED")
        checksum = whole.hexdigest()
        require(source.identity(path) == before and
                (item["sha256"] is None or checksum == item["sha256"]), "CONTENT_CHANGED")
        observations.append((path, before))
        resources.append({"id": resource_id(path), "path": path, "kind": item["kind"],
                          "bytes": size, "revision": item["revision"], "sha256": checksum,
                          "range_integrity": {"chunk_bytes": CHUNK, "digests": blocks}})
    require(all(source.identity(path) == old for path, old in observations), "CONTENT_CHANGED")
    body = {"schema": VERSION, "library": nav.LIBRARY, "game_id": gid,
            "resource_revision": revision, "system": system, "romset": romset,
            "entrypoint": files[0]["path"], "total_bytes": sum(x["bytes"] for x in resources),
            "resources": resources}
    validate(body)
    require(len(c.encode(body)) < MAX_MANIFEST - 256, "MANIFEST_LIMIT")
    return body


class Store:
    """One cached signed manifest; live closure is rechecked on every admission."""
    def __init__(self, directory, resolve, public_key):
        self.directory, self.resolve, self.public_key = Path(directory), resolve, public_key
        _private_dir(self.directory)
        self.cached = None
        self.lock = threading.RLock()

    def get(self, gid, digest=None):
        with self.lock:
            return self._get(gid, digest)

    def _get(self, gid, digest=None):
        require(nav.fullmatch(GAME_ID, gid), "GAME_UNKNOWN")
        target = self.directory / (gid + ".json")
        fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            def stamp():
                info = os.fstat(stream.fileno())
                require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                        and stat.S_IMODE(info.st_mode) == 0o600 and info.st_nlink == 1
                        and 0 < info.st_size <= MAX_MANIFEST)
                return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
            before = stamp()
            key = self.public_key()
            marker = (gid, before, c.digest(key))
            if self.cached is None or self.cached[0] != marker:
                verified = authenticate(stream.read(MAX_MANIFEST + 1), key)
                require(stamp() == before and verified.body["game_id"] == gid)
                self.cached = marker, verified
            else:
                verified = self.cached[1]
        require(digest is None or verified.digest == digest, "CONTENT_CHANGED")
        matches(verified.body, self.resolve(gid))
        return verified

    def put(self, verified):
        with self.lock:
            self._put(verified)

    def _put(self, verified):
        # Caller must own the producer key; no IPC operation exposes put().
        checked = authenticate(verified.raw, self.public_key())
        matches(checked.body, self.resolve(checked.body["game_id"]))
        _replace_private(self.directory / (checked.body["game_id"] + ".json"), checked.raw)


class ProducerSource:
    """Existing MASTER slot3 fenced descriptors; never used as a pause-proof transport."""
    def __init__(self, worker):
        self.worker = worker
        self.receipts = worker.receipts()

    def check(self):
        require(self.receipts == self.worker.receipts(), "MOUNT_CHANGED")

    def identity(self, path):
        self.check()
        info = self.worker.remote_identity(self.worker.mount / path, self.receipts[1]["id"])
        self.check()
        return info

    def open(self, path, identity):
        self.check()
        return self.worker.remote_stream(self.worker.mount / path, self.receipts[1]["id"], identity)
