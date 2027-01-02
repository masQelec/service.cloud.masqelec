"""Proposed native/2 wire: generic signed catalogue, not an execution grant.

No runtime activation or transport changes. The signed registry binds immutable
port and descriptor objects to one navigation generation and a registry serial.
"""
import base64
import copy
from pathlib import Path
import tempfile

from . import native_port_manifest as n, gaming_navigation as nav
from . import gaming_catalog as c, gaming_native_navigation as nn
from . import gaming_squashfs_manifest as sq
from .firmware_signature import verify_signature
from .gaming_storage import read_private

SCHEMA = "gaming-native-catalog/2"
DOMAIN = b"masqelec-native-catalog-v2\0"
SPEED = "ADAPTIVE_MAX_AVAILABLE_V1"
LIMIT = n.LIMIT
MAX_PORTS = 4096
POINTER = "gaming/native/v2/manifest.json"


def object_path(kind, digest):
    n.require(kind in ("port", "descriptor", "registry") and n.valid_hash(digest), "NATIVE2_OBJECT")
    return "gaming/native/v2/" + kind + "-" + digest + ".json"


def descriptor(body, port):
    # Lab wire validation only: never translate null into a runtime limit.
    projected = copy.deepcopy(body)
    n.require(isinstance(projected, dict) and projected.get("schema") == sq.VERITY_SCHEMA
              and isinstance(projected.get("profiles"), dict), "NATIVE2_DESCRIPTOR")
    for cfg in projected["profiles"].values():
        n.require(isinstance(cfg, dict), "NATIVE2_PROFILE")
        if "speed_policy" in cfg:
            n.require(cfg.pop("speed_policy") == SPEED and cfg.get("background_bytes_s") is None
                      and cfg.get("adaptive") is True and cfg.get("validated") is False,
                      "NATIVE2_SPEED")
            cfg["background_bytes_s"] = 1
    sq.validate(projected, port)
    n.require(set(body["profiles"]) == set(port["runtime_targets"]), "NATIVE2_TARGETS")
    n.require(len(n.canonical(body)) <= LIMIT - 256, "NATIVE2_DESCRIPTOR_LIMIT")
    return body


def conventional_path(port, body):
    image = body["image"]
    return image["path"].startswith(port["remote_root"] + "/" + image["sha256"] + "/")


def signature(raw, public, message, validate):
    n.public_check(public)
    env = n.decode(raw)
    n.require(isinstance(env, dict) and set(env) == {"body", "signature"}
              and raw == n.canonical(env), "NATIVE2_ENVELOPE")
    body = validate(env["body"])
    sig = base64.b64decode(env["signature"], validate=True)
    n.require(len(sig) == 64 and base64.b64encode(sig).decode() == env["signature"],
              "NATIVE2_SIGNATURE")
    verify_signature(message(body), sig, public)
    return body


def _seal(body, private, public, message, validate):
    n.public_check(public)
    validate(body)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        key = tmp / "key"
        key.touch(mode=0o600)
        key.write_bytes(read_private(private))
        (tmp/"message").write_bytes(message(body))
        sig = n.openssl("pkeyutl", "-sign", "-rawin", "-inkey", key, "-in", tmp/"message")
    raw = n.canonical({"body": body, "signature": base64.b64encode(sig).decode()})
    signature(raw, public, message, validate)
    return raw


def seal_descriptor(body, port, private, public):
    return _seal(body, private, public, sq.message, lambda b: descriptor(b, port))


def authenticate_descriptor(raw, port, public):
    return signature(raw, public, sq.message, lambda b: descriptor(b, port))


def entry(library, port, descriptor_raw, public):
    n.validate_structure(port)
    d = authenticate_descriptor(descriptor_raw, port, public)
    gid = nn.game_id(library, port["port_id"], port["variant"])
    return gid, {"port_sha256": n.sha(n.canonical(port)), "descriptor_sha256": n.sha(descriptor_raw),
                 "resource_revision": port["revision"], "profile_revision": d["profile_revision"]}


