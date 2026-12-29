"""Resumable download provider core. Default disabled; explicit MASTER pilot only.

Cloud owns verified source blocks and transfer admission. EmuELEC owns all
destination writes and durable checkpoints. No destination paths are accepted.
"""
from base64 import b64encode
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import re
import sqlite3
import stat
import threading
import uuid

from . import gaming_catalog as c, gaming_download_manifest as m
from . import gaming_download_navigation as navigation
from .rclone_two_mount_journal import _private_dir

VERSION = m.VERSION
ID = re.compile(r"[0-9a-f]{32}")
TERMINAL = ("CANCELLED", "COMPLETED")
STATES = ("RUNNING", "PAUSING", "PAUSED", "CANCELLING", "RECOVERING", "BLOCKED") + TERMINAL
FIELDS = {
    "capabilities": set(),
    "manifest": {"game_id", "resource_revision", "offset", "manifest_digest"},
    "start": {"request_id", "game_id", "resource_revision", "manifest_digest"},
    "read": {"transfer_id", "epoch", "resource_id", "offset", "count"},
    "status": {"transfer_id"},
    "pause": {"transfer_id"},
    "resume": {"transfer_id", "epoch"},
    "cancel": {"transfer_id"},
    "reconcile": {"transfer_id"},
    "complete": {"transfer_id", "manifest_digest", "verified"},
    **navigation.FIELDS,
}
REASONS = {"GAME_UNKNOWN", "NAVIGATION_UNAVAILABLE", "REVISION_UNVERIFIED",
           "DEPENDENCIES_UNVERIFIED", "CONTENT_CHANGED", "MANIFEST_INVALID",
           "MANIFEST_LIMIT", "MOUNT_CHANGED"}


class Denied(ValueError):
    pass


def check(ok, reason="INVALID_REQUEST"):
    if not ok:
        raise Denied(reason)


def response(result, **fields):
    return {"version": VERSION, "result": result, **fields}


