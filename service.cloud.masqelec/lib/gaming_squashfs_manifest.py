"""Authenticated SquashFS transport descriptor, independent of engine grants."""
import base64
import re
import hashlib
from pathlib import Path
import tempfile

from . import native_port_manifest as native
from .firmware_signature import verify_signature
from .gaming_storage import read_private
from .gaming_resources import Resource

SCHEMA = "gaming-squashfs/1"
DOMAIN = b"masqelec-gaming-squashfs-v1\0"
VERITY_SCHEMA = "gaming-squashfs/2"
VERITY_DOMAIN = b"masqelec-gaming-squashfs-v2\0"
MIB = 1024**2
BLOCK = 4 * MIB
TARGETS = {"Amlogic-ng.arm", "Amlogic-ne.aarch64"}


def profile(value, size, *, allow_background_priority=False):
    keys = {
        "strategy", "preload_bytes", "priority_blocks", "background_bytes_s",
        "read_ahead_mib", "read_chunk_mib", "read_streams", "adaptive", "validated"}
    native.require(isinstance(value, dict), "SQUASHFS_PROFILE")
    if allow_background_priority and "background_priority_blocks" in value:
        keys.add("background_priority_blocks")
    native.require(set(value) == keys, "SQUASHFS_PROFILE")
    native.require(value["strategy"] in ("PRELOAD_FULL", "PRELOAD_PROGRESSIVE", "STREAM_CACHED")
                   and type(value["adaptive"]) is bool and type(value["validated"]) is bool,
                   "SQUASHFS_PROFILE")
    for key, low, high in (("preload_bytes", 0, size), ("background_bytes_s", 0, 64*MIB),
                           ("read_ahead_mib", 0, 128), ("read_chunk_mib", 1, 32),
                           ("read_streams", 1, 4)):
        native.require(type(value[key]) is int and low <= value[key] <= high, "SQUASHFS_PROFILE")
    for key in ("priority_blocks", "background_priority_blocks"):
        if key not in value:
            continue
        blocks = value[key]
        native.require(isinstance(blocks, list) and len(blocks) <= 4096
                       and all(type(x) is int and 0 <= x < (size+BLOCK-1)//BLOCK for x in blocks)
                       and len(set(blocks)) == len(blocks), "SQUASHFS_PRIORITY")
    if "background_priority_blocks" in value:
        native.require(value["strategy"] != "PRELOAD_FULL" and
                       value["background_bytes_s"] > 0, "SQUASHFS_BACKGROUND_PRIORITY")
    if value["strategy"] == "PRELOAD_FULL":
        native.require(value["preload_bytes"] == size, "SQUASHFS_PRELOAD")
    return value


def verity_tree_bytes(data_blocks):
    # SHA256, 4096-byte hash blocks, format 1, one header block.
    native.require(type(data_blocks) is int and 1 <= data_blocks <= 64*1024**3//4096,
                   "SQUASHFS_VERITY_BLOCKS")
    total = 1
    while data_blocks > 1:
        data_blocks = (data_blocks + 127)//128
        total += data_blocks
    return total*4096


def verity(value, size):
    native.require(isinstance(value, dict) and set(value) == {
        "format", "algorithm", "data_block_bytes", "hash_block_bytes",
        "data_blocks", "hash_offset_bytes", "tree_bytes", "tree_sha256",
        "root_hash", "salt"}, "SQUASHFS_VERITY")
    for key, expected in (("format", 1), ("data_block_bytes", 4096),
                          ("hash_block_bytes", 4096), ("data_blocks", size//4096),
                          ("hash_offset_bytes", 4096),
                          ("tree_bytes", verity_tree_bytes(size//4096))):
        native.require(type(value[key]) is int and value[key] == expected, "SQUASHFS_VERITY_"+key.upper())
    native.require(value["algorithm"] == "sha256" and
                   all(native.valid_hash(value[k]) for k in ("tree_sha256", "root_hash", "salt")),
                   "SQUASHFS_VERITY_HASH")
    return value


def validate(body, port):
    # Existing signed port remains the authority for engine and resource identity.
    native.validate_structure(port)
    native.require(isinstance(body, dict) and body.get("schema") in (SCHEMA, VERITY_SCHEMA),
                   "SQUASHFS_BODY")
    keys = {"schema", "port_digest", "image", "profile_revision", "profiles"}
    if body["schema"] == VERITY_SCHEMA:
        keys.add("verity")
    native.require(set(body) == keys, "SQUASHFS_BODY")
    native.require(
                   body["port_digest"] == native.sha(native.canonical(port)) and
                   type(body["profile_revision"]) is int and
                   1 <= body["profile_revision"] <= 2**53-1, "SQUASHFS_BINDING")
    image = body["image"]
    native.require(isinstance(image, dict) and set(image) == {
        "path", "bytes", "sha256", "block_bytes", "blocks"}, "SQUASHFS_IMAGE")
    resource = Resource(image["path"], image["bytes"], image["sha256"])
    native.require(resource.size <= 64 * 1024**3 and resource.size % 4096 == 0
                   and re.fullmatch(r"ports/(?:[a-z0-9._-]+/)+"
                                    + resource.sha256 + r"/[a-z0-9._-]+\.squashfs", resource.path),
                   "SQUASHFS_IMAGE_PATH")
    native.require(image["block_bytes"] == BLOCK and isinstance(image["blocks"], list)
                   and len(image["blocks"]) == (resource.size+BLOCK-1)//BLOCK
                   and all(native.valid_hash(x) for x in image["blocks"]), "SQUASHFS_BLOCKS")
    if body["schema"] == VERITY_SCHEMA:
        verity(body["verity"], resource.size)
    profiles = body["profiles"]
    native.require(isinstance(profiles, dict) and profiles and set(profiles) <= TARGETS
                   and set(profiles) <= set(port["runtime_targets"]), "SQUASHFS_TARGET")
    for config in profiles.values():
        profile(config, resource.size,
                allow_background_priority=body["schema"] == VERITY_SCHEMA)
    native.require(len(native.canonical(body)) <= native.LIMIT - 256, "SQUASHFS_LIMIT")
    return body


def message(body):
    return (VERITY_DOMAIN if body["schema"] == VERITY_SCHEMA else DOMAIN) + native.sha(native.canonical(body)).encode("ascii")


def authenticate(raw, port, public):
    native.public_check(public)
    env = native.decode(raw)
    native.require(isinstance(env, dict) and set(env) == {"body", "signature"}
                   and raw == native.canonical(env), "SQUASHFS_ENVELOPE")
    body = validate(env["body"], port)
    signature = base64.b64decode(env["signature"], validate=True)
    native.require(len(signature) == 64 and base64.b64encode(signature).decode() == env["signature"],
                   "SQUASHFS_SIGNATURE")
    verify_signature(message(body), signature, public)
    return body


def sign(body, port, private, public):
    native.public_check(public)
    validate(body, port)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        key = tmp / "key"
        key.touch(mode=0o600)
        key.write_bytes(read_private(private))
        (tmp/"message").write_bytes(message(body))
        sig = native.openssl("pkeyutl", "-sign", "-rawin", "-inkey", key, "-in", tmp/"message")
    raw = native.canonical({"body": body, "signature": base64.b64encode(sig).decode()})
    authenticate(raw, port, public)
    return raw


def image_index(path):
    digest, blocks, size = hashlib.sha256(), [], 0
    with Path(path).open("rb") as stream:
        while chunk := stream.read(BLOCK):
            digest.update(chunk)
            blocks.append(native.sha(chunk))
            size += len(chunk)
            native.require(size <= 64*1024**3, "SQUASHFS_LIMIT")
    return size, digest.hexdigest(), blocks
