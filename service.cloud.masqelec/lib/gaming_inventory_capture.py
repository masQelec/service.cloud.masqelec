"""Bounded local inventory capture. Watch events and RC history are hints."""
import ctypes
import hashlib
import os
from pathlib import Path
from itertools import islice
import struct
import stat
import uuid

from .gaming_inventory import RemoteProof
from .gaming_resources import ROOTS, Resource, relative_path


EVENT = struct.Struct("iIII")
WRITE = 0x00000008 | 0x00000080  # close_write, moved_to
REMOVE = 0x00000040 | 0x00000200  # moved_from, delete
WATCH_LOST = 0x00000400 | 0x00000800 | 0x00002000 | 0x00004000 | 0x00008000
DIRECTORY = 0x40000000
MAX_WATCHES = 256
MAX_BATCH = 32


class LocalEvents:
    """Linux inotify for explicitly registered directories; no recursive walk."""
    def __init__(self, mount):
        self.mount = Path(mount).resolve(strict=True)
        self.watches = {}
        self.libc = ctypes.CDLL(None, use_errno=True)
        self.fd = self.libc.inotify_init1(os.O_CLOEXEC | os.O_NONBLOCK)
        if self.fd < 0:
            raise OSError(ctypes.get_errno(), "Cannot initialize Gaming file watch")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        os.close(self.fd)

    def add(self, directory):
        parts = directory.split("/")
        if parts[0] not in ROOTS:
            raise ValueError("Directory outside Gaming inventory")
        relative_path(directory + ("/system/file" if directory == "roms" else "/file"))
        resolved = (self.mount / directory).resolve(strict=True)
        if resolved != self.mount / directory:
            raise ValueError("Gaming watch through symlink")
        if directory in self.watches.values():
            return
        if len(self.watches) >= MAX_WATCHES:
            raise ValueError("Gaming watch budget exhausted")
        mask = WRITE | REMOVE | WATCH_LOST | 0x00000100 | 0x01000000 | 0x02000000
        watch = self.libc.inotify_add_watch(self.fd, os.fsencode(resolved), ctypes.c_uint(mask))
        if watch < 0:
            raise OSError(ctypes.get_errno(), "Cannot watch Gaming directory")
        self.watches[watch] = directory

    def poll(self):
        try:
            raw = os.read(self.fd, 65536)
        except BlockingIOError:
            return {}, False
        cursor, hints, gap = 0, {}, False
        while cursor < len(raw):
            watch, mask, _, size = EVENT.unpack_from(raw, cursor)
            cursor += EVENT.size
            name = os.fsdecode(raw[cursor:cursor + size].partition(b"\0")[0])
            cursor += size
            if mask & WATCH_LOST:
                gap = True
                self.watches.pop(watch, None)
                continue
            if not name or watch not in self.watches:
                continue
            # Directory renames and unregistered children require a bounded
            # reconciliation. They cannot imply any removal.
            if mask & DIRECTORY:
                gap = True
                continue
            if mask & (WRITE | REMOVE):
                path = self.watches[watch] + "/" + name
                try:
                    path = relative_path(path)
                    path.encode("utf-8")
                except (ValueError, UnicodeError):
                    continue
                hints[path] = "remove" if mask & REMOVE else "write"
        return hints, gap


def rc_snapshot(stats, history):
    """Translate recent transfer records, without treating history as proof."""
    active = {entry.get("name") for entry in stats.get("transferring", [])}
    result = {}
    for entry in history.get("transferred", []):
        if entry.get("checked") is not False:
            continue
        path = entry.get("name")
        try:
            relative_path(path)
        except ValueError:
            continue
        result[path] = "failed" if entry.get("error") else "awaiting_proof"
    for path in active:
        try:
            relative_path(path)
        except ValueError:
            continue
        result[path] = "active"
    return result


