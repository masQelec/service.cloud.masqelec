"""Direct read-only ROM admission; no payload copy or content hash."""
import os
import re
from base64 import b64encode
import stat
from pathlib import Path

from . import gaming_navigation as nav, gaming_slot3_runtime as slot
from . import gaming_mixed as mixed, quiesce as q
from . import gaming_catalog as catalog, gaming_timing as timing, storage_retry
from . import gaming_direct_policy as policy, gaming_discs

# Descriptor-based and executable content needs a separately negotiated policy.
COMPLEX = frozenset(("cue", "gdi", "m3u", "ccd", "sh", "cia", "wux", "wad", "pak", "love", "p8", "m3u8", "toc", "mds", "hfe", "woz", "nib", "2mg", "mx1", "mx2"))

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
            and not policy.requires_policy(row)
            and policy.simple(row))

def document():
    result = nav.Store(nav.PROFILE).read()
    if not result or "resolver" not in result or "binding" not in result:
        raise mixed.Denied("NAVIGATION_UNAVAILABLE")
    return result

class Direct(mixed.Mixed):
    def __init__(self, boot):
        super().__init__(q.ROOT, nav.PROFILE, boot, None, receipts=receipts,
                         online=lambda _: {"route": "AVAILABLE" if storage_retry.link_available() else "UNAVAILABLE"})

    def policy(self):
        return policy.load(self.profile / nav.DIRECTORY)

    def view(self, session, *, create=False, extended=False):
        if extended not in (False, policy.CAPABILITY):
            raise mixed.Denied("EXTENSION_UNSUPPORTED")
        rules = self.policy()
        marker = rules["marker"] if extended and rules else None
        doc = document()
        generation = doc["manifest"]["generation"]
        with q._lock("admission", mixed.EXCLUSIVE, self.root):
            self.interface(session)
            old = q.read_state(self.root, mixed.VIEW)
            if old and (old.get("session"), old.get("boot")) == (session, self.boot):
                pin = self.pin(session)
                if pin["generation"] != generation:
                    raise mixed.Denied("NAVIGATION_CHANGED")
                if pin.get("extended", False) != extended or pin.get("policy") != marker:
                    raise mixed.Denied("CATALOG_PIN_CHANGED")
            elif create:
                pin = {"boot": self.boot, "session": session, "generation": generation,
                       "expires_at": self.clock() + mixed.VIEW_AGE, "extended": extended, "policy": marker}
                q.write_state(self.root, mixed.VIEW, pin)
            else:
                raise mixed.Denied("CATALOG_NOT_PINNED")
        groups = {}
        for gid, row in doc["index"]["games"].items():
            entry = policy.selection(doc, gid, rules) if extended else None
            declared = rules and gid in rules["body"]["games"]
            allowed = entry is not None or (not declared and eligible(row))
            extra = ({"format": row["format"], "romset": entry["romset"] if entry else None,
                      "content_set": entry is not None} if extended else {})
            groups.setdefault(row["platform"], {})[gid] = {
                "metadata": {"title": row["title"], "description": row["description"], **nav.editorial_fields(row)},
                "images": row["images"], "strategy": "REMOTE_READ" if allowed else None,
                "availability": "UNVERIFIED" if allowed else "PREPARATION_UNSUPPORTED", **extra}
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

    def row(self, request, doc=None, *, entry=None):
        doc = document() if doc is None else doc
        if (not nav.fullmatch(nav.PLATFORM, request["system"])
                or not re.fullmatch(r"gc-[a-f0-9]{32}", request["game"])):
            raise mixed.Denied("CLOUD_RESOURCE_UNVERIFIED")
        row = doc["index"]["games"].get(request["game"])
        if (request["library"] != nav.LIBRARY or request["generation"] != doc["manifest"]["generation"]
                or not row or row["platform"] != request["system"] or not (eligible(row) or entry is not None)):
            raise mixed.Denied("CLOUD_RESOURCE_UNVERIFIED")
        return row

    def selected_entry(self, request, doc, pin):
        if pin.get("extended") != policy.CAPABILITY:
            return None
        rules = self.policy()
        if (rules["marker"] if rules else None) != pin.get("policy"):
            raise mixed.Denied("CATALOG_PIN_CHANGED")
        if request["game"] not in doc["index"]["games"]:
            return None
        entry = policy.selection(doc, request["game"], rules)
        if rules and request["game"] in rules["body"]["games"] and entry is None:
            raise mixed.Denied("NAVIGATION_CHANGED")
        return entry

    def resource(self, request, doc=None):
        with timing.stage("catalogue"):
            doc = document() if doc is None else doc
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

    def remote_identity(self, source, expected_mount_id, *, read_limit=None):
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
                identity = [info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns, info.st_mtime_ns]
                if read_limit is None:
                    return identity
                if info.st_size > read_limit:
                    raise mixed.Denied("CONTENT_BUDGET")
                # Reopen through the already validated directory; compare the
                # opened file to the path-only descriptor before reading.
                with os.fdopen(os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                       dir_fd=fd), "rb") as stream:
                    opened = os.fstat(stream.fileno())
                    def stamp(st):
                        return [st.st_dev, st.st_ino, st.st_size, st.st_ctime_ns, st.st_mtime_ns]
                    if stamp(opened) != identity or self.mount_id(stream.fileno()) != mount_id:
                        raise mixed.Denied("MOUNT_CHANGED")
                    raw = stream.read(read_limit + 1)
                    if len(raw) != info.st_size or stamp(os.fstat(stream.fileno())) != identity:
                        raise mixed.Denied("CLOUD_RESOURCE_UNVERIFIED")
                return identity, raw
            finally:
                if leaf is not None:
                    os.close(leaf)
        finally:
            if fd is not None:
                os.close(fd)

    def content_resources(self, request, pin, *, verify_payload=True, expected=None, doc=None):
        with timing.stage("catalogue"):
            doc = document() if doc is None else doc
            entry = self.selected_entry(request, doc, pin)
            self.row(request, doc, entry=entry)
            if entry is None:
                raise mixed.Denied("PREPARATION_UNSUPPORTED")
        with timing.stage("route"):
            if self.online(self.root)["route"] == "UNAVAILABLE":
                raise mixed.Denied("OFFLINE")
        with timing.stage("receipts_before"):
            before = self.receipts()
            if expected is not None and before != expected:
                raise mixed.Denied("MOUNT_CHANGED")
        identities = []
        with timing.stage("fuse_identity"):
            for item in entry["files"]:
                self.check_cancel(request["reservation"])
                path = item["path"]
                if item["sha256"] is not None and verify_payload:
                    limit = policy.MAX_TECHNICAL if item["kind"] == "bios" else policy.MAX_DESCRIPTOR
                    identity, raw = self.remote_identity(self.mount / path, before[1]["id"], read_limit=limit)
                    if catalog.digest(raw) != item["sha256"]:
                        raise mixed.Denied("CLOUD_RESOURCE_UNVERIFIED")
                    if item["kind"] == "primary":
                        tracks = [r["path"] for r in entry["files"] if r["kind"] == "track"]
                        gaming_discs.verify_descriptor(path, tracks, raw)
                else:
                    identity = self.remote_identity(self.mount / path, before[1]["id"])
                if identity[2] != item["bytes"] or policy.revision(path, identity) != item["revision"]:
                    raise mixed.Denied("NAVIGATION_CHANGED")
                identities.append(identity)
        with timing.stage("receipts_after"):
            if before != self.receipts():
                raise mixed.Denied("MOUNT_CHANGED")
        digest = catalog.digest(catalog.encode([entry, identities]))
        return entry, digest, before

    def _prepare(self, session, request):
        rid = request["reservation"]
        with timing.stage("admission"):
            with q._lock("admission", mixed.EXCLUSIVE, self.root):
                self.interface(session)
                pin = self.pin(session)
                if pin["generation"] != request["generation"]:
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
            entry = doc = None
            if pin.get("extended") == policy.CAPABILITY:
                doc = document()
                entry = self.selected_entry(request, doc, pin)
            if entry is not None:
                entry, digest, receipt = self.content_resources(request, pin, doc=doc)
                primary = entry["files"][0]
                prepared = {"source": str(self.mount / primary["path"]), "bytes": primary["bytes"],
                            "content_digest": digest, "content_set": True}
            else:
                if not pin.get("extended"):
                    rules = self.policy()
                    if rules and request["game"] in rules["body"]["games"]:
                        raise mixed.Denied("EXTENSION_UNSUPPORTED")
                source, identity, receipt = self.resource(request, doc)
                prepared = {"source": source, "bytes": identity[2], "identity": identity}
            with timing.stage("commit"):
                with q._lock("admission", mixed.EXCLUSIVE, self.root):
                    self.interface(session)
                    if self.pin(session) != pin:
                        raise mixed.Denied("NAVIGATION_CHANGED")
                    self.check_cancel(rid)
                    state.update(state="PREPARED", strategy="REMOTE_READ", receipt=receipt, **prepared,
                                 expires_at=self.clock() + mixed.PREPARED_AGE)
                    q.write_state(self.root, mixed.GAME, state)
            return self.result(state)
        except BaseException:
            with q._lock("admission", mixed.EXCLUSIVE, self.root):
                self.retire(state, "CANCELLED")
            raise

    def result(self, state):
        result = super().result(state)
        if state.get("content_set"):
            result.update(content_set=True, content_digest=state["content_digest"])
        return result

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
            offer = {"source": state["source"]}
            if state.get("content_set"):
                entry, digest, _ = self.content_resources(state, self.pin(session),
                    verify_payload=False, expected=state["receipt"])
                if digest != state["content_digest"]:
                    raise mixed.Denied("CLOUD_RESOURCE_UNVERIFIED")
                files = [{**item, "strategy": "LOCAL_TECHNICAL" if item["kind"] == "bios"
                          else "REMOTE_READ"} for item in entry["files"]]
                offer.update(mode="DIRECT_CONTENT", romset=entry["romset"], files=files,
                             entrypoint=entry["files"][0]["path"])
            else:
                pin = self.pin(session)
                if pin.get("extended") == policy.CAPABILITY:
                    self.selected_entry(state, document(), pin)
                else:
                    rules = self.policy()
                    if rules and state["game"] in rules["body"]["games"]:
                        raise mixed.Denied("EXTENSION_UNSUPPORTED")
                self.row(state)
                before = self.receipts()
                if (before != state["receipt"] or
                        self.remote_identity(Path(state["source"]), before[1]["id"]) != state["identity"] or
                        self.receipts() != before):
                    raise mixed.Denied("CLOUD_RESOURCE_UNVERIFIED")
            observed = self.probe()
            with q._lock("admission", mixed.EXCLUSIVE, self.root):
                self.interface(session)
                return self._control(op, session, rid, observed, offer=offer)