def body(manifest, serial, entries):
    manifest = nav.manifest(c.encode(manifest))
    n.require(type(serial) is int and 1 <= serial <= 2**53-1, "NATIVE2_SERIAL")
    n.require(isinstance(entries, dict) and 0 < len(entries) <= MAX_PORTS, "NATIVE2_ENTRIES")
    for gid, item in entries.items():
        n.require(isinstance(gid, str) and len(gid) == 35 and gid.startswith("gc-")
                  and all(ch in "0123456789abcdef" for ch in gid[3:]), "NATIVE2_GAME")
        n.require(isinstance(item, dict) and set(item) == {"port_sha256", "descriptor_sha256",
                  "resource_revision", "profile_revision"}
                  and all(n.valid_hash(item[k]) for k in ("port_sha256", "descriptor_sha256", "resource_revision"))
                  and type(item["profile_revision"]) is int and 1 <= item["profile_revision"] <= 2**53-1,
                  "NATIVE2_ENTRY")
    result = {"schema": SCHEMA, "navigation": manifest, "serial":serial, "ports":entries}
    n.require(len(n.canonical(result)) <= LIMIT-256, "NATIVE2_LIMIT")
    return result


def _check(actual, manifest):
    n.require(isinstance(actual, dict) and set(actual) == {"schema","navigation","serial","ports"}
              and actual == body(manifest, actual["serial"], actual["ports"]), "NATIVE2_GENERATION")
    return actual


def message(value):
    return DOMAIN + n.sha(n.canonical(value)).encode("ascii")


def seal(manifest, serial, entries, private, public):
    return _seal(body(manifest, serial, entries), private, public, message, lambda b: _check(b, manifest))


def authenticate(raw, manifest, public):
    return signature(raw, public, message, lambda b: _check(b, manifest))


def verify(manifest, index, resolver, binding, raw, read, public, *, previous=None):
    """Authenticate all objects atomically. previous=(serial, raw_sha256) is the
    persisted last accepted registry pin; publication must bind exact Git commit.
    read(path, limit) must read from that same pinned commit, not mutable HEAD.
    """
    manifest = nav.manifest(c.encode(manifest))
    nav.validate_index(c.checked_bytes(c.encode(index), manifest["bytes"], manifest["generation"], nav.LIMIT))
    nav.authenticate_binding(manifest, resolver, binding, public_key=public)
    registry = authenticate(raw, manifest, public)
    if previous is not None:
        serial, digest = previous
        n.require(registry["serial"] > serial or
                  (registry["serial"] == serial and n.sha(raw) == digest), "NATIVE2_ROLLBACK")
    rows = nn.technical_rows(index)
    n.require(set(rows) == set(registry["ports"]), "NATIVE2_SET")
    nav.validate_resolver(manifest, dict(index, games={k:v for k,v in index["games"].items() if k not in rows}), resolver)
    result, slugs = {}, {}
    for gid, item in registry["ports"].items():
        p = read(object_path("port", item["port_sha256"]), LIMIT)
        d = read(object_path("descriptor", item["descriptor_sha256"]), LIMIT)
        n.require(isinstance(p, bytes) and isinstance(d, bytes) and n.sha(p) == item["port_sha256"]
                  and n.sha(d) == item["descriptor_sha256"], "NATIVE2_OBJECT_PIN")
        port = n.validate_structure(n.decode(p))
        n.require(p == n.canonical(port), "NATIVE2_CANONICAL")
        actual_gid, actual_entry = entry(manifest["library"], port, d, public)
        n.require(gid == actual_gid and item == actual_entry
                  and rows[gid]["resource_revision"] == port["revision"], "NATIVE2_IDENTITY")
        slug = port["remote_root"].split("/")[1]
        n.require(slugs.setdefault(slug, port["port_id"]) == port["port_id"], "NATIVE2_SLUG_COLLISION")
        result[gid] = {"port":port, "descriptor":authenticate_descriptor(d, port, public)}
    return result


