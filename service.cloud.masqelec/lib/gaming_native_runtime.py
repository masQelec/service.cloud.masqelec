"""G8 candidate: native ownership of the existing mixed GAME journal.

The public capability remains HOLD. No alternate daemon, socket or journal.
Only the existing projection service can serve a native worker.
"""
from contextlib import ExitStack
import fcntl
import os
import stat
from pathlib import Path
import subprocess

from . import gaming_mixed as mixed, quiesce as q
from . import gaming_native_protocol as protocol, gaming_native_tree as tree
from . import gaming_native_catalog as nc, gaming_navigation as nav
from . import gaming_native_attach as attachment
from . import gaming_catalog as catalog, gaming_native_navigation as nn, gaming_timing as timing
from . import native_port_manifest as native
from .rclone_two_mount_journal import _private_dir

PHASES = ("PREPARING", "PREPARED", "OFFERED", "RUNNING")
LEASE = 120
PREPARE_TIMEOUT = 90
STALL_TIMEOUT = 30
CACHE = "native-tree-cache-v1"
PILOT_RESERVE = 2 * 1024**3


def require(ok, reason="NATIVE_RESERVATION_UNVERIFIED"):
    if not ok:
        raise mixed.Denied(reason)


def same(state, request):
    return bool(state and state.get("native") and
                protocol.squash(state) == protocol.squash(request) and
                all(state.get(k) == request[k] for k in protocol.IDENTITY))


class OrderlyRelease(mixed.Denied):
    """The owner proved game exit; worker reads must stop, not resume."""


def release_proven(owner, current, state):
    """Consume only the owner's atomic exit/revocation record for this lane."""
    try:
        if not (same(current, state) and protocol.squash(state)
                and current["boot"] == owner.boot
                and current["state"] == "RUNNING"
                and current.get("native_revoked") is True
                and current["squashfs_digest"] == state["squashfs_digest"]
                and current["receipt"] == state["receipt"]):
            return False
        proof = current["native_release_proof"]
        invocation = current["invocation"]
        if not (isinstance(invocation, str) and len(invocation) == 32
                and invocation != "0"*32
                and all(c in "0123456789abcdef" for c in invocation)):
            return False
        at = proof["verified_at"]
        return (type(at) in (int, float) and 0 <= at < current["expires_at"]
                and at <= owner.clock()
                and proof == dict(boot=current["boot"], reservation=current["reservation"],
                    invocation=invocation, exit_invocation=proof["exit_invocation"],
                    verified_at=at, operation="release")
                and proof["exit_invocation"] in ("", invocation))
    except (ValueError, KeyError, TypeError, AttributeError):
        return False


def selection(request, doc):
    raw = nc.authenticated_embedded(doc)
    require(raw is not None, "NATIVE_SELECTION_UNVERIFIED")
    selected = tree.Selection(raw, doc["manifest"], nav.navigation_key())
    require(doc["manifest"]["generation"] == request["generation"]
            and doc["manifest"]["library"] == request["library"], "NATIVE_SELECTION_UNVERIFIED")
    selected.check(request["native"])
    require(protocol.squash(request) or max(x.get("bytes", 0) for x in selected.port["entries"]) <= tree.CACHE_MAX,
            "NATIVE_CACHE_LIMIT")
    return selected


def descriptor_from_mountinfo(raw, root, source, identity):
    # Reject aliases and descendants as well as overmounts of the target.
    found = []
    for line in raw.splitlines():
        left, sep, right = line.partition(" - ")
        f, fs = left.split(), right.split()
        require(sep and len(f) >= 6 and len(fs) >= 3, "NATIVE_PROJECTION_UNVERIFIED")
        if f[4] == root or f[4].startswith(root + "/") or fs[1] == source:
            found.append((f, fs))
    require(len(found) == 1, "NATIVE_PROJECTION_UNVERIFIED")
    f, fs = found[0]
    require(f[4] == root and f[3] == "/" and fs[1] == source
            and fs[0].startswith("fuse") and f[0].isdigit() and int(f[0]) > 0
            and {"ro", "noexec", "nosuid", "nodev"} <= set(f[5].split(",")),
            "NATIVE_PROJECTION_UNVERIFIED")
    return {"root": root, "mount_id": int(f[0]), "integrity": "FILE_SHA256",
            "readonly": True, "noexec": True, "nosuid": True, "nodev": True,
            "resource_revision": identity["resource_revision"],
            "manifest_digest": identity["manifest_digest"]}


