"""Headless C07-B draft. Inject the transport and schema validator.

Uses only the GitHub namespace protocol. This module has no network or Kodi
entrypoint and never operates on ROMs, personal storage or multimedia.
"""
from base64 import b64decode
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
from io import BytesIO
import json
from pathlib import Path
import re
import shutil
import stat
from tempfile import NamedTemporaryFile
import zipfile

from . import catalog_workspace, firmware_signature, persistent_scheduler
from .gaming_content_set import validate_format
from .gaming_discs import disc_dependencies
from .gaming_producer import MAX_MANIFEST, bound_manifest, validate_binding
from .gaming_ranges import range_descriptor
from .gaming_resources import relative_path
from .rclone_two_mount_journal import _private_dir, _sync, locked

MANIFEST = "gaming/manifest.json"
FORMAT = "masqelec-catalog/2-draft"
DOMAIN = b"masqelec-cloud-catalog-draft2\n"
MANIFEST_LIMIT = firmware_signature.MAX_MANIFEST_BYTES - len(DOMAIN)
PACKAGE_LIMIT = 16 * 1024 * 1024
MEDIA_LIMIT = 8 * 1024 * 1024
MEDIA_GENERATION_LIMIT = 128 * 1024 * 1024
SHA = re.compile(r"[a-f0-9]{64}")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                       allow_nan=False) + "\n").encode()


def decode(raw):
    def pairs(fields):
        value = dict(fields)
        if len(value) != len(fields):
            raise ValueError("Duplicate JSON key")
        return value

    def reject(_):
        raise ValueError("Nonfinite JSON value")

    return json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=reject)


def checked_bytes(raw, length, checksum, maximum):
    if (type(raw) is not bytes or not 0 < length <= maximum
            or len(raw) != length or digest(raw) != checksum):
        raise ValueError("Gaming object integrity")
    return raw


class Contract:
    def __init__(self, library_id, keys, validate):
        self.library_id = library_id
        self.keys = dict(keys)
        self.validate = validate

    def manifest(self, raw):
        if type(raw) is not bytes or not 0 < len(raw) <= MANIFEST_LIMIT:
            raise ValueError("Gaming manifest size")
        value = decode(raw)
        self.validate("manifest", value)
        if value["schema"] != FORMAT or value["library_id"] != self.library_id:
            raise ValueError("Untrusted Gaming library")
        return value

    def authenticate(self, raw, envelope):
        manifest = self.manifest(raw)
        if type(envelope) is not bytes or not 0 < len(envelope) <= 1024:
            raise ValueError("Gaming signature size")
        signature = decode(envelope)
        self.validate("signature", signature)
        key_id = signature["key_id"]
        if (signature["algorithm"] != "Ed25519" or signature["schema"] != FORMAT
                or key_id != manifest["key_id"] or key_id not in self.keys):
            raise ValueError("Untrusted Gaming signing key")
        firmware_signature.verify_signature(DOMAIN + raw, b64decode(signature["signature"], validate=True),
                                            self.keys[key_id])
        return manifest

    def platform(self, raw, manifest, system):
        entry = manifest["systems"][system]
        package = entry["package"]
        checked_bytes(raw, package["bytes"], package["sha256"], PACKAGE_LIMIT)
        name = f"gaming/catalogs/{system}/{system}_"
        match = re.fullmatch(re.escape(name) + r"([0-9]{8})_r([0-9]+)\.zip", package["path"])
        if not match or int(match[2]) != entry["revision"]:
            raise ValueError("Gaming package path")
        datetime.strptime(match[1], "%Y%m%d")
        with zipfile.ZipFile(BytesIO(raw)) as archive:
            members = archive.infolist()
            if (len(members) != 1 or members[0].filename != "catalog.json"
                    or not stat.S_ISREG(members[0].external_attr >> 16)
                    or not 0 < members[0].file_size <= PACKAGE_LIMIT
                    or members[0].compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                    or members[0].flag_bits & 1):
                raise ValueError("Unsafe Gaming ZIP")
            return self.catalog(archive.read(members[0]), system, entry["revision"])

    def catalog(self, raw, system, revision):
        catalog = decode(raw)
        self.validate("catalog", catalog)
        if (catalog["schema"] != FORMAT or catalog["system"] != system
                or catalog["library_id"] != self.library_id or catalog["revision"] != revision):
            raise ValueError("Gaming platform identity/revision")
        if catalog["games"].keys() & set(catalog["retired_games"]):
            raise ValueError("Active and retired Gaming entry")
        resources = catalog["resources"]
        for item in resources.values():
            validate_format(item)
            parts = relative_path(item["path"]).split("/")
            kind = item["kind"]
            prefix = {"bios": "bios", "port_data": "ports", "port_script": "ports_scripts"}.get(kind, "roms")
            if parts[0] != prefix or (prefix == "roms" and parts[1] != system):
                raise ValueError("Unsafe Gaming resource path")
            if item.get("strategy") == "REMOTE_READ":
                range_descriptor(item)
        for game_id, game in catalog["games"].items():
            validate_binding(system, game_id, game)
            launch = game["launch"]
            if any(resources.get(entry, {}).get("kind") != "bios" for entry in launch["bios"]):
                raise ValueError("Unknown Gaming BIOS")
            if "discs" in launch:
                if any(resources.get(entry, {}).get("kind") != "disc" for entry in launch["discs"]):
                    raise ValueError("Unknown Gaming disc")
            elif "port_script" in launch:
                if resources.get(launch["port_script"], {}).get("kind") != "port_script":
                    raise ValueError("Unknown Gaming port script")
                if any(resources.get(entry, {}).get("kind") not in ("port_data", "port_script")
                       for entry in launch["dependencies"]):
                    raise ValueError("Unknown Gaming port dependency")
            elif resources.get(launch["primary"], {}).get("kind") not in ("rom", "disc", "port_data"):
                raise ValueError("Unknown Gaming launch resource")
            disc_dependencies(launch, resources)
        return catalog


