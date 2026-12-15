"""Attest a producer schema_version=1 manifest through the signed v2 catalogue."""
from dataclasses import dataclass
import hashlib
import json
import re
import struct

from .gaming_ranges import BLOCKED, range_descriptor
from .gaming_resources import IDENTIFIER, Resource, SHA256

ARCH = ("ng", "ne")
VERSION = re.compile(r"[0-9][A-Za-z0-9._-]{0,62}")
MAX_MANIFEST = 256 * 1024
MAX_TECHNICAL = 64 * 1024**2
SDL2 = "libSDL2-2.0.so.0"


def version_id(value):
    if not isinstance(value, str) or not VERSION.fullmatch(value):
        raise ValueError(BLOCKED)
    return value


def validate_binding(system, game_id, game):
    item = game.get("producer")
    if item is None:
        return
    if system != "ports" or "port_script" not in game["launch"]:
        raise ValueError(BLOCKED)
    version = version_id(item["version"])
    for arch, entry in item["manifests"].items():
        if entry["path"] != f"gaming/ports/{game_id}/{version}/{arch}.json":
            raise ValueError(BLOCKED)


def check_bytes(raw, length, sha256, limit):
    if (type(raw) is not bytes or type(length) is not int or not 0 < length == len(raw) <= limit
            or not isinstance(sha256, str) or not SHA256.fullmatch(sha256)
            or hashlib.sha256(raw).hexdigest() != sha256):
        raise ValueError(BLOCKED)


def exact_json(raw):
    def pairs(items):
        data = dict(items)
        if len(data) != len(items):
            raise ValueError(BLOCKED)
        return data

    def reject_constant(_value):
        raise ValueError(BLOCKED)

    return json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=reject_constant)


def bound_manifest(game_id, binding, arch, raw):
    descriptor = binding["manifests"][arch]
    check_bytes(raw, descriptor["bytes"], descriptor["sha256"], MAX_MANIFEST)
    manifest = exact_json(raw)
    if (not isinstance(manifest, dict) or type(manifest.get("schema_version")) is not int
            or manifest["schema_version"] != 1
            or (manifest.get("id"), manifest.get("version"), manifest.get("architecture"))
            != (game_id, binding["version"], arch)):
        raise ValueError(BLOCKED)
    return manifest


def verify_elf(raw, arch):
    if len(raw) < 64 or raw[:4] != b"\x7fELF" or raw[5] != 1:
        raise ValueError(BLOCKED)
    machine = struct.unpack_from("<H", raw, 18)[0]
    if arch == "ng":
        flags = struct.unpack_from("<I", raw, 36)[0]
        if raw[4] != 1 or machine != 40 or flags & 0xFF000600 != 0x05000400:
            raise ValueError(BLOCKED)
    elif arch != "ne" or raw[4] != 2 or machine != 183:
        raise ValueError(BLOCKED)


@dataclass(frozen=True)
class PortPlan:
    generation: str
    architecture: str
    entrypoint: str
    technical: tuple[Resource, ...]
    remote: tuple[tuple[str, Resource], ...]
    persistent: tuple[str, ...]