def descriptor(owner, state):
    if protocol.squash(state):
        from . import gaming_squashfs_runtime as sr
        return sr.descriptor(owner, state)
    rid = state["reservation"]
    require(not owner.projector.faulted(rid), "NATIVE_PROJECTION_UNVERIFIED")
    _private_dir(owner.root)
    root = str(owner.projector.path(rid))
    source = owner.projector.identity(rid)
    return descriptor_from_mountinfo(Path("/proc/self/mountinfo").read_text(),
                                     root, source, state["native"])


def response(state, result=None):
    value = {"result": result or state["state"], "extensions": protocol.extensions(state),
             **{k: state[k] for k in protocol.IDENTITY}}
    if value["result"] in ("PREPARED", "OFFERED", "RUNNING"):
        value.update(strategy="REMOTE_READ", bytes=state["bytes"], expires_at=state["expires_at"])
        if value["result"] in ("OFFERED", "RUNNING"):
            value["native_projection"] = state["native_projection"]
    return value


class NativeOwner:
    """Candidate controller for direct Mixed; invoked only by joint lab tests."""
    def __init__(self, owner, *, document, select=selection, mount_descriptor=descriptor, worker=None, attach_proof=attachment.prove, require_native_view=False):
        self.owner, self.document = owner, document
        self.select, self.descriptor = select, mount_descriptor
        self.root = owner.root
        self.worker = worker
        self.attach_proof = attach_proof
        self.require_native_view = require_native_view

    def lock(self, name):
        return q._lock(name, mixed.EXCLUSIVE, self.root)

    def state(self):
        return q.read_state(self.root, mixed.GAME)

    def write(self, state):
        q.write_state(self.root, mixed.GAME, state)

    def authorize(self, request, *, recovery=False, expired=False):
        protocol.validate(request)
        require(request["boot"] == self.owner.boot, "BOOT_MISMATCH")
        self.owner.interface(request["session"], recovery=recovery)
        if not recovery:
            pin = self.owner.pin(request["session"], expired=expired)
            require(pin["generation"] == request["generation"], "NAVIGATION_CHANGED")
            if self.require_native_view:
                require(pin.get("native_selection") == request["native"],
                        "NATIVE_SELECTION_UNVERIFIED")
            return pin

    def view_candidate(self, session):
        """Add only the authenticated native row to the existing extended pin.

        Internal E2 fixture builder; public view negotiation remains HOLD.
        No implicit change of legacy view mode or policy.
        """
        with self.lock("admission"):
            self.owner.interface(session)
            pin = self.owner.pin(session)
            require(bool(pin.get("extended")), "EXTENSION_UNSUPPORTED")
        doc = self.document()
        raw = nc.authenticated_embedded(doc)
        require(raw is not None, "NATIVE_SELECTION_UNVERIFIED")
        selected = tree.Selection(raw, doc["manifest"], nav.navigation_key())
        port = selected.port
        gid = nn.game_id(doc["manifest"]["library"], port["port_id"], port["variant"])
        base = self.owner.view(session, extended=pin["extended"])
        require(base["generation"] == pin["generation"] == doc["manifest"]["generation"]
                and base["library"] == doc["manifest"]["library"])
        row = doc["index"]["games"][gid]
        ports = dict(base["platforms"].get("ports", {}))
        require(gid not in ports)
        ports[gid] = {"metadata":{"title":row["title"], "description":row["description"],
                                   **nav.editorial_fields(row)}, "images":row["images"],
                      "strategy":"REMOTE_READ", "availability":"UNVERIFIED",
                      "format":"native", "romset":None, "content_set":False}
        view = {"library":base["library"], "generation":base["generation"],
                "platforms":dict(base["platforms"], ports=ports)}
        digest = catalog.digest(catalog.encode(view))
        with self.lock("admission"):
            self.owner.interface(session)
            require(self.owner.pin(session) == pin, "NAVIGATION_CHANGED")
            if self.require_native_view:
                current = {"native_selection": selected.identity, "native_digest": digest}
                if any(pin.get(k) != v for k,v in current.items()):
                    require(self.state() is None, "RESERVATION_ACTIVE")
                    require("native_selection" not in pin and "native_digest" not in pin,
                            "CATALOG_PIN_CHANGED")
                    q.write_state(self.root, mixed.VIEW, dict(pin, **current))
        return {**view, "digest":digest,
                "expires_at":base["expires_at"], "storage":base["storage"]}

    def terminal(self, state, result):
        # Caller holds mixed-work and admission, and has proved absence.
        record = response(state, result)
        if protocol.squash(state) and state.get("native_failure"):
            record["reason"] = state["native_failure"]
        q.write_state(self.root, "mixed-retired-" + state["reservation"], record)
        (self.root / mixed.GAME).unlink()
        return record

    def cleanup(self, state):
        rid = state["reservation"]
        if state.get("native_start_attempted"):
            self.owner.projector.stop(rid)
        require(self.owner.projector.absent(rid), "NATIVE_RECOVERY_PENDING")

    def _preparing(self, request, stopping=lambda: False):
        state = self.state()
        require(same(state, request) and state["state"] == "PREPARING"
                and not state.get("native_revoked") and not stopping()
                and self.owner.clock() < state["prepare_deadline"],
                "PREPARATION_CANCELLED")
        return state

    def prepare(self, request):
        rid = request["reservation"]
        # Replay/status need not wait for a long-running systemd start.
        with self.lock("admission"):
            self.authorize(request)
            old = self.state()
            if old:
                require(same(old, request), "RESERVATION_ACTIVE")
                return self.status(old)
            retired = q.read_state(self.root, "mixed-retired-" + rid)
            if retired:
                require(same(retired, request), "RESERVATION_RETIRED")
                return retired
        with ExitStack() as stack:
            stack.enter_context(self.lock("mixed-work"))
            with self.lock("admission"):
                pin = self.authorize(request)
                require(q.download_launch_ready(self.root, self.owner.boot, request["session"]),
                        "DOWNLOAD_PAUSE_REQUIRED")
                require(self.state() is None, "RESERVATION_ACTIVE")
                require(not q.read_state(self.root, "mixed-retired-" + rid), "RESERVATION_RETIRED")
                require(self.owner.can_project(), "NATIVE_PROJECTION_UNVERIFIED")
                state = {k: request[k] for k in protocol.IDENTITY}
                state.update(state="PREPARING", projected=True, direct=True,
                             prepare_deadline=self.owner.clock() + PREPARE_TIMEOUT,
                             native_view_required=self.require_native_view)
                if protocol.squash(request):
                    from . import gaming_squashfs_runtime as sr
                    state.update(native_transport=protocol.SQUASHFS,
                                 prepare_deadline=self.owner.clock() + sr.PREPARE_TIMEOUT)
                self.write(state)
            if self.worker is None:
                # Synchronous path reserved for deterministic unit fixtures.
                return self._finish(request, pin, lambda: False)
            fence = stack.pop_all()
            try:
                # Take the initial reply before the worker can publish progress
                # with a descriptor not yet present in this PREPARING snapshot.
                initial = self.reply(state)
                self.worker.submit_job(lambda stopping: self._background(request, pin, stopping), fence)
            except BaseException:
                # No worker took ownership; retain journal if absence uncertain.
                try:
                    if self.owner.projector.absent(rid):
                        with self.lock("admission"):
                            require(same(self.state(), request))
                            self.terminal(state, "CANCELLED")
                finally:
                    fence.close()
                raise
            return initial

    def _background(self, request, pin, stopping):
        try:
            self._finish(request, pin, stopping)
        except (OSError, ValueError, KeyError, TypeError, ImportError, RuntimeError, subprocess.SubprocessError):
            # Durable state is the truth. No unhandled worker exception or
            # synthetic terminal ACK; status/reconcile observes the journal.
            return

    def _admission_wait(self):
        # Only the background worker or synchronous lab fixture waits here.
        # No IPC status/cancel handler waits for mixed-work while PREPARING.
        return q._lock("admission", fcntl.LOCK_EX, self.root)

    def _finish(self, request, pin, stopping):
        rid = request["reservation"]
        attempted = False
        try:
            self._preparing(request, stopping)
            require(self.owner.projector.absent(rid), "NATIVE_RECOVERY_PENDING")
            selected = self.select(request, self.document())
            if protocol.squash(request):
                from . import gaming_squashfs_runtime as sr
                bound = sr.bind(self.owner, request, selected)
                body = native.decode(bound.body)
                policy = sr.cache_policy.read(self.owner.profile)
                require(body["image"]["bytes"] <= policy["budget"], "USB_REQUIRED")
                extra = {"squashfs_digest": native.sha(bound.descriptor),
                         "squashfs_image": body["image"]["path"],
                         "squashfs_size": body["image"]["bytes"],
                         "squashfs_verity": body["verity"], "squashfs_cache_policy": policy}
            else:
                extra = {}
            require(self.owner.online(self.root)["route"] == "AVAILABLE", "OFFLINE")
            receipt = self.owner.receipts()
            with self._admission_wait():
                state = self._preparing(request, stopping)
                require(self.authorize(request) == pin)
                require(q.download_launch_ready(self.root, self.owner.boot, request["session"]),
                        "DOWNLOAD_PAUSE_REQUIRED")
                state.update(receipt=receipt, bytes=selected.port["data_bytes"], native_start_attempted=True, **extra)
                self.write(state)
            attempted = True
            self._preparing(request, stopping)
            if protocol.squash(request):
                def cancelled():
                    try:
                        self._preparing(request, stopping)
                        return False
                    except ValueError:
                        return True
                self.owner.projector.start(rid, cancelled=cancelled)
            else:
                self.owner.projector.start(rid)
            proof = self.descriptor(self.owner, state)
            with self._admission_wait():
                current = self._preparing(request, stopping)
                require(self.authorize(request) == pin and current == state)
                require(self.owner.receipts() == receipt, "MOUNT_CHANGED")
                require(self.descriptor(self.owner, state) == proof, "NATIVE_PROJECTION_UNVERIFIED")
                state.update(state="PREPARED", expires_at=self.owner.clock() + LEASE,
                             native_projection=proof)
                self.write(state)
                return self.reply(state)
        except (OSError, ValueError, KeyError, TypeError, ImportError, RuntimeError, subprocess.SubprocessError) as error:
            with self._admission_wait():
                state = self.state()
                require(same(state, request))
                if protocol.squash(state):
                    from . import gaming_squashfs_runtime as sr
                    state["native_failure"] = sr.failure(error)
                state["native_revoked"] = True
                self.write(state)
            # Never stop a projection whose absence was not proved before
            # start. A revoked journal fences that uncertain identity.
            if attempted:
                self.cleanup(state)
            else:
                require(self.owner.projector.absent(rid), "NATIVE_RECOVERY_PENDING")
            with self._admission_wait():
                require(same(self.state(), request))
                self.terminal(state, "CANCELLED")
            raise

    def reply(self, state, result=None):
        value = response(state, result)
        if protocol.squash(state):
            from . import gaming_squashfs_runtime as sr
            value["progress"] = sr.progress(self.root, state)
        return value

    def status(self, state):
        require(not state.get("native_revoked"), "NATIVE_RECOVERY_PENDING")
        if state["state"] in ("PREPARED", "OFFERED", "RUNNING"):
            require(self.descriptor(self.owner, state) == state["native_projection"],
                    "NATIVE_PROJECTION_UNVERIFIED")
            require(self.owner.clock() < state["expires_at"], "NATIVE_RESERVATION_UNVERIFIED")
        return self.reply(state)

    def control(self, request):
        op, rid = request["operation"], request["reservation"]
        if op in ("status", "cancel"):
            with self.lock("admission"):
                self.authorize(request, expired=True)
                pending = self.state()
                if pending and pending["reservation"] == rid and pending["state"] == "PREPARING":
                    require(same(pending, request))
                    if op == "cancel" or self.owner.clock() >= pending["prepare_deadline"]:
                        pending["native_revoked"] = True
                        self.write(pending)
                    if not pending.get("native_revoked"):
                        return self.reply(pending)
                    # If the shared lane is active, only its owner may retire.
                    # If it died, fall through on cancel to reconciled cleanup.
                    if op == "status" or (self.worker is not None and self.worker.busy()):
                        return {**self.reply(pending, "BLOCKED"), "reason":"NATIVE_RECOVERY_PENDING"}
        with self.lock("mixed-work"):
            with self.lock("admission"):
                self.authorize(request, recovery=op == "reconcile", expired=op != "handoff")
                state = self.state()
                if not state or state["reservation"] != rid:
                    record = q.read_state(self.root, "mixed-retired-" + rid)
                    require(same(record, request), "RESERVATION_UNKNOWN")
                    return record
                require(same(state, request))
                phase = state["state"]
                if op == "status" and phase != "RUNNING":
                    return self.status(state)
            with timing.stage("game-unit"):
                observed = self.owner.probe()
            restored = self.owner.recovery() if op == "reconcile" else None
            attached = None
            if op in ("attach", "status") and observed[0] == "RUNNING" and phase in ("OFFERED", "RUNNING"):
                with timing.stage("attachment"):
                    attached = self.attach_proof(self.owner, state, observed)
            with self.lock("admission"):
                self.authorize(request, recovery=op == "reconcile", expired=op != "handoff")
                require(self.state() == state)
                if op in ("handoff", "attach", "status"):
                    require(not state.get("native_revoked"), "NATIVE_RECOVERY_PENDING")
                    with timing.stage("projection"):
                        proof = self.descriptor(self.owner, state)
                    require(proof == state["native_projection"], "NATIVE_PROJECTION_UNVERIFIED")
                    require(self.owner.clock() < state["expires_at"])
                    with timing.stage("receipts"):
                        require(self.owner.receipts() == state["receipt"], "MOUNT_CHANGED")
                    if op == "handoff":
                        require(phase == "PREPARED" and observed[0] == "EXITED")
                        state.update(state="OFFERED", previous_invocation=observed[1])
                    else:
                        require(phase in ("OFFERED", "RUNNING") and observed[0] == "RUNNING"
                                and observed[1] != state["previous_invocation"]
                                and (phase == "OFFERED" or observed[1] == state["invocation"]),
                                "GAME_INSTANCE_UNVERIFIED")
                        require(op != "status" or phase == "RUNNING")
                        require(attached is not None, "GAME_INSTANCE_UNVERIFIED")
                        if phase == "RUNNING":
                            require(attached == state["native_attachment"], "GAME_INSTANCE_UNVERIFIED")
                        state.update(state="RUNNING", invocation=observed[1], native_attachment=attached)
                    state["expires_at"] = self.owner.clock() + LEASE
                    with timing.stage("journal"):
                        self.write(state)
                    return self.reply(state)
                if op == "release":
                    require(phase == "RUNNING" and observed[0] == "EXITED"
                            and observed[1] in ("", state["invocation"]), "GAME_EXIT_UNVERIFIED")
                elif op == "reconcile":
                    current = self.owner.interface(request["session"], recovery=True)
                    require(restored and restored != current["kodi_invocation"]
                            and observed[0] == "EXITED", "GAME_EXIT_UNVERIFIED")
                elif op == "cancel":
                    # OFFERED is only an offer, not an attached consumer. A
                    # fresh EXITED proof includes empty cgroup/no pending job,
                    # even if a failed launch created a new invocation.
                    require(phase in ("PREPARING", "PREPARED", "OFFERED")
                            and observed[0] == "EXITED"
                            and not state.get("invocation") and not state.get("native_attachment"),
                            "GAME_EXIT_UNVERIFIED")
                else:
                    require(False)
                # Only release already proved EXITED for the exact invocation.
                # Publish that proof atomically with revocation, before stop.
                # Do not let a second proof in the stopping worker race systemd.
                if op == "release" and protocol.squash(state):
                    state["native_release_proof"] = dict(
                        boot=state["boot"], reservation=rid, invocation=state["invocation"],
                        exit_invocation=observed[1], verified_at=self.owner.clock(),
                        operation="release")
                # Revoke worker reads first. Do not lose the old state needed
                # for recovery if the projection cannot be removed.
                state["native_revoked"] = True
                self.write(state)
            self.cleanup(state)
            with self.lock("admission"):
                require(self.state() == state)
                return self.terminal(state, "RELEASED" if op != "cancel" and phase in ("OFFERED", "RUNNING") else "CANCELLED")