def build_zip(catalog):
    """Deterministic catalog.zip payload. The publisher validates before sending."""
    member = zipfile.ZipInfo("catalog.json", (1980, 1, 1, 0, 0, 0))
    member.create_system = 3
    member.external_attr = (stat.S_IFREG | 0o644) << 16
    result = BytesIO()
    with zipfile.ZipFile(result, "w") as archive:
        archive.writestr(member, encode(catalog))
    return result.getvalue()


def prepare_publication(contract, inventories, *, revision, updated_at, key_id,
                        previous_manifest=None, previous_catalogs=None, retired_systems=()):
    """Build changed ZIPs from a completed, local editorial generation."""
    time = datetime.fromisoformat(updated_at)
    if not updated_at.endswith("Z") or time.utcoffset() != timezone.utc.utcoffset(time):
        raise ValueError("Gaming publication timestamp must be UTC")
    previous = (previous_manifest or {"systems": {}})["systems"]
    retired = set(retired_systems)
    if retired & inventories.keys() or not retired <= previous.keys():
        raise ValueError("Invalid Gaming platform retirement")
    systems, objects = {}, {}
    for system, old in previous.items():
        if system in retired or old["state"] == "retired" and system not in inventories:
            systems[system] = (old if old["state"] == "retired" else
                               {"revision": old["revision"] + 1, "state": "retired"})
        elif system not in inventories:
            raise ValueError("Gaming platform missing from completed generation")
    for system, inventory in inventories.items():
        if inventory.keys() != {"games", "resources", "retired_games"}:
            raise ValueError("Invalid Gaming editorial data")
        old = previous.get(system)
        prior_catalog = (previous_catalogs or {}).get(system)
        if old is not None and old["state"] == "active":
            if prior_catalog is None:
                raise ValueError("Missing previous validated Gaming catalogue")
            if all(inventory[key] == prior_catalog[key] for key in inventory):
                systems[system] = old
                continue
        platform_revision = old["revision"] + 1 if old is not None else 1
        data = {"schema": FORMAT, "library_id": contract.library_id, "system": system,
                "revision": platform_revision, **inventory}
        contract.catalog(encode(data), system, platform_revision)
        archive = build_zip(data)
        if len(archive) > PACKAGE_LIMIT:
            raise ValueError("Gaming ZIP exceeds limit")
        path = f"gaming/catalogs/{system}/{system}_{time:%Y%m%d}_r{platform_revision:03d}.zip"
        objects[path] = archive
        systems[system] = {"revision": platform_revision, "state": "active",
                           "package": {"path": path, "bytes": len(archive), "sha256": digest(archive)}}
    manifest = {"schema": FORMAT, "library_id": contract.library_id, "revision": revision,
                "updated_at": updated_at, "key_id": key_id, "systems": systems}
    transition(previous_manifest, contract.manifest(encode(manifest)))
    return manifest, objects