def resolve_port(catalog, game_id, arch, generation, read_manifest, read_technical, *, laboratory=False):
    """Resolve a fixed native SDL2 selection. Never execute or install a payload."""
    if arch not in ARCH or not isinstance(generation, str) or not SHA256.fullmatch(generation):
        raise ValueError(BLOCKED)
    game, descriptions = catalog.verified_game("ports", game_id, expected_generation=generation)
    launch, binding = game["launch"], game.get("producer", {})
    descriptor = binding.get("manifests", {}).get(arch)
    if descriptor is None:
        raise ValueError(BLOCKED)
    raw = read_manifest(descriptor["path"], descriptor["bytes"])
    manifest = bound_manifest(game_id, binding, arch, raw)
    if (manifest.get("engine") != "native-sdl2"
            or manifest.get("publication") != ("blocked" if laboratory is True else "approved")
            or launch["bios"]):
        raise ValueError(BLOCKED)

    root = f"ports/{game_id}/{binding['version']}/"
    cloud = manifest["gamingcloud"]
    remote_by_path = {descriptions[item]["path"]: item for item in launch["dependencies"]}
    if len(remote_by_path) != len(launch["dependencies"]):
        raise ValueError(BLOCKED)
    entrypoint = root + arch + "/bin/" + game_id
    technical, remote = [], []
    seen = set()
    for item in cloud["files"]:
        path = item["path"]
        if path in seen:
            raise ValueError(BLOCKED)
        seen.add(path)
        resource = Resource(path, item["bytes"], item["sha256"])
        if item["strategy"] == "REMOTE_READ":
            key = remote_by_path.get(path)
            if item["scope"] != "common" or not path.startswith(root + "common/") or key is None:
                raise ValueError(BLOCKED)
            desc = descriptions[key]
            if (desc["kind"] != "port_data" or desc.get("range_integrity") != item.get("range_integrity")
                    or range_descriptor(desc)[0] != resource):
                raise ValueError(BLOCKED)
            remote.append((key, resource))
        elif item["strategy"] == "LOCAL_TECHNICAL":
            prefix = root + arch + "/"
            if item["scope"] != arch or not path.startswith(prefix):
                raise ValueError(BLOCKED)
            member = manifest["payload_files"].get(path.removeprefix(prefix))
            if member != {"bytes": resource.size, "sha256": resource.sha256}:
                raise ValueError(BLOCKED)
            technical.append(resource)
        else:
            raise ValueError(BLOCKED)

    launcher = descriptions[launch["port_script"]]
    required_payload = {root + arch + "/" + path for path in manifest["payload_files"]
                        if path.startswith(("bin/", "lib/"))}
    if (any(launcher[key] != cloud["launcher"][key] for key in ("path", "bytes", "sha256"))
            or cloud["launcher"]["strategy"] != "LOCAL_TECHNICAL"
            or entrypoint not in required_payload
            or {item.path for item in technical} != required_payload
            or set(remote_by_path) != {item.path for _, item in remote}):
        raise ValueError(BLOCKED)
    if len(cloud["runtimes"]) != 1:
        raise ValueError(BLOCKED)
    runtime, = cloud["runtimes"]
    if runtime["id"] != "masqelec-sdl2" or runtime["architecture"] != arch:
        raise ValueError(BLOCKED)
    runtime_prefix = f"ports/runtimes/masqelec-sdl2/{version_id(runtime['version'])}/{arch}/lib/"
    runtime_bytes = read_technical(runtime_prefix + SDL2, MAX_TECHNICAL)
    if type(runtime_bytes) is not bytes:
        raise ValueError(BLOCKED)
    check_bytes(runtime_bytes, len(runtime_bytes), runtime["sha256"], MAX_TECHNICAL)
    verify_elf(runtime_bytes, arch)
    for item in technical:
        raw = read_technical(item.path, min(item.size, MAX_TECHNICAL))
        check_bytes(raw, item.size, item.sha256, MAX_TECHNICAL)
        verify_elf(raw, arch)
    technical.append(Resource(runtime_prefix + SDL2, len(runtime_bytes), runtime["sha256"]))

    persistent = tuple(cloud["persistent"]["paths"])
    if (cloud["persistent"]["location"] != "local" or list(persistent) != manifest["storage"]["persistent_paths"]
            or not persistent or len(set(persistent)) != len(persistent)
            or not all(isinstance(item, str) and IDENTIFIER.fullmatch(item) for item in persistent)):
        raise ValueError(BLOCKED)
    return PortPlan(generation, arch, entrypoint, tuple(technical), tuple(remote), persistent)


class VerifiedPortSelection:
    """Expose the single signed remote asset to the existing range lease.

    The native SDL2 pilot keeps technical paths outside the POSIX view.
    Multiple remote assets require an explicit engine closure.
    """
    def __init__(self, catalog, game_id, plan):
        self.catalog, self.game_id, self.plan = catalog, game_id, plan

    def verified_selection(self, system, game_id, *, expected_generation):
        if (system != "ports" or game_id != self.game_id or expected_generation != self.plan.generation
                or len(self.plan.remote) != 1):
            raise ValueError(BLOCKED)
        game, resources = self.catalog.verified_game(system, game_id, expected_generation=expected_generation)
        key, resource = self.plan.remote[0]
        descriptor = resources.get(key)
        if key not in game["launch"]["dependencies"] or descriptor is None or range_descriptor(descriptor)[0] != resource:
            raise ValueError(BLOCKED)
        return {"primary": key, "bios": []}, {key: descriptor}