def guard(owner, state, *, read=False):
    current = q.read_state(owner.root, mixed.GAME)
    if release_proven(owner, current, state):
        # Still a denial for every reader and every caller. Only the SquashFS
        # worker's terminal diagnostic classification handles this subtype.
        raise OrderlyRelease("NATIVE_ORDERLY_RELEASE")
    require(same(current, state) and not current.get("native_revoked")
            and current["state"] in PHASES)
    require(state["boot"] == owner.boot, "BOOT_MISMATCH")
    owner.interface(state["session"])
    pin = owner.pin(state["session"], expired=True)
    require(pin["generation"] == state["generation"], "NAVIGATION_CHANGED")
    if current.get("native_view_required"):
        require(pin.get("native_selection") == state["native"], "NATIVE_SELECTION_UNVERIFIED")
    if current["state"] == "PREPARING":
        require(owner.clock() < current["prepare_deadline"])
    else:
        require(owner.clock() < current["expires_at"])
    if read:
        require(current["state"] == "RUNNING")


def serve(owner, state, ready, document):
    if protocol.squash(state):
        from . import gaming_squashfs_runtime as sr
        return sr.serve(owner, state, ready, document)
    from .gaming_projection import Projection, hold_projected
    import trio

    guard(owner, state)
    selected = selection(state, document())
    cache = owner.profile / CACHE
    profile_info = owner.profile.lstat()
    require(stat.S_ISDIR(profile_info.st_mode) and profile_info.st_uid == os.geteuid()
            and not profile_info.st_mode & 0o022, "NATIVE_CACHE_DIRECTORY")
    cache.mkdir(mode=0o700, exist_ok=True)
    _private_dir(cache)
    # Anonymous files are outside DVR; if they share its filesystem, retain
    # headroom before serving any bytes. Physical DVR load is still a pilot gate.
    reserve = max(owner.limits["reserve_bytes"], PILOT_RESERVE)
    space = os.statvfs(cache)
    require(space.f_bavail * space.f_frsize >= reserve + tree.CACHE_MAX, "NATIVE_CACHE_SPACE")
    # MQPACK was a laboratory comparison. Old pilot markers are now inert;
    # ordinary native-tree continues to use signed, individually verified files.
    fenced = tree.FencedSource(owner, selected, state["receipt"],
                               lambda: guard(owner, state, read=True))
    adapter = tree.VerifiedTree(
        selected, fenced, cache, reserve=reserve,
        metadata_guard=lambda: guard(owner, state),
        read_guard=lambda: guard(owner, state, read=True),
        trace_enabled=q.read_state(owner.root, "native-trace-v1") ==
            {"boot": owner.boot, "native": selected.identity})

    def fault(reason):
        q.write_state(owner.root, "projection-fault-" + state["reservation"],
                      {"reservation": state["reservation"], "reason": reason})

    async def run():
        view = Projection(adapter, state["native"], scoped_bind=True, kernel_cache=False)
        await hold_projected(view, owner.projector.path(state["reservation"]),
                             source=owner.projector.identity(state["reservation"]),
                             ready=ready, fault=fault,
                             watchdog=lambda: adapter.stalled(STALL_TIMEOUT))
    try:
        trio.run(run)
    finally:
        adapter.close()
