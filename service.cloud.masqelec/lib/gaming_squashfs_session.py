"""K2: internal native-session binding and SquashFS-specific mount proof.

Not an IPC handler. The existing NativeOwner must authorize the session and
supply an authenticated Selection and a trusted descriptor pin. No client
path, kernel device, profile or unsigned digest is an authorization.
"""
from contextlib import contextmanager
from dataclasses import dataclass
import re

from . import native_port_manifest as native
from . import gaming_squashfs_manifest as sq
from . import gaming_native_protocol as protocol
from . import gaming_native_attach as attach
from . import gaming_squashfs_volume as volumes


@dataclass(frozen=True)
class Bound:
    # Canonical immutable bytes: no mutable reservation/descriptor aliases.
    identity: bytes
    descriptor: bytes
    target: str
    body: bytes

    def check(self, request):
        protocol.validate(request)
        native.require(self.identity == identity_bytes(request),
                       "SQUASHFS_SESSION_CHANGED")


def identity_bytes(request):
    return native.canonical({k: request[k] for k in (*protocol.IDENTITY, "extensions")})


def bind(request, selected, raw, public, *, target, pin):
    """Pin is from trusted config/catalogue, not the incoming IPC request."""
    protocol.validate(request)
    native.require(request["operation"] == "prepare", "SQUASHFS_OPERATION")
    selected.check(request["native"])
    native.require(all(selected.navigation[k] == request[k]
                       for k in ("library", "generation")), "SQUASHFS_GENERATION")
    native.require(pin == {"generation": request["generation"],
                           "manifest_digest": request["native"]["manifest_digest"],
                           "descriptor_sha256": native.sha(raw)},
                   "SQUASHFS_DESCRIPTOR_PIN")
    body = sq.authenticate(raw, selected.port, public)
    native.require(body["schema"] == sq.VERITY_SCHEMA and target in body["profiles"],
                   "SQUASHFS_TARGET")
    return Bound(identity_bytes(request), raw, target, native.canonical(body))


@contextmanager
def admitted(bound, request, remote_root, cache_root, *, budget, floor, guard, token=None,
             reclaim_seconds=0, reclaim_guard=lambda: None):
    """Reuse the already authenticated envelope under the live owner fence."""
    bound.check(request)
    guard()
    with volumes.admitted_body(native.decode(bound.body), native.sha(bound.descriptor),
                               bound.target, remote_root, cache_root,
                               budget=budget, floor=floor, token=token,
                               reclaim_seconds=reclaim_seconds, reclaim_guard=reclaim_guard) as lease:
        guard()
        yield lease


def mount_descriptor(raw, *, root, number, mount_id):
    """Proof from an already table-verified, pinned mapper; not from IPC."""
    rows = attach.records(raw)
    native.require(re.fullmatch(r"[0-9]+:[0-9]+", number) and
                   re.fullmatch(r"[1-9][0-9]*", str(mount_id)),
                   "SQUASHFS_MOUNT_PROOF")
    volumes.require_mount(root, number, str(mount_id), rows=rows)
    # No aliases in the host namespace.
    aliases = [(a,b) for a,b in rows if a[2] == number]
    native.require(len(aliases) == 1, "SQUASHFS_MOUNT_ALIAS")
    a,b = aliases[0]
    return {"root": root, "mount_id": int(a[0]), "device": number,
            "source": b[1], "integrity": "DM_VERITY",
            "readonly": True, "noexec": True, "nosuid": True, "nodev": True}


def bindings(host_raw, game_raw, projection):
    """Require the two exact RO subdirectory binds in a single native lane."""
    current = mount_descriptor(host_raw, root=projection["root"],
                               number=projection["device"],
                               mount_id=projection["mount_id"])
    attach.require(current == projection)
    game = attach.records(game_raw)
    paths, lane = {}, None
    for a,b in game:
        if a[2] != current["device"] and b[1] != current["source"]:
            continue
        target = attach.LANE.fullmatch(a[4])
        attach.require(target is not None and a[2] == current["device"]
                       and b[1] == current["source"] and b[0] == "squashfs"
                       and "ro" in b[2].split(",")
                       and attach.FLAGS <= set(a[5].split(",")))
        base, name = target.groups()
        attach.require(a[3] == "/" + name and name not in paths
                       and (lane is None or lane == base))
        lane = base
        paths[name] = a[4]
    attach.require(set(paths) == {"gamedata", "embedded"})
    for path in paths.values():
        attach.require(sum(a[4] == path for a,b in game) == 1
                       and not any(a[4].startswith(path+"/") for a,b in game))
    return lane