def draft(library, gid, port, row, descriptor_body):
    """Unsigned candidate handoff from Manager. No signature or grant."""
    n.validate_structure(port)
    descriptor(descriptor_body, port)
    n.require(conventional_path(port, descriptor_body), "NATIVE2_IMAGE_ROOT")
    n.require(gid == nn.game_id(library, port["port_id"], port["variant"])
              and nn.technical_row(row)["resource_revision"] == port["revision"], "NATIVE2_IDENTITY")
    return {"schema":SCHEMA, "game_id":gid, "port":port, "editorial_row":row,
            "port_sha256":n.sha(n.canonical(port)), "descriptor_body_sha256":n.sha(n.canonical(descriptor_body)),
            "descriptor":descriptor_body, "operator_publication_approval_required":True,
            "per_port_cloud_approval_required":False, "published":False, "signed":False}


def compose(previous_manifest, previous_index, previous_resolver, previous_ports,
            packages, changes, serial, private, public, *, previous_serial=0, approved=False):
    """Build a signed local candidate from an authenticated baseline.
    previous_ports is the verified legacy/v2 projection; packages maps each
    game to (port body, signed descriptor bytes). changes is the explicit
    set of changed native navigation rows (no deletions).
    Caller must verify the baseline before calling and check remote CAS and
    actual immutable payloads prior to publishing; this function never pushes.
    """
    n.require(approved is True, "NATIVE2_OPERATOR_APPROVAL")
    n.require(type(previous_serial) is int and 0 <= previous_serial < serial, "NATIVE2_SERIAL")
    old = nn.technical_rows(previous_index)
    n.require(set(old) == set(previous_ports) and set(packages) == set(old)|set(changes),
              "NATIVE2_TRANSITION_SET")
    games = copy.deepcopy(previous_index["games"])
    entries, objects = {}, {}
    for gid, (port, raw) in packages.items():
        new_gid, item = entry(previous_manifest["library"], port, raw, public)
        n.require(new_gid == gid and (gid in old or gid in changes and gid not in games),
                  "NATIVE2_IDENTITY")
        prior = previous_ports.get(gid)
        new_desc = authenticate_descriptor(raw, port, public)
        old_desc = prior.get("descriptor") if prior else None
        # An independently authenticated historical path may be carried unchanged.
        # New images must use the conventional immutable path.
        n.require(conventional_path(port,new_desc) or (old_desc is not None and
                  new_desc["image"] == old_desc["image"] and new_desc["verity"] == old_desc["verity"]),
                  "NATIVE2_IMAGE_ROOT")
        if prior is not None:
            n.require(prior["port"]["port_id"] == port["port_id"] and
                      prior["port"]["variant"] == port["variant"] and
                      prior["port"]["remote_root"].split("/")[1] == port["remote_root"].split("/")[1],
                      "NATIVE2_IDENTITY_CHANGED")
            if old_desc is not None:
                n.require(new_desc == old_desc or new_desc["profile_revision"] > old_desc["profile_revision"],
                          "NATIVE2_PROFILE_ROLLBACK")
            if gid not in changes:
                n.require(port == prior["port"] and (old_desc is None or new_desc == old_desc),
                          "NATIVE2_UNAPPROVED_CHANGE")
        if gid in changes:
            row = changes[gid]
            n.require(nn.technical_row(row)["resource_revision"] == port["revision"], "NATIVE2_ROW")
            games[gid] = copy.deepcopy(row)
        entries[gid] = item
        objects[object_path("port",item["port_sha256"])] = n.canonical(port)
        objects[object_path("descriptor",item["descriptor_sha256"])] = raw
    index = dict(previous_index, games=games)
    encoded = c.encode(index)
    generation = c.digest(encoded)
    manifest = dict(previous_manifest, generation=generation, bytes=len(encoded),
                    revision=previous_manifest["revision"]+int(generation != previous_manifest["generation"]))
    resolver = nav.resolver_object(manifest, previous_resolver["paths"])
    binding = nav.sign_binding(manifest, resolver, Path(private).parent, public_key=public)
    raw = seal(manifest, serial, entries, private, public)
    verify(manifest,index,resolver,binding,raw,lambda path,limit: objects.get(path),public)
    objects[object_path("registry",n.sha(raw))] = raw
    objects[POINTER] = raw
    return {"manifest":manifest,"index":index,"resolver":resolver,"binding":binding,
            "registry_sha256":n.sha(raw),"registry_serial":serial,"objects":objects,
            "published":False}
