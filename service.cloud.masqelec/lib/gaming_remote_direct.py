"""Direct read-only ROM admission; no payload copy or content hash."""
import os
import re
from base64 import b64encode
import stat
from pathlib import Path

from . import gaming_navigation as nav, gaming_slot3_runtime as slot
from . import gaming_mixed as mixed, quiesce as q
from . import gaming_catalog as catalog, gaming_timing as timing, storage_retry

# Descriptor-based and executable content needs a separately negotiated policy.
COMPLEX = frozenset(("cue", "gdi", "m3u", "ccd", "sh", "cia", "wux", "wad", "pak", "love", "p8", "m3u8", "toc", "mds", "hfe", "woz", "nib", "2mg", "mx1", "mx2"))
ARCADE = frozenset(("arcade", "mame", "mame2000", "mame2003", "mame2010", "fbneo", "fba", "neogeo"))

def receipts():
    targets = (slot.plan.GAMING_ROOT, slot.view.VIEW)
    raw = slot.view.read_mountinfo()
    records = [slot.mount_receipt(target, raw=raw) for target in targets]
    if not all(slot.owns_mount(target, record) for target, record in zip(targets, records)):
        raise mixed.Denied("MOUNT_UNAVAILABLE")
    if records[0]["device"] != records[1]["device"]:
        raise mixed.Denied("MOUNT_CHANGED")
    return records

def eligible(row):
    # Direct path proof does not establish a parent/clone, BIOS or CHD set.
    # Such archives stay visible but require a signed dependency policy.
    return (row["platform"] != "ports" and row["format"] not in COMPLEX
            and not (row["platform"] in ARCADE and row["format"] in ("zip", "7z", "chd")))

def document():
    result = nav.Store(nav.PROFILE).read()
    if not result or "resolver" not in result or "binding" not in result:
        raise mixed.Denied("NAVIGATION_UNAVAILABLE")
    return result