class Ledger:
    """One exclusive owner and one active record, FULL SQLite transactions."""
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(mode=0o700, exist_ok=True)
        _private_dir(self.directory)
        self.lock_fd = os.open(self.directory / "owner.lock",
                               os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        self.db = None
        try:
            self._private(os.fstat(self.lock_fd))
            fcntl.flock(self.lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            target = self.directory / "transfers.sqlite3"
            fd = os.open(target, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
            try:
                self._private(os.fstat(fd))
            finally:
                os.close(fd)
            for suffix in ("-journal", "-wal", "-shm"):
                side = Path(str(target) + suffix)
                if side.exists() or side.is_symlink():
                    self._private(side.lstat())
            self.db = sqlite3.connect(target, check_same_thread=False, timeout=1)
            self.db.row_factory = sqlite3.Row
            self.db.execute("PRAGMA journal_mode=DELETE")
            self.db.execute("PRAGMA synchronous=FULL")
            if self.db.execute("PRAGMA user_version").fetchone()[0] not in (0, 1):
                raise ValueError("Unknown download journal schema")
            if self.db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("Damaged download journal")
            with self.db:
                self.db.execute("PRAGMA user_version=1")
                self.db.execute("""CREATE TABLE IF NOT EXISTS transfers(
                    id TEXT PRIMARY KEY, request_id TEXT UNIQUE NOT NULL,
                    game TEXT NOT NULL, revision TEXT NOT NULL, digest TEXT NOT NULL,
                    total INTEGER NOT NULL, state TEXT NOT NULL, epoch INTEGER NOT NULL,
                    verified_bytes INTEGER NOT NULL DEFAULT 0, reason TEXT
                )""")
                self.db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS one_active_download
                    ON transfers((1)) WHERE state NOT IN ('CANCELLED','COMPLETED')""")
                self.db.execute("""CREATE TABLE IF NOT EXISTS blocks(
                    transfer TEXT NOT NULL, resource TEXT NOT NULL, offset INTEGER NOT NULL,
                    PRIMARY KEY(transfer, resource, offset))""")
                # No old authorization to read survives a daemon or device restart.
                self.db.execute("""UPDATE transfers SET state='RECOVERING', epoch=epoch+1,
                    reason='RECONCILE_REQUIRED' WHERE state NOT IN
                    ('CANCELLED','COMPLETED','CANCELLING')""")
                self.db.execute("""UPDATE transfers SET epoch=epoch+1
                    WHERE state='CANCELLING'""")
        except BaseException:
            self.close()
            raise

    @staticmethod
    def _private(info):
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600):
            raise ValueError("Unsafe download journal")

    def get(self, identity):
        return self.db.execute("SELECT * FROM transfers WHERE id=?", (identity,)).fetchone()

    def request(self, identity):
        return self.db.execute("SELECT * FROM transfers WHERE request_id=?", (identity,)).fetchone()

    def active(self):
        return self.db.execute("SELECT * FROM transfers WHERE state NOT IN ('CANCELLED','COMPLETED')").fetchone()

    def create(self, req, manifest):
        identity = uuid.uuid4().hex
        with self.db:
            self.db.execute("""INSERT INTO transfers
                (id,request_id,game,revision,digest,total,state,epoch)
                VALUES (?,?,?,?,?,?,'RUNNING',1)""",
                (identity, req["request_id"], req["game_id"], req["resource_revision"],
                 manifest.digest, manifest.body["total_bytes"]))
        return self.get(identity)

    def state(self, row, state, reason=None, *, fence=False):
        check(state in STATES)
        with self.db:
            self.db.execute("UPDATE transfers SET state=?,reason=?,epoch=epoch+? WHERE id=?",
                            (state, reason, int(fence), row["id"]))
            if state in TERMINAL:
                self.db.execute("DELETE FROM blocks WHERE transfer=?", (row["id"],))
        return self.get(row["id"])

    def block(self, row, resource, offset, count):
        with self.db:
            cursor = self.db.execute("INSERT OR IGNORE INTO blocks VALUES (?,?,?)",
                                     (row["id"], resource, offset))
            if cursor.rowcount:
                self.db.execute("UPDATE transfers SET verified_bytes=verified_bytes+? WHERE id=?",
                                (count, row["id"]))

    def close(self):
        if self.db is not None:
            self.db.close()
            self.db = None
        if self.lock_fd is not None:
            os.close(self.lock_fd)
            self.lock_fd = None


class Controller:
    """One block in flight including frame delivery; control never waits on source reads.

    source.read(resource, offset, count) must return bytes, and source.idle()
    must positively attest that all transport I/O has stopped. The real
    GamingCloud FUSE source cannot yet offer this attestation.
    """
    def __init__(self, ledger, manifests, source, normal, *, browse=None):
        self.ledger, self.manifests, self.source, self.normal = ledger, manifests, source, normal
        self.browse = browse
        self.lock = threading.RLock()
        self.flight = None
        self.closing = False
        self.local = threading.local()

    @contextmanager
    def gaming_admission(self):
        """Fence a concurrent native prepare_gaming against resume/start/read."""
        with self.lock:
            active = self.ledger.active()
            yield (active is None or active["state"] == "PAUSED") and self.idle()

    def can_reload(self):
        with self.lock:
            return self.idle()

    def shutdown(self):
        with self.lock:
            self.closing = True
            try:
                active = self.ledger.active()
                if active is not None and active["state"] == "RUNNING":
                    self.ledger.state(active, "PAUSING", fence=True)
            finally:
                self.stop_source()

    @contextmanager
    def delivery(self):
        # The IPC dispatcher keeps this context through sendall or socket failure.
        self.local.delivery = True
        try:
            yield
        finally:
            with self.lock:
                if self.flight == threading.get_ident():
                    self.flight = None
            self.local.delivery = False

    def idle(self):
        if self.flight is not None:
            return False
        try:
            return self.source.idle() is True
        except Exception:
            return False

    def stop_source(self):
        stop = getattr(self.source, "stop", None)
        if stop is not None:
            stop()

    def settle(self, row):
        if row["state"] in ("PAUSING", "CANCELLING", "RECOVERING"):
            self.stop_source()
            if self.idle():
                state = "CANCELLED" if row["state"] == "CANCELLING" else "PAUSED"
                return self.ledger.state(row, state)
        return row

    def describe(self, row, **extra):
        return response("OK", transfer_id=row["id"], game_id=row["game"],
                        resource_revision=row["revision"], manifest_digest=row["digest"],
                        state=row["state"], epoch=row["epoch"], total_bytes=row["total"],
                        verified_source_bytes=row["verified_bytes"], reason=row["reason"],
                        source_quiescent=(row["state"] in ("PAUSED", "CANCELLED", "COMPLETED")
                                          and self.idle()), **extra)

    def manifest(self, req):
        check(m.nav.fullmatch(m.GAME_ID, req["game_id"]) and
              m.nav.fullmatch(m.SHA256, req["resource_revision"]) and
              (req["manifest_digest"] is None or m.nav.fullmatch(m.SHA256, req["manifest_digest"]))
              and type(req["offset"]) is int and req["offset"] >= 0
              and req["offset"] % m.PAGE == 0
              and (req["offset"] == 0 or req["manifest_digest"] is not None))
        verified = self.manifests.get(req["game_id"], req["manifest_digest"])
        check(verified.body["resource_revision"] == req["resource_revision"], "CONTENT_CHANGED")
        check(req["offset"] < len(verified.raw), "INVALID_OFFSET")
        page = verified.raw[req["offset"]:req["offset"] + m.PAGE]
        return response("OK", manifest_digest=verified.digest, total_bytes=len(verified.raw),
                        offset=req["offset"], bytes=len(page), sha256=c.digest(page),
                        data=b64encode(page).decode("ascii"))

    def start(self, req):
        check(ID.fullmatch(req["request_id"]) if isinstance(req["request_id"], str) else False)
        check(m.nav.fullmatch(m.GAME_ID, req["game_id"]) and
              m.nav.fullmatch(m.SHA256, req["resource_revision"]) and
              m.nav.fullmatch(m.SHA256, req["manifest_digest"]))
        def existing():
            check(not self.closing, "SOURCE_UNVERIFIED")
            old = self.ledger.request(req["request_id"])
            if old is not None:
                check((old["game"], old["revision"], old["digest"]) ==
                      (req["game_id"], req["resource_revision"], req["manifest_digest"]), "REQUEST_CONFLICT")
                return self.describe(self.settle(old))
            check(self.ledger.active() is None, "TRANSFER_ACTIVE")
            check(self.normal() is True, "GAMING_ACTIVE")
            check(self.idle(), "SOURCE_UNVERIFIED")
            return None
        with self.lock:
            old = existing()
            if old is not None:
                return old
        verified = self.manifests.get(req["game_id"], req["manifest_digest"])
        check(verified.body["resource_revision"] == req["resource_revision"], "CONTENT_CHANGED")
        with self.lock:
            old = existing()
            if old is not None:
                return old
            return self.describe(self.ledger.create(req, verified))

    def read(self, req):
        check(m.nav.fullmatch(m.RESOURCE_ID, req["resource_id"])
              and type(req["epoch"]) is int and req["epoch"] >= 1
              and type(req["offset"]) is int and req["offset"] >= 0
              and req["offset"] % m.CHUNK == 0 and type(req["count"]) is int)
        with self.lock:
            check(not self.closing, "SOURCE_UNVERIFIED")
            row = self.find(req)
            if row["state"] == "RUNNING" and self.normal() is not True:
                self.ledger.state(row, "PAUSING", "GAMING_ACTIVE", fence=True)
                self.stop_source()
                raise Denied("GAMING_ACTIVE")
            check(row["state"] == "RUNNING", "TRANSFER_NOT_RUNNING")
            check(row["epoch"] == req["epoch"], "STALE_EPOCH")
            check(self.flight is None and self.idle(), "BUSY")
            begin = getattr(self.source, "begin", None)
            if begin is not None:
                begin()
            self.flight = threading.get_ident()
        try:
            verified = self.manifests.get(row["game"], row["digest"])
            item = next((item for item in verified.body["resources"] if item["id"] == req["resource_id"]), None)
            check(item is not None, "RESOURCE_UNKNOWN")
            offset, count = req["offset"], req["count"]
            check(offset < item["bytes"] and count == min(m.CHUNK, item["bytes"] - offset), "INVALID_RANGE")
            with self.lock:
                current = self.find(req)
                check(current["state"] == "RUNNING" and current["epoch"] == req["epoch"], "TRANSFER_INTERRUPTED")
                if self.normal() is not True:
                    self.ledger.state(current, "PAUSING", "GAMING_ACTIVE", fence=True)
                    self.stop_source()
                    raise Denied("GAMING_ACTIVE")
            try:
                data = self.source.read(item, offset, count)
                if not isinstance(data, bytes) or len(data) != count or c.digest(data) != item["range_integrity"]["digests"][offset // m.CHUNK]:
                    raise Denied("INTEGRITY_FAILED")
            except Exception as exc:
                with self.lock:
                    current = self.find(req)
                    # Preserve a concurrently requested pause/cancel.
                    if current["state"] == "RUNNING":
                        self.ledger.state(current, "BLOCKED", str(exc) if isinstance(exc, Denied) else "SOURCE_UNAVAILABLE", fence=True)
                        self.stop_source()
                raise Denied(str(exc) if isinstance(exc, Denied) else "SOURCE_UNAVAILABLE") from None
            # Authentication can block on disk/OpenSSL. Do not retain the
            # control lock; the flight fence still prevents pause completion.
            self.manifests.get(row["game"], row["digest"])
            with self.lock:
                current = self.find(req)
                check(current["state"] == "RUNNING" and current["epoch"] == req["epoch"], "TRANSFER_INTERRUPTED")
                if self.normal() is not True:
                    self.ledger.state(current, "PAUSING", "GAMING_ACTIVE", fence=True)
                    self.stop_source()
                    raise Denied("GAMING_ACTIVE")
                self.ledger.block(current, item["id"], offset, count)
                return response("OK", transfer_id=row["id"], epoch=row["epoch"],
                                resource_id=item["id"], offset=offset, bytes=count,
                                sha256=item["range_integrity"]["digests"][offset // m.CHUNK],
                                data=b64encode(data).decode("ascii"))
        except (ValueError, FileNotFoundError) as exc:
            if not isinstance(exc, Denied):
                with self.lock:
                    current = self.find(req)
                    if current["state"] == "RUNNING":
                        self.ledger.state(current, "BLOCKED", "MANIFEST_UNVERIFIED", fence=True)
            raise
        finally:
            if not getattr(self.local, "delivery", False):
                with self.lock:
                    self.flight = None

    def find(self, req):
        identity = req["transfer_id"]
        check(isinstance(identity, str) and ID.fullmatch(identity))
        row = self.ledger.get(identity)
        check(row is not None, "TRANSFER_UNKNOWN")
        return row

    def control(self, op, req):
        row = self.find(req)
        state = row["state"]
        if op == "status" or op == "reconcile":
            if state == "RUNNING" and self.normal() is not True:
                row = self.ledger.state(row, "PAUSING", "GAMING_ACTIVE", fence=True)
            return self.describe(self.settle(row))
        if state in TERMINAL:
            check(op == "cancel" and state == "CANCELLED" or
                  op == "complete" and state == "COMPLETED" and
                  req["manifest_digest"] == row["digest"] and req["verified"] is True,
                  "TRANSFER_TERMINAL")
            return self.describe(row)
        if op == "pause":
            if state not in ("PAUSED", "PAUSING", "CANCELLING"):
                row = self.ledger.state(row, "PAUSING", fence=True)
        elif op == "cancel":
            if state != "CANCELLING":
                row = self.ledger.state(row, "CANCELLING", fence=True)
        return self.describe(self.settle(row))

    def finalize(self, op, req):
        """Resume/complete: validate outside control lock then fence mutation."""
        with self.lock:
            check(not self.closing, "SOURCE_UNVERIFIED")
            row = self.find(req)
            if op == "resume":
                check(type(req["epoch"]) is int and req["epoch"] >= 1)
                check(self.normal() is True, "GAMING_ACTIVE")
                if row["state"] == "RUNNING" and row["epoch"] == req["epoch"] + 1:
                    return self.describe(row)
                check(row["state"] == "PAUSED", "RECONCILE_REQUIRED")
                check(row["epoch"] == req["epoch"], "STALE_EPOCH")
                check(self.idle(), "SOURCE_UNVERIFIED")
            else:
                check(req["verified"] is True and req["manifest_digest"] == row["digest"],
                      "VERIFICATION_REQUIRED")
                if row["state"] == "COMPLETED":
                    return self.describe(row)
                check(row["state"] in ("RUNNING", "PAUSED")
                      and row["verified_bytes"] == row["total"] and self.idle(),
                      "TRANSFER_INCOMPLETE")
        self.manifests.get(row["game"], row["digest"])
        with self.lock:
            check(not self.closing, "SOURCE_UNVERIFIED")
            current = self.find(req)
            if op == "resume" and current["state"] == "RUNNING" and current["epoch"] == req["epoch"] + 1:
                return self.describe(current)
            if op == "complete" and current["state"] == "COMPLETED":
                return self.describe(current)
            check((current["state"], current["epoch"]) == (row["state"], row["epoch"]),
                  "TRANSFER_INTERRUPTED")
            check(self.idle(), "SOURCE_UNVERIFIED")
            if op == "resume":
                check(self.normal() is True, "GAMING_ACTIVE")
            if op == "complete":
                self.stop_source()
            return self.describe(self.ledger.state(current,
                "RUNNING" if op == "resume" else "COMPLETED", fence=True))

    def handle_request(self, req):
        try:
            op = req.get("operation")
            check(op in FIELDS and set(req) == FIELDS[op] | {"operation"})
            if op in navigation.FIELDS:
                check(self.browse is not None, "EXTENSION_UNSUPPORTED")
                with self.lock:
                    return self.browse.handle(self, op, req)
            if op == "capabilities":
                operations = [name for name in FIELDS if self.browse is not None or name not in navigation.FIELDS]
                return response("OK", operations=operations, block_bytes=m.CHUNK,
                                manifest_page_bytes=m.PAGE, manifest_max_bytes=m.MAX_MANIFEST,
                                max_resources=m.MAX_RESOURCES, active_transfers=1,
                                concurrent_reads=1, destination_owner="EMUELEC",
                                progress_owner="EMUELEC", production=False,
                                **({"extensions": [navigation.CAPABILITY]} if self.browse else {}))
            if op == "read":
                return self.read(req)
            if op == "manifest":
                return self.manifest(req)
            if op == "start":
                return self.start(req)
            if op in ("resume", "complete"):
                return self.finalize(op, req)
            with self.lock:
                return self.control(op, req)
        except Denied as exc:
            return response("BLOCKED", reason=str(exc))
        except BlockingIOError:
            return response("BLOCKED", reason="BUSY")
        except FileNotFoundError:
            return response("BLOCKED", reason="MANIFEST_UNAVAILABLE")
        except ValueError as exc:
            return response("BLOCKED", reason=str(exc) if str(exc) in REASONS else "MANIFEST_UNVERIFIED")
        except (OSError, sqlite3.Error):
            return response("BLOCKED", reason="STATE_UNCERTAIN")
        except (TypeError, KeyError, AttributeError):
            return response("BLOCKED", reason="INVALID_REQUEST")
