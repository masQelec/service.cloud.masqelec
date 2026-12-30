"""G8 candidate: native ownership of the existing mixed GAME journal.

The public capability remains HOLD. No alternate daemon, socket or journal.
Only the existing projection service can serve a native worker.
"""
from pathlib import Path
import subprocess

from . import gaming_mixed as mixed, quiesce as q
from . import gaming_native_protocol as protocol, gaming_native_tree as tree
from . import gaming_native_catalog as nc, gaming_navigation as nav
from . import native_port_manifest as native
from .rclone_two_mount_journal import _private_dir

PHASES = ("PREPARING", "PREPARED", "OFFERED", "RUNNING")
LEASE = 120
CACHE = "native-tree-cache-v1"


def require(ok, reason="NATIVE_RESERVATION_UNVERIFIED"):
    if not ok:
        raise mixed.Denied(reason)


def same(state, request):
    return bool(state and state.get("native") and
                all(state.get(k) == request[k] for k in protocol.IDENTITY))


def selection(request, doc):
    raw = nc.embedded(doc, nav.navigation_key())
    require(raw is not None, "NATIVE_SELECTION_UNVERIFIED")
    selected = tree.Selection(raw, doc["manifest"], nav.navigation_key())
    require(doc["manifest"]["generation"] == request["generation"]
            and doc["manifest"]["library"] == request["library"], "NATIVE_SELECTION_UNVERIFIED")
    selected.check(request["native"])
    require(max(x.get("bytes", 0) for x in selected.port["entries"]) <= tree.CACHE_MAX,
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
    rid = state["reservation"]
    require(not owner.projector.faulted(rid), "NATIVE_PROJECTION_UNVERIFIED")
    _private_dir(owner.root)
    root = str(owner.projector.path(rid))
    source = owner.projector.identity(rid)
    return descriptor_from_mountinfo(Path("/proc/self/mountinfo").read_text(),
                                     root, source, state["native"])


def response(state, result=None):
    value = {"result": result or state["state"], "extensions": [protocol.EXTENSION],
             **{k: state[k] for k in protocol.IDENTITY}}
    if value["result"] in ("PREPARED", "OFFERED", "RUNNING"):
        value.update(strategy="REMOTE_READ", bytes=state["bytes"], expires_at=state["expires_at"])
        if value["result"] in ("OFFERED", "RUNNING"):
            value["native_projection"] = state["native_projection"]
    return value


class NativeOwner:
    """Candidate controller for direct Mixed; invoked only by joint lab tests."""
    def __init__(self, owner, *, document, select=selection, mount_descriptor=descriptor):
        self.owner, self.document = owner, document
        self.select, self.descriptor = select, mount_descriptor
        self.root = owner.root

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
            return pin

    def terminal(self, state, result):
        # Caller holds mixed-work and admission, and has proved absence.
        record = response(state, result)
        q.write_state(self.root, "mixed-retired-" + state["reservation"], record)
        (self.root / mixed.GAME).unlink()
        return record

    def cleanup(self, state):
        rid = state["reservation"]
        self.owner.projector.stop(rid)
        require(self.owner.projector.absent(rid), "NATIVE_RECOVERY_PENDING")

    def prepare(self, request):
        rid = request["reservation"]
        with self.lock("mixed-work"):
            with self.lock("admission"):
                pin = self.authorize(request)
                require(q.download_launch_ready(self.root, self.owner.boot, request["session"]),
                        "DOWNLOAD_PAUSE_REQUIRED")
                old = self.state()
                if old:
                    require(same(old, request), "RESERVATION_ACTIVE")
                    return self.status(old)
                require(not q.read_state(self.root, "mixed-retired-" + rid), "RESERVATION_RETIRED")
                require(self.owner.can_project(), "NATIVE_PROJECTION_UNVERIFIED")
                require(self.owner.projector.absent(rid), "NATIVE_RECOVERY_PENDING")
            selected = self.select(request, self.document())
            require(self.owner.online(self.root)["route"] == "AVAILABLE", "OFFLINE")
            receipt = self.owner.receipts()
            with self.lock("admission"):
                require(self.authorize(request) == pin and self.state() is None)
                require(q.download_launch_ready(self.root, self.owner.boot, request["session"]),
                        "DOWNLOAD_PAUSE_REQUIRED")
                state = {k: request[k] for k in protocol.IDENTITY}
                state.update(state="PREPARING", projected=True, direct=True, receipt=receipt,
                             bytes=selected.port["data_bytes"])
                self.write(state)
            # Do not hold admission during systemd start. A failure retains the
            # journal unless cleanup and absence are proved.
            try:
                self.owner.projector.start(rid)
                proof = self.descriptor(self.owner, state)
                with self.lock("admission"):
                    require(self.authorize(request) == pin and self.state() == state)
                    require(self.owner.receipts() == receipt, "MOUNT_CHANGED")
                    state.update(state="PREPARED", expires_at=self.owner.clock() + LEASE,
                                 native_projection=proof)
                    self.write(state)
                    return response(state)
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                self.cleanup(state)
                with self.lock("admission"):
                    require(same(self.state(), request))
                    self.terminal(state, "CANCELLED")
                raise

    def status(self, state):
        require(not state.get("native_revoked"), "NATIVE_RECOVERY_PENDING")
        if state["state"] in ("PREPARED", "OFFERED", "RUNNING"):
            require(self.descriptor(self.owner, state) == state["native_projection"],
                    "NATIVE_PROJECTION_UNVERIFIED")
            require(self.owner.clock() < state["expires_at"], "NATIVE_RESERVATION_UNVERIFIED")
        return response(state)

    def control(self, request):
        op, rid = request["operation"], request["reservation"]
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
            observed = self.owner.probe()
            restored = self.owner.recovery() if op == "reconcile" else None
            with self.lock("admission"):
                self.authorize(request, recovery=op == "reconcile", expired=op != "handoff")
                require(self.state() == state)
                if op in ("handoff", "attach", "status"):
                    require(not state.get("native_revoked"), "NATIVE_RECOVERY_PENDING")
                    proof = self.descriptor(self.owner, state)
                    require(proof == state["native_projection"], "NATIVE_PROJECTION_UNVERIFIED")
                    require(self.owner.clock() < state["expires_at"])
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
                        state.update(state="RUNNING", invocation=observed[1])
                    state["expires_at"] = self.owner.clock() + LEASE
                    self.write(state)
                    return response(state)
                if op == "release":
                    require(phase == "RUNNING" and observed[0] == "EXITED"
                            and observed[1] in ("", state["invocation"]), "GAME_EXIT_UNVERIFIED")
                elif op == "reconcile":
                    current = self.owner.interface(request["session"], recovery=True)
                    require(restored and restored != current["kodi_invocation"]
                            and observed[0] == "EXITED", "GAME_EXIT_UNVERIFIED")
                elif op == "cancel":
                    require(phase in ("PREPARING", "PREPARED") and observed[0] == "EXITED",
                            "GAME_EXIT_UNVERIFIED")
                else:
                    require(False)
                # Revoke worker reads first. Do not lose the old state needed
                # for recovery if the projection cannot be removed.
                state["native_revoked"] = True
                self.write(state)
            self.cleanup(state)
            with self.lock("admission"):
                require(self.state() == state)
                return self.terminal(state, "RELEASED" if phase in ("OFFERED", "RUNNING") else "CANCELLED")


def guard(owner, state, *, read=False):
    current = q.read_state(owner.root, mixed.GAME)
    require(same(current, state) and not current.get("native_revoked")
            and current["state"] in PHASES)
    require(state["boot"] == owner.boot, "BOOT_MISMATCH")
    owner.interface(state["session"])
    pin = owner.pin(state["session"], expired=True)
    require(pin["generation"] == state["generation"], "NAVIGATION_CHANGED")
    if current["state"] != "PREPARING":
        require(owner.clock() < current["expires_at"])
    if read:
        require(current["state"] == "RUNNING")


def serve(owner, state, ready, document):
    from .gaming_projection import Projection, hold_projected
    import trio

    guard(owner, state)
    selected = selection(state, document())
    cache = owner.profile / CACHE
    _private_dir(owner.profile)
    cache.mkdir(mode=0o700, exist_ok=True)
    _private_dir(cache)
    source = tree.FencedSource(owner, selected, state["receipt"], lambda: guard(owner, state, read=True))
    adapter = tree.VerifiedTree(selected, source, cache,
                                metadata_guard=lambda: guard(owner, state),
                                read_guard=lambda: guard(owner, state, read=True))

    def fault():
        q.write_state(owner.root, "projection-fault-" + state["reservation"],
                      {"reservation": state["reservation"]})

    async def run():
        view = Projection(adapter, state["native"], scoped_bind=True)
        await hold_projected(view, owner.projector.path(state["reservation"]),
                             source=owner.projector.identity(state["reservation"]), ready=ready, fault=fault)
    try:
        trio.run(run)
    finally:
        adapter.close()