class InventoryCapture:
    def __init__(self, journal, library_id):
        self.journal = journal
        self.namespace = uuid.UUID(library_id)
        self.cursor = ""

    def _identity(self, path):
        return uuid.uuid5(self.namespace, path).hex

    def ingest(self, events):
        """Persist the debounced batch even if uploads are still in flight."""
        self.journal.observe(events)

    def cycle(self, *, status, quiet, local_probe, remote_probe, limit=MAX_BATCH):
        """Process one bounded batch. Probes must time out and use exact paths."""
        if type(limit) is not int or not 1 <= limit <= MAX_BATCH:
            raise ValueError("Invalid Gaming batch budget")
        state = self.journal.read()
        # A failed/active transfer stays pending. Unlisted transfers may still
        # be queued, so missing history never authorizes proof by itself.
        counts = {}
        observed = state.get("observed", {})
        paths = sorted(observed)
        batch = ([path for path in paths if path > self.cursor]
                 + [path for path in paths if path <= self.cursor])[:limit]
        for path in batch:
            self.cursor = path
            event = observed[path]
            item_status = status.get(path, "pending")
            if item_status in ("failed", "active") or quiet is not True:
                counts[item_status] = counts.get(item_status, 0) + 1
                continue
            identifier = self._identity(path)
            known = self.journal.current(identifier)
            if event["action"] == "remove" and known is None:
                # The exact path still needs an authoritative absence proof.
                # This also handles a create/delete before an initial upload.
                if remote_probe(path) != RemoteProof("absent"):
                    continue
            else:
                if event["action"] == "remove":
                    operation, fields = "remove", {}
                else:
                    resource = local_probe(path)
                    if not isinstance(resource, Resource) or resource.path != path:
                        continue
                    operation = "modify" if known else "add"
                    fields = {"size": resource.size, "sha256": resource.sha256}
                    if known and all(known.get(key) == value for key, value in fields.items()):
                        proof = remote_probe(path)
                        if proof == RemoteProof("present", resource.size, resource.sha256):
                            self.journal.complete_observation(path, event)
                        continue
                intent = self.journal.record(identifier, operation, path, **fields)
                if not self.journal.confirm(identifier, intent, quiet=True, probe=remote_probe,
                                            observation=event):
                    continue
                counts["confirmed"] = counts.get("confirmed", 0) + 1
                continue
            self.journal.complete_observation(path, event)
        return counts

    def reconcile(self, paths, remote_probe, *, limit=MAX_BATCH):
        """Compare a caller-provided page of known paths; report, never mass-delete."""
        if type(limit) is not int or not 1 <= limit <= MAX_BATCH:
            raise ValueError("Invalid Gaming reconciliation page")
        results = {}
        for index, path in enumerate(paths):
            if index >= limit:
                raise ValueError("Gaming reconciliation page too large")
            known = self.journal.current(self._identity(relative_path(path)))
            if known is None:
                results[path] = "unknown"
                continue
            proof = remote_probe(path)
            if proof == RemoteProof("present", known["size"], known["sha256"]):
                results[path] = "unchanged"
            elif isinstance(proof, RemoteProof) and proof.state in ("present", "absent"):
                results[path] = "review"
            else:
                results[path] = "unavailable"
        return results

    def recover_page(self, receipts, remote_probe, *, quiet, limit=MAX_BATCH):
        """Reconcile a bounded page of pre-crash file fingerprints by exact path."""
        if type(limit) is not int or not 1 <= limit <= MAX_BATCH:
            raise ValueError("Invalid Gaming recovery page budget")
        page = tuple(islice(receipts, limit + 1))
        if (len(page) > limit or any(not isinstance(item, Resource) for item in page)
                or len({item.path for item in page}) != len(page)):
            raise ValueError("Invalid Gaming recovery page")
        counts = {}
        for resource in page:
            status = "pending"
            if quiet is True:
                identifier = self._identity(resource.path)
                status, intent = self.journal.record_recovered(identifier, resource)
                if intent is not None and self.journal.confirm(identifier, intent, quiet=True, probe=remote_probe):
                    status = "confirmed"
            counts[status] = counts.get(status, 0) + 1
        return counts


def local_fingerprint(root, path):
    """Hash a stable regular file via dirfds, without following symlinks."""
    parts = relative_path(path).split("/")
    directory_flags = os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open(root, directory_flags)
    try:
        for component in parts[:-1]:
            child = os.open(component, directory_flags, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(parts[-1], os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode) or not before.st_size:
                return None
            sha = hashlib.file_digest(stream, "sha256").hexdigest()
            after = os.fstat(stream.fileno())
            visible = os.stat(parts[-1], dir_fd=directory, follow_symlinks=False)

        def revision(result):
            return (result.st_dev, result.st_ino, result.st_size, result.st_mtime_ns, result.st_ctime_ns)

        if revision(before) == revision(after) == revision(visible):
            return Resource(path, before.st_size, sha)
        return None
    except FileNotFoundError:
        return None
    finally:
        os.close(directory)


def capture_tick(events, capture, rpc, local_probe, remote_probe, *, limit=MAX_BATCH):
    """One bounded tick for a dedicated inventory worker.

    The caller owns scheduling and responds to a gap with bounded
    reconciliation. The worker must have an authenticated exact-path
    probe. A transfer status or successful stat alone cannot supply SHA.
    """
    hints, gap = events.poll()
    capture.ingest(hints)
    rc = rpc("vfs/stats")["diskCache"]
    state = rc_snapshot(rpc("core/stats"), rpc("core/transferred"))
    quiet = (all(type(rc.get(key)) is int and rc[key] == 0
                 for key in ("uploadsQueued", "uploadsInProgress", "erroredFiles"))
             and rc.get("outOfSpace") is False)
    return capture.cycle(status=state, quiet=quiet and not gap, local_probe=local_probe,
                         remote_probe=remote_probe, limit=limit), gap


def exact_proof(path, reader, *, max_bytes):
    """Stream through the trusted remote reader, never through write-back FUSE.

    The reader returns None only for authenticated definitive absence.
    Transport or authorization failure is reported as unavailable.
    """
    relative_path(path)
    if type(max_bytes) is not int or max_bytes <= 0:
        raise ValueError("Invalid Gaming proof limit")
    try:
        chunks = reader(path)
        if chunks is None:
            return RemoteProof("absent")
        sha = hashlib.sha256()
        size = 0
        for chunk in chunks:
            if type(chunk) is not bytes:
                return RemoteProof("unavailable")
            size += len(chunk)
            if size > max_bytes:
                return RemoteProof("unavailable")
            sha.update(chunk)
        return RemoteProof("present", size, sha.hexdigest())
    except OSError:
        return RemoteProof("unavailable")