def version_stamp(raw, manifest):
    # Reuse the SHA-256 + UTC convention of catalog.version. Revision drives ordering.
    return f"{digest(raw)}  revision={manifest['revision']}  utc={manifest['updated_at']}\n".encode()


def signature_path(manifest):
    return f"gaming/catalogs/signatures/r{manifest['revision']}.json"


def media_path(descriptor):
    sha = descriptor["sha256"]
    return f"gaming/media/sha256/{sha[:2]}/{sha}"


def transition(previous, current):
    if previous is None:
        return
    if current["revision"] <= previous["revision"]:
        raise ValueError("Gaming revision replay")
    for system, old in previous["systems"].items():
        new = current["systems"].get(system)
        if not new or new["revision"] < old["revision"] or (new != old and new["revision"] == old["revision"]):
            raise ValueError("Gaming platform regression or implicit deletion")


def catalogs_and_media(contract, manifest, packages, previous_catalogs=None):
    catalogs, media, active = {}, {}, set()
    for system, entry in manifest["systems"].items():
        if entry["state"] == "retired":
            continue
        catalog = contract.platform(packages(entry["package"]), manifest, system)
        if active.intersection(catalog["games"]):
            raise ValueError("Duplicate active Gaming identity")
        active.update(catalog["games"])
        old = (previous_catalogs or {}).get(system)
        if old is not None:
            retired = set(catalog["retired_games"])
            if not (old["games"].keys() - catalog["games"].keys()) <= retired or not set(old["retired_games"]) <= retired:
                raise ValueError("Gaming entry removed without tombstone")
        catalogs[system] = catalog
        for game in catalog["games"].values():
            for descriptor in game["media"].values():
                path = media_path(descriptor)
                if path in media and media[path] != descriptor:
                    raise ValueError("Gaming media metadata inconsistent")
                media[path] = descriptor
    if sum(descriptor["bytes"] for descriptor in media.values()) > MEDIA_GENERATION_LIMIT:
        raise ValueError("Gaming generation exceeds the static media budget")
    return catalogs, media


def producer_objects(catalogs):
    for platform in catalogs.values():
        for game_id, game in platform["games"].items():
            binding = game.get("producer")
            if binding:
                for arch, descriptor in binding["manifests"].items():
                    yield game_id, binding, arch, descriptor


def read_publication(contract, transport):
    raw = transport.read(MANIFEST, MANIFEST_LIMIT)
    if raw is None:
        return None, {}
    candidate = contract.manifest(raw)
    manifest = contract.authenticate(raw, fetch(transport, signature_path(candidate), 1024))
    platforms, _ = catalogs_and_media(
        contract, manifest, lambda p: fetch(transport, p["path"], PACKAGE_LIMIT))
    return manifest, platforms


def check_media(raw, descriptor):
    checked_bytes(raw, descriptor["bytes"], descriptor["sha256"], MEDIA_LIMIT)
    kind = descriptor["type"]
    matches = {
        "image/png": raw.startswith(b"\x89PNG\r\n\x1a\n"),
        "image/jpeg": raw.startswith(b"\xff\xd8\xff"),
        "image/webp": raw[:4] == b"RIFF" and raw[8:12] == b"WEBP",
    }
    if not matches.get(kind):
        raise ValueError("Gaming media must be a static image")
    return raw


