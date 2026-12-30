"""Direct read-only ROM admission, with explicitly negotiated arcade backing."""
import os
import re
from base64 import b64encode
from contextlib import contextmanager, ExitStack
import stat
from pathlib import Path

from . import gaming_navigation as nav, gaming_slot3_runtime as slot
from . import gaming_mixed as mixed, quiesce as q
from . import gaming_catalog as catalog, gaming_timing as timing, storage_retry
from . import gaming_direct_policy as policy, gaming_discs
from . import gaming_arcade_cache as arcade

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

    def native_candidate(self):
        # The daemon's pilot factory and lab fixtures reuse this shared lane;
        # the caller is responsible for capability admission.
        from . import gaming_native_runtime, gaming_arcade_runtime
        worker = gaming_arcade_runtime.active()
        if worker is None:
            raise mixed.Denied("NATIVE_CAPABILITY_UNAVAILABLE")
        return gaming_native_runtime.NativeOwner(self, document=document, worker=worker, require_native_view=True)

    def serve_projection(self, rid, ready):
        state = q.read_state(self.root, mixed.GAME)
        if state and state.get("native") and state["reservation"] == rid:
            from . import gaming_native_runtime
            return gaming_native_runtime.serve(self, state, ready, document)
        return super().serve_projection(rid, ready)

    def policy(self):
        return policy.load(self.profile / nav.DIRECTORY)

    def view(self, session, *, create=False, extended=False):
        if extended not in (False, policy.CAPABILITY, arcade.PIN_MODE):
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
            # Native selection is not granted by any legacy mixed extension.
            if row["format"] == "native":
                continue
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
                or not row or row["platform"] != request["system"] or row["format"] == "native"
                or not (eligible(row) or entry is not None)):
            raise mixed.Denied("CLOUD_RESOURCE_UNVERIFIED")
        return row

    def selected_entry(self, request, doc, pin):
        if pin.get("extended") not in (policy.CAPABILITY, arcade.PIN_MODE):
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

    def remote_identity(self, source, expected_mount_id, *, read_limit=None, allow_empty=False):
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
                    if not stat.S_ISREG(info.st_mode) or info.st_dev != device or (info.st_size == 0 and not allow_empty):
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

    @contextmanager
    def remote_stream(self, source, expected_mount_id, expected_identity):
        """Sequential access through fresh, fenced openat traversal, never a path reopen."""
        parts = source.relative_to(self.mount).parts
        if not parts or any(part in (".", "..") for part in parts):
            raise mixed.Denied("CLOUD_RESOURCE_UNVERIFIED")
        flags = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW
        fd = os.open(self.mount, flags)
        try:
            device = os.fstat(fd).st_dev
            if self.mount_id(fd) != expected_mount_id:
                raise mixed.Denied("MOUNT_CHANGED")
            for part in parts[:-1]:
                child = os.open(part, flags, dir_fd=fd)
                os.close(fd)
                fd = child
                if os.fstat(fd).st_dev != device or self.mount_id(fd) != expected_mount_id:
                    raise mixed.Denied("MOUNT_CHANGED")
            leaf = os.open(parts[-1], os.O_PATH | os.O_NOFOLLOW, dir_fd=fd)
            try:
                info = os.fstat(leaf)
                if (not stat.S_ISREG(info.st_mode) or info.st_dev != device
                        or arcade.stamp(info) != expected_identity or self.mount_id(leaf) != expected_mount_id):
                    raise mixed.Denied("MOUNT_CHANGED")
                with os.fdopen(os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                       dir_fd=fd), "rb") as stream:
                    if (arcade.stamp(os.fstat(stream.fileno())) != expected_identity
                            or self.mount_id(stream.fileno()) != expected_mount_id):
                        raise mixed.Denied("MOUNT_CHANGED")
                    yield stream
                    if arcade.stamp(os.fstat(stream.fileno())) != expected_identity:
                        raise mixed.Denied("MOUNT_CHANGED")
            finally:
                os.close(leaf)
        finally:
            os.close(fd)

    def content_resources(self, request, pin, *, verify_payload=True, expected=None, doc=None,
                          activity=lambda: None):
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
                activity()
        with timing.stage("receipts_after"):
            if before != self.receipts():
                raise mixed.Denied("MOUNT_CHANGED")
        digest = catalog.digest(catalog.encode([entry, identities]))
        return entry, digest, before

    def prepare(self, session, request):
        from . import gaming_arcade_runtime as runtime
        rid = request["reservation"]
        # The ordinary path retains its old handler and response shape.
        with q._lock("admission", mixed.EXCLUSIVE, self.root):
            view = q.read_state(self.root, mixed.VIEW)
            old = q.read_state(self.root, mixed.GAME)
            retired = q.read_state(self.root, "mixed-retired-" + rid)
            if old and old.get("native"):
                raise mixed.Denied("RESERVATION_ACTIVE")
            if retired and retired.get("native"):
                raise mixed.Denied("RESERVATION_RETIRED")
            if old and old.get("arcade_cache"):
                self.interface(session)
                if not runtime.same(old, request, session, self.boot):
                    raise mixed.Denied("RESERVATION_ACTIVE")
                return self.result(runtime.expire(self, old))
            if retired and retired.get("arcade_cache"):
                self.interface(session)
                if not runtime.same(retired, request, session, self.boot):
                    raise mixed.Denied("RESERVATION_RETIRED")
                return self.arcade_terminal(retired)
        if (not view or view.get("extended") != arcade.PIN_MODE
                or request["system"] not in policy.ARCADE):
            return super().prepare(session, request)
        worker = runtime.active()
        if worker is None:
            raise mixed.Denied("EXTENSION_UNSUPPORTED")
        if worker.busy():
            raise BlockingIOError("Arcade worker busy")
        # Transfer this flock to the worker before acknowledging PREPARING.
        with ExitStack() as stack:
            stack.enter_context(q._lock("mixed-work", mixed.EXCLUSIVE, self.root))
            with q._lock("admission", mixed.EXCLUSIVE, self.root):
                self.interface(session)
                if not q.download_launch_ready(self.root, self.boot, session):
                    raise mixed.Denied("DOWNLOAD_PAUSE_REQUIRED")
                pin = self.pin(session)
                if pin.get("extended") != arcade.PIN_MODE or pin["generation"] != request["generation"]:
                    raise mixed.Denied("NAVIGATION_CHANGED")
                if q.read_state(self.root, mixed.GAME):
                    raise mixed.Denied("RESERVATION_ACTIVE")
                if q.read_state(self.root, "mixed-retired-" + rid):
                    raise mixed.Denied("RESERVATION_RETIRED")
                if any(path.name.startswith(arcade.LEASE_PREFIX) for path in self.root.iterdir()):
                    raise mixed.Denied("TECHNICAL_RESOURCES_UNVERIFIED")
                state = runtime.initial({key: request[key] for key in mixed.FIELDS["prepare"]},
                                        self.clock())
                state.update(boot=self.boot, session=session)
                q.write_state(self.root, mixed.GAME, state)
            fence = stack.pop_all()
            try:
                worker.submit(self, state, pin, fence)
            except BaseException:
                # No worker started. Retire under the same reservation fence.
                try:
                    with q._lock("admission", mixed.EXCLUSIVE, self.root):
                        self.retire(state, "FAILED", reason="CACHE_IO_FAILED")
                finally:
                    fence.close()
                raise
            return self.result(state)

    @staticmethod
    def arcade_terminal(record):
        return {key: record[key] for key in ("result", "boot", "session", "reservation",
                "library", "generation", "system", "game", "reason") if key in record}

    def retire(self, state, result, *, reason=None):
        if not state.get("arcade_cache"):
            return super().retire(state, result)
        if result == "CANCELLED" and state.get("failure_reason"):
            result, reason = "FAILED", state["failure_reason"]
        record = {key: state[key] for key in mixed.FIELDS["prepare"]}
        record.update(boot=self.boot, session=state["session"], result=result, arcade_cache=True)
        if reason:
            record["reason"] = reason
        q.write_state(self.root, "mixed-retired-" + state["reservation"], record)
        (self.root / mixed.GAME).unlink()

    def arcade_offer(self, state, entry, backing):
        expected = [item["path"] for item in arcade.selected(entry)]
        if [item["path"] for item in backing] != expected or not expected:
            raise mixed.Denied("CACHE_INTEGRITY_FAILED")
        if arcade.cache_digest(state, backing) != state["cache_digest"]:
            raise mixed.Denied("CACHE_INTEGRITY_FAILED")
        local = arcade.Cache(self.profile)
        objects = {item["path"]: item["backing"] for item in backing}
        files = []
        for item in entry["files"]:
            row = {**item, "strategy": "LOCAL_TECHNICAL" if item["kind"] == "bios" else "REMOTE_READ"}
            if item["path"] in objects:
                info = objects[item["path"]]
                if local.object_info(info["sha256"], item["bytes"]) != info:
                    raise mixed.Denied("CACHE_INTEGRITY_FAILED")
                row["backing"] = info
            files.append(row)
        return {"source": str(self.mount / entry["files"][0]["path"]), "mode": "DIRECT_CONTENT",
                "romset": entry["romset"], "files": files, "entrypoint": entry["files"][0]["path"]}

    def arcade_offer_limit(self, state, offer):
        from . import gaming_ipc
        # Reserve enough space for every legal request ID, response envelope
        # and a future monotonic expiration number. Never truncate a closure.
        response = {"version": mixed.VERSION, **self.result({**state, "state": "OFFERED",
                    "expires_at": 99999999999999999999}), **offer}
        envelope = {"transport": gaming_ipc.VERSION, "id": "\x00" * 64, "response": response}
        if len(gaming_ipc.encode(envelope)) > gaming_ipc.MAX_CONTROL:
            raise mixed.Denied("RESPONSE_LIMIT")

    def _prepare(self, session, request):
        rid = request["reservation"]
        with timing.stage("admission"):
            with q._lock("admission", mixed.EXCLUSIVE, self.root):
                self.interface(session)
                if not q.download_launch_ready(self.root, self.boot, session):
                    raise mixed.Denied("DOWNLOAD_PAUSE_REQUIRED")
                pin = self.pin(session)
                if pin["generation"] != request["generation"]:
                    raise mixed.Denied("NAVIGATION_CHANGED")
                if q.read_state(self.root, "mixed-retired-" + rid):
                    raise mixed.Denied("RESERVATION_RETIRED")
                old = q.read_state(self.root, mixed.GAME)
                if old:
                    if old.get("native"):
                        raise mixed.Denied("RESERVATION_ACTIVE")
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
            if pin.get("extended") in (policy.CAPABILITY, arcade.PIN_MODE):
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
        if state.get("arcade_cache"):
            if state["state"] == "PREPARING":
                result["progress"] = state["progress"]
            if "cache_digest" in state:
                result["cache_digest"] = state["cache_digest"]
        return result

    def release_content(self, state):
        if state.get("arcade_cache"):
            arcade.release(self.root, self.profile, state)
        elif not state.get("direct"):
            super().release_content(state)

    def _control(self, op, session, rid, observed=None, restored=None, offer=None):
        from . import gaming_arcade_runtime as runtime
        state = q.read_state(self.root, mixed.GAME)
        retired = q.read_state(self.root, "mixed-retired-" + rid)
        if (state and state.get("native") or retired and retired.get("native")):
            raise mixed.Denied("EXTENSION_UNSUPPORTED")
        if retired and retired.get("arcade_cache") and (not state or state["reservation"] != rid):
            if (retired["session"], retired["boot"]) != (session, self.boot):
                raise mixed.Denied("RESERVATION_UNKNOWN")
            return self.arcade_terminal(retired)
        if state and state.get("arcade_cache") and (state["session"], state["boot"], state["reservation"]) == (session, self.boot, rid):
            if op == "status":
                return self.result(runtime.expire(self, state))
            if op == "attach":
                # Consumer verifies whole bytes before starting; Cloud checks
                # the retained lease and immutable local identities again.
                backing, sizes = arcade.load_lease(self.root, state)
                local = arcade.Cache(self.profile)
                for item in backing:
                    info = item["backing"]
                    if local.object_info(info["sha256"], sizes[item["path"]]) != info:
                        raise mixed.Denied("CACHE_INTEGRITY_FAILED")
        result = super()._control(op, session, rid, observed, restored, offer)
        if state and state.get("arcade_cache") and result["result"] in ("CANCELLED", "RELEASED", "FAILED"):
            record = q.read_state(self.root, "mixed-retired-" + rid)
            return self.arcade_terminal(record)
        return result

    def control(self, op, session, rid):
        if op != "handoff":
            return super().control(op, session, rid)
        with q._lock("mixed-work", mixed.EXCLUSIVE, self.root):
            state = q.read_state(self.root, mixed.GAME)
            if not state or (state["session"], state["boot"], state["reservation"]) != (session, self.boot, rid):
                with q._lock("admission", mixed.EXCLUSIVE, self.root):
                    self.interface(session)
                    return self._control(op, session, rid)
            if state.get("native"):
                raise mixed.Denied("EXTENSION_UNSUPPORTED")
            if state["state"] != "PREPARED" or self.result(state)["result"] != "PREPARED":
                raise mixed.Denied("PREPARATION_EXPIRED" if state["state"] == "PREPARED"
                                   else "RESERVATION_NOT_PREPARED")
            offer = {} if state.get("arcade_cache") else {"source": state["source"]}
            if state.get("content_set"):
                entry, digest, _ = self.content_resources(state, self.pin(session),
                    verify_payload=False, expected=state["receipt"])
                if digest != state["content_digest"]:
                    raise mixed.Denied("CLOUD_RESOURCE_UNVERIFIED")
                files = [{**item, "strategy": "LOCAL_TECHNICAL" if item["kind"] == "bios"
                          else "REMOTE_READ"} for item in entry["files"]]
                offer.update(mode="DIRECT_CONTENT", romset=entry["romset"], files=files,
                             entrypoint=entry["files"][0]["path"])
                if state.get("arcade_cache"):
                    backing, sizes = arcade.load_lease(self.root, state)
                    if sizes != {item["path"]: item["bytes"] for item in arcade.selected(entry)}:
                        raise mixed.Denied("CACHE_INTEGRITY_FAILED")
                    offer = self.arcade_offer(state, entry, backing)
                    self.arcade_offer_limit(state, offer)
            else:
                pin = self.pin(session)
                if pin.get("extended") in (policy.CAPABILITY, arcade.PIN_MODE):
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