class Direct(mixed.Mixed):
    def __init__(self, boot):
        super().__init__(q.ROOT, nav.PROFILE, boot, None, receipts=receipts,
                         online=lambda _: {"route": "AVAILABLE" if storage_retry.link_available() else "UNAVAILABLE"})

    def view(self, session, *, create=False, extended=False):
        if extended:
            raise mixed.Denied("EXTENSION_UNSUPPORTED")
        doc = document()
        generation = doc["manifest"]["generation"]
        with q._lock("admission", mixed.EXCLUSIVE, self.root):
            self.interface(session)
            old = q.read_state(self.root, mixed.VIEW)
            if old and (old.get("session"), old.get("boot")) == (session, self.boot):
                pin = self.pin(session)
                if pin["generation"] != generation:
                    raise mixed.Denied("NAVIGATION_CHANGED")
            elif create:
                pin = {"boot": self.boot, "session": session, "generation": generation,
                       "expires_at": self.clock() + mixed.VIEW_AGE, "extended": False}
                q.write_state(self.root, mixed.VIEW, pin)
            else:
                raise mixed.Denied("CATALOG_NOT_PINNED")
        groups = {}
        for gid, row in doc["index"]["games"].items():
            groups.setdefault(row["platform"], {})[gid] = {
                "metadata": {"title": row["title"], "description": row["description"], **nav.editorial_fields(row)},
                "images": row["images"], "strategy": "REMOTE_READ" if eligible(row) else None,
                "availability": "UNVERIFIED" if eligible(row) else "PREPARATION_UNSUPPORTED"}
        view = {"library": nav.LIBRARY, "generation": generation, "platforms": groups}
        return {**view, "digest": catalog.digest(catalog.encode(view)),
                "expires_at": pin["expires_at"], "storage": self.storage()}

    def image(self, session, system, game_id, sha):
        with q._lock("admission", mixed.EXCLUSIVE, self.root):
            self.interface(session)
            pin = self.pin(session)
        doc = document()
        row = doc["index"]["games"].get(game_id)
        if doc["manifest"]["generation"] != pin["generation"] or not row or row["platform"] != system:
            raise mixed.Denied("IMAGE_UNAVAILABLE")
        for item in row["images"].values():
            if item["sha256"] == sha:
                path = nav.Store(nav.PROFILE).image_root() / ("image-" + sha)
                with path.open("rb") as stream:
                    raw = catalog.check_media(stream.read(catalog.MEDIA_LIMIT + 1), item)
                return {"sha256": sha, "type": item["type"], "data": b64encode(raw).decode("ascii")}
        raise mixed.Denied("IMAGE_UNAVAILABLE")

    def row(self, request, doc=None):
        doc = document() if doc is None else doc
        if (not nav.fullmatch(nav.PLATFORM, request["system"])
                or not re.fullmatch(r"gc-[a-f0-9]{32}", request["game"])):
            raise mixed.Denied("CLOUD_RESOURCE_UNVERIFIED")
        row = doc["index"]["games"].get(request["game"])
        if (request["library"] != nav.LIBRARY or request["generation"] != doc["manifest"]["generation"]
                or not row or row["platform"] != request["system"] or not eligible(row)):
            raise mixed.Denied("CLOUD_RESOURCE_UNVERIFIED")
        return row

    def resource(self, request):
        with timing.stage("catalogue"):
            doc = document()
            row = self.row(request, doc)
            path = doc.get("resolver", {}).get("paths", {}).get(request["game"])
            if not path or nav.game_id(path) != request["game"]:
                raise mixed.Denied("RESOLUTION_INDEX_UNAVAILABLE")
            nav.relative_path(path)
        with timing.stage("route"):
            if self.online(self.root)["route"] == "UNAVAILABLE":
                raise mixed.Denied("OFFLINE")
        with timing.stage("receipts_before"):
            before = self.receipts()
        source = self.mount / path
        with timing.stage("fuse_identity"):
            identity = self.remote_identity(source, before[1]["id"])
            revision = catalog.digest(catalog.encode([path, identity[2], identity[4]]))
            if row.get("resource_revision") != revision:
                raise mixed.Denied("NAVIGATION_CHANGED")
        with timing.stage("receipts_after"):
            if before != self.receipts():
                raise mixed.Denied("MOUNT_CHANGED")
        return str(source), identity, before

    @staticmethod
    def mount_id(fd):
        with open("/proc/self/fdinfo/" + str(fd), encoding="ascii") as stream:
            for line in stream:
                if line.startswith("mnt_id:"):
                    value = line.split()[1]
                    if value.isdecimal():
                        return value
        raise mixed.Denied("MOUNT_UNVERIFIED")

    def remote_identity(self, source, expected_mount_id):
        parts = source.relative_to(self.mount).parts
        if not parts or any(part in (".", "..") for part in parts):
            raise mixed.Denied("CLOUD_RESOURCE_UNVERIFIED")
        # Linux path-only directory descriptors preserve safe openat traversal
        # without asking FUSE to open directories for reading. A fresh lookup
        # and all per-component device/mount checks still apply.
        flags = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW
        fd = None
        try:
            with timing.stage("fuse_root"):
                fd = os.open(self.mount, flags)
                device = os.fstat(fd).st_dev
                mount_id = self.mount_id(fd)
                if mount_id != expected_mount_id:
                    raise mixed.Denied("MOUNT_CHANGED")
            with timing.stage("fuse_dirs"):
                for part in parts[:-1]:
                    child = os.open(part, flags, dir_fd=fd)
                    os.close(fd)
                    fd = child
                    if os.fstat(fd).st_dev != device or self.mount_id(fd) != mount_id:
                        raise mixed.Denied("MOUNT_CHANGED")
            leaf = None
            try:
                with timing.stage("fuse_leaf_lookup"):
                    leaf = os.open(parts[-1], os.O_PATH | os.O_NOFOLLOW, dir_fd=fd)
                with timing.stage("fuse_leaf_stat"):
                    info = os.fstat(leaf)
                    if self.mount_id(leaf) != mount_id:
                        raise mixed.Denied("MOUNT_CHANGED")
                    if not stat.S_ISREG(info.st_mode) or info.st_dev != device or info.st_size <= 0:
                        raise mixed.Denied("CLOUD_RESOURCE_UNVERIFIED")
                return [info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns, info.st_mtime_ns]
            finally:
                if leaf is not None:
                    os.close(leaf)
        finally:
            if fd is not None:
                os.close(fd)

    def _prepare(self, session, request):
        rid = request["reservation"]
        with timing.stage("admission"):
            with q._lock("admission", mixed.EXCLUSIVE, self.root):
                self.interface(session)
                if self.pin(session)["generation"] != request["generation"]:
                    raise mixed.Denied("NAVIGATION_CHANGED")
                if q.read_state(self.root, "mixed-retired-" + rid):
                    raise mixed.Denied("RESERVATION_RETIRED")
                old = q.read_state(self.root, mixed.GAME)
                if old:
                    if old["state"] == "PREPARED" and old["session"] == session and old["boot"] == self.boot:
                        if self.clock() >= old["expires_at"]:
                            self.retire(old, "CANCELLED")
                            if old["reservation"] == rid:
                                raise mixed.Denied("RESERVATION_RETIRED")
                        elif all(old.get(key) == request[key] for key in mixed.FIELDS["prepare"]):
                            return self.result(old)
                        else:
                            raise mixed.Denied("RESERVATION_ACTIVE")
                    else:
                        raise mixed.Denied("RESERVATION_ACTIVE")
                state = {key: request[key] for key in mixed.FIELDS["prepare"]}
                state.update(boot=self.boot, session=session, state="PREPARING", direct=True)
                q.write_state(self.root, mixed.GAME, state)
        try:
            source, identity, receipt = self.resource(request)
            with timing.stage("commit"):
                with q._lock("admission", mixed.EXCLUSIVE, self.root):
                    self.interface(session)
                    if self.pin(session)["generation"] != request["generation"]:
                        raise mixed.Denied("NAVIGATION_CHANGED")
                    self.check_cancel(rid)
                    state.update(state="PREPARED", strategy="REMOTE_READ", source=source,
                                 identity=identity, receipt=receipt, bytes=identity[2],
                                 expires_at=self.clock() + mixed.PREPARED_AGE)
                    q.write_state(self.root, mixed.GAME, state)
            return self.result(state)
        except BaseException:
            with q._lock("admission", mixed.EXCLUSIVE, self.root):
                self.retire(state, "CANCELLED")
            raise

    def release_content(self, state):
        if not state.get("direct"):
            super().release_content(state)

    def control(self, op, session, rid):
        if op != "handoff":
            return super().control(op, session, rid)
        with q._lock("mixed-work", mixed.EXCLUSIVE, self.root):
            state = q.read_state(self.root, mixed.GAME)
            if not state or (state["session"], state["boot"], state["reservation"]) != (session, self.boot, rid):
                with q._lock("admission", mixed.EXCLUSIVE, self.root):
                    self.interface(session)
                    return self._control(op, session, rid)
            if state["state"] != "PREPARED" or self.result(state)["result"] != "PREPARED":
                raise mixed.Denied("PREPARATION_EXPIRED" if state["state"] == "PREPARED"
                                   else "RESERVATION_NOT_PREPARED")
            self.row(state)
            before = self.receipts()
            if (before != state["receipt"] or
                    self.remote_identity(Path(state["source"]), before[1]["id"]) != state["identity"] or
                    self.receipts() != before):
                raise mixed.Denied("CLOUD_RESOURCE_UNVERIFIED")
            observed = self.probe()
            with q._lock("admission", mixed.EXCLUSIVE, self.root):
                self.interface(session)
                return self._control(op, session, rid, observed, offer={"source": state["source"]})