def fetch(transport, path, limit):
    raw = transport.read(path, limit)
    if type(raw) is not bytes or not 0 < len(raw) <= limit:
        raise ValueError("Gaming object unavailable")
    return raw


def publish(contract, transport, raw, envelope, objects, *, transport_ports=False, before_commit=lambda: None):
    """Publish immutable objects, then CAS the manifest.

    Transport.read(path, maximum) distinguishes absence (None) from errors.
    Transport.put_immutable either confirms exact bytes or raises.
    Transport.compare_and_swap compares the previously observed manifest bytes.
    """
    current = contract.authenticate(raw, envelope)
    previous_raw = transport.read(MANIFEST, MANIFEST_LIMIT)
    if previous_raw == raw:
        previous_sig = fetch(transport, signature_path(current), 1024)
        contract.authenticate(raw, previous_sig)
        return "UNCHANGED"
    previous, old_catalogs, old_media = None, {}, {}
    remote_packages = {}

    def read_package(package):
        path = package["path"]
        if path not in remote_packages:
            remote_packages[path] = fetch(transport, path, PACKAGE_LIMIT)
        return remote_packages[path]

    if previous_raw is not None:
        candidate = contract.manifest(previous_raw)
        previous = contract.authenticate(previous_raw, fetch(transport, signature_path(candidate), 1024))
        old_catalogs, old_media = catalogs_and_media(
            contract, previous, read_package)
    transition(previous, current)
    old_packages = {entry["package"]["path"]: entry["package"] for entry in (previous or {"systems": {}})["systems"].values()
                    if entry["state"] == "active"}

    def package_bytes(package):
        path = package["path"]
        if package == old_packages.get(path):
            return read_package(package)
        return objects[path]

    platforms, media = catalogs_and_media(contract, current, package_bytes, old_catalogs)
    changed = {}
    for entry in current["systems"].values():
        if entry["state"] == "active":
            package = entry["package"]
            if package != old_packages.get(package["path"]):
                changed[package["path"]] = package_bytes(package)
    for path, descriptor in media.items():
        if path not in old_media:
            changed[path] = check_media(objects[path], descriptor)
        elif old_media[path] != descriptor:
            raise ValueError("Gaming media metadata changed under a fixed hash")
        else:
            check_media(fetch(transport, path, MEDIA_LIMIT), descriptor)
    if transport_ports:
        previous_ports = {item["path"]: item for _, _, _, item in producer_objects(old_catalogs)}
        for game_id, binding, arch, item in producer_objects(platforms):
            path = item["path"]
            if path in previous_ports:
                if item != previous_ports[path]:
                    raise ValueError("Producer version must be immutable")
                data = fetch(transport, path, MAX_MANIFEST)
            else:
                data = objects[path]
                changed[path] = data
            bound_manifest(game_id, binding, arch, data)
    before_commit()
    for path, data in changed.items():
        transport.put_immutable(path, data)
        if fetch(transport, path, len(data)) != data:
            raise ValueError("Gaming publication readback")
    before_commit()
    sig_path = signature_path(current)
    transport.put_immutable(sig_path, envelope)
    if fetch(transport, sig_path, 1024) != envelope:
        raise ValueError("Gaming signature readback")
    before_commit()
    if not transport.compare_and_swap(MANIFEST, previous_raw, raw):
        raise ValueError("Concurrent Gaming publisher")
    return "PUBLISHED"


class LocalCatalog:
    """Exclusive namespace provided by the caller. No LOCAL/USB paths enter it."""
    def __init__(self, root, contract):
        self.root = Path(root) / "gaming-catalog-v2"
        self.root.mkdir(mode=0o700, exist_ok=True)
        _private_dir(self.root)
        self.contract = contract

    @contextmanager
    def lock(self):
        with locked(str(self.root / "transaction")):
            yield

    def path(self, family, sha):
        if not isinstance(sha, str) or not SHA.fullmatch(sha):
            raise ValueError("Invalid Gaming cache key")
        return self.root / (family + "-" + sha)

    def save(self, target, data):
        if shutil.disk_usage(self.root).free < len(data):
            raise OSError("Insufficient Gaming catalog space")
        with NamedTemporaryFile(dir=self.root) as scratch:
            scratch.write(data)
            scratch.flush()
            catalog_workspace.publish_file_atomic(scratch.name, target)
        _sync(self.root)

    def state(self):
        path = self.root / "state.json"
        if not path.exists():
            return {"accepted": None, "active": None, "previous": None}
        result = decode(path.read_bytes())
        if set(result) != {"accepted", "active", "previous"} or not result["accepted"] or not result["active"]:
            raise ValueError("Invalid Gaming current state")
        return result

    def load_manifest(self, sha):
        raw = self.path("manifest", sha).read_bytes()
        if digest(raw) != sha:
            raise ValueError("Invalid local Gaming manifest")
        return self.contract.manifest(raw)

    def package(self, descriptor, transport=None):
        target = self.path("zip", descriptor["sha256"])
        try:
            return checked_bytes(target.read_bytes(), descriptor["bytes"], descriptor["sha256"], PACKAGE_LIMIT)
        except (FileNotFoundError, ValueError):
            if transport is None:
                raise
            raw = fetch(transport, descriptor["path"], PACKAGE_LIMIT)
            self.save(target, checked_bytes(raw, descriptor["bytes"], descriptor["sha256"], PACKAGE_LIMIT))
            return raw

    def producer_manifests(self, platforms, transport=None):
        for game_id, binding, arch, item in producer_objects(platforms):
            target = self.path("producer", item["sha256"])
            try:
                bound_manifest(game_id, binding, arch, target.read_bytes())
            except (FileNotFoundError, ValueError):
                if transport is None:
                    raise
                data = fetch(transport, item["path"], MAX_MANIFEST)
                bound_manifest(game_id, binding, arch, data)
                self.save(target, data)

    def sync(self, transport, *, transport_ports=False, before_activate=lambda: None):
        with self.lock():
            state = self.state()
            raw = fetch(transport, MANIFEST, MANIFEST_LIMIT)
            sha = digest(raw)
            if sha == state["accepted"]:
                target = self.path("signature", sha)
                if not target.exists():
                    candidate = self.contract.manifest(raw)
                    envelope = fetch(transport, signature_path(candidate), 1024)
                    self.contract.authenticate(raw, envelope)
                    self.save(target, envelope)
                if transport_ports and not self.path("ports-ready", sha).exists():
                    current = self._authenticate_generation(sha)
                    platforms, _ = catalogs_and_media(self.contract, current, self.package)
                    self.producer_manifests(platforms, transport)
                    self.save(self.path("ports-ready", sha), b"1")
                return "UNCHANGED"
            candidate = self.contract.manifest(raw)
            envelope = fetch(transport, signature_path(candidate), 1024)
            current = self.contract.authenticate(raw, envelope)
            previous, old_catalogs = None, {}
            if state["accepted"] is not None:
                previous = self.load_manifest(state["accepted"])
                old_catalogs, _ = catalogs_and_media(self.contract, previous, self.package)
            transition(previous, current)
            platforms, media = catalogs_and_media(
                self.contract, current, lambda p: self.package(p, transport), old_catalogs)
            if transport_ports:
                self.producer_manifests(platforms, transport)
            for path, descriptor in media.items():
                target = self.path("image", descriptor["sha256"])
                try:
                    check_media(target.read_bytes(), descriptor)
                except (FileNotFoundError, ValueError):
                    self.save(target, check_media(fetch(transport, path, MEDIA_LIMIT), descriptor))
            self.save(self.path("manifest", sha), raw)
            self.save(self.path("signature", sha), envelope)
            self.save(self.path("version", sha), version_stamp(raw, current))
            if transport_ports:
                self.save(self.path("ports-ready", sha), b"1")
            before_activate()
            self.save(self.root / "state.json", encode({"active": sha, "accepted": sha, "previous": state["active"]}))
            return "ACTIVATED"

    def local_view(self):
        state = self.state()
        sha = state["active"]
        if sha is None:
            return {}
        return catalogs_and_media(self.contract, self.load_manifest(sha), self.package)[0]

    def verified_view(self):
        """Snapshot a complete signed generation with no transport fallback."""
        sha, library, catalogs, media = self.verified_index()
        images = {item["sha256"]: self.verified_image(item) for item in media.values()}
        return sha, library, catalogs, images

    def verified_index(self, generation=None):
        """Read local signed metadata without materializing the image library."""
        with self.lock():
            sha = self.state()["active"] if generation is None else generation
            if sha is None:
                raise ValueError("No Gaming catalog is active")
            manifest = self._authenticate_generation(sha)
            catalogs, media = catalogs_and_media(self.contract, manifest, self.package)
            return sha, manifest["library_id"], catalogs, media

    def verified_image(self, item):
        with self.path("image", item["sha256"]).open("rb") as stream:
            return check_media(stream.read(MEDIA_LIMIT + 1), item)

    def _authenticate_generation(self, sha):
        raw = self.path("manifest", sha).read_bytes()
        if digest(raw) != sha:
            raise ValueError("Damaged active Gaming manifest")
        return self.contract.authenticate(raw, self.path("signature", sha).read_bytes())

    def verified_selection(self, system, game_id, *, expected_generation=None):
        game, resources = self.verified_game(system, game_id, expected_generation=expected_generation)
        return game["launch"], resources

    def verified_game(self, system, game_id, *, expected_generation=None):
        """Read a signed active platform from disk with no network fallback."""
        with self.lock():
            sha = self.state()["active"]
            if sha is None:
                raise ValueError("No Gaming catalog is active")
            if expected_generation is not None and sha != expected_generation:
                raise ValueError("Gaming catalog generation changed")
            return self._verified_generation_game(sha, system, game_id)

    def _verified_generation_game(self, sha, system, game_id):
        manifest = self._authenticate_generation(sha)
        entry = manifest["systems"].get(system)
        if not entry or entry["state"] != "active":
            raise ValueError("Gaming platform is unavailable")
        catalog = self.contract.platform(self.package(entry["package"]), manifest, system)
        if game_id not in catalog["games"]:
            raise ValueError("Gaming selection is unavailable")
        return catalog["games"][game_id], catalog["resources"]

    def verified_pinned_game(self, generation, system, game_id, closure):
        """Accept metadata-only refreshes; reject retirement or a changed closure."""
        with self.lock():
            pinned = self._verified_generation_game(generation, system, game_id)
            active = self.state()["active"]
            if active != generation and closure(*pinned) != closure(
                    *self._verified_generation_game(active, system, game_id)):
                raise ValueError("Gaming launch changed since interface pin")
            return pinned

    def verified_port_manifest(self, game_id, arch, *, expected_generation):
        game, _ = self.verified_game("ports", game_id, expected_generation=expected_generation)
        binding = game["producer"]
        descriptor = binding["manifests"][arch]
        raw = self.path("producer", descriptor["sha256"]).read_bytes()
        bound_manifest(game_id, binding, arch, raw)
        return raw

    def rollback(self, *, transport_ports=False):
        with self.lock():
            state = self.state()
            if state["previous"] is None:
                return False
            previous = self._authenticate_generation(state["previous"])
            platforms, media = catalogs_and_media(self.contract, previous, self.package)
            if transport_ports:
                self.producer_manifests(platforms)
            for item in media.values():
                check_media(self.path("image", item["sha256"]).read_bytes(), item)
            state["active"], state["previous"] = state["previous"], state["active"]
            self.save(self.root / "state.json", encode(state))
            return True


def scheduled_catalog(schedule, job, interval, config, action, **policy):
    """One C04/C05 task name per role; callers retain the existing ownership gate."""
    if job not in ("publish", "sync"):
        raise ValueError("Unknown Gaming catalogue job")

    def run():
        try:
            result = action()
            if isinstance(result, persistent_scheduler.Deferred):
                return result
            return result in ("PUBLISHED", "ACTIVATED", "UNCHANGED")
        except OSError:
            return persistent_scheduler.Deferred("gaming_transport_unavailable")
    return schedule.run("gaming_catalog_" + job, interval, config, run, **policy)
