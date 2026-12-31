"""Descriptive, locally browsable GamingCloud view with no execution authority."""
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
from datetime import date
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import time

from . import gaming_catalog as c, gaming_github as github, gaming_local_pilot as r48
from . import gaming_editorial as editorial_v2
from . import gaming_media_store, gaming_media_pins, gaming_timing as timing
from . import gaming_mixed, persistent_scheduler, quiesce as q, storage_retry
from .gaming_resources import ROOTS, relative_path
from .rclone_two_mount_journal import _private_dir, _replace_private, locked

VERSION = "gaming-navigation/1"
LIBRARY = "11111111-2222-4333-8444-555555555555"
BASE = "gaming/navigation/v1/"
MANIFEST = github.NAVIGATION_MANIFEST
PROFILE = Path("/storage/.kodi/userdata/addon_data/service.cloud.masqelec")
DIRECTORY = "gaming-navigation-v1"
LIMIT = 8 * 1024**2
MAX_ENTRIES = 85000
# Native sidecar is included in the same journalled view, never a second floor.
VIEW_LIMIT = 2 * LIMIT + 8192 + 2 * 1024**2
EXCLUSIVE = fcntl.LOCK_EX | fcntl.LOCK_NB
PLATFORM = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
MEDIA = {"cover", "logo", "screenshot"}
EDITORIAL_TEXT = frozenset(("genre", "developer", "publisher", "region", "language"))
EDITORIAL = EDITORIAL_TEXT | {"release_date", "players", "rating"}
ROM_EXTENSIONS = frozenset("""
    7z zip nes fds unf unif gba gb gbc sfc smc fig swc bs st vb z64 n64 v64 nds dsi 3ds cia
    cue chd iso gdi ccd m3u pbp cso rvz gcz wud wux wbfs nrg cdi
    md gen smd 32x gg sms sg pce sgx a26 a52 a78 lnx jag j64 ws wsc ngp ngc
    d64 d71 d81 t64 crt prg adf adz dms hdf ipf lha tzx tap z80 sna dsk trd scl
    rom col int vec min wat pok k7 cas atr atx xex d88 xdf hdm fdi ndc nhd
    uze ard wad pak love pico8 p8 m3u8 toc mds hfe woz nib 2mg mx1 mx2
""".split())
# A BIN can be either a ROM or a data track. Only recognize it as a menu
# entry in cartridge systems with no descriptor at the matching stem.
CART_BIN = frozenset(("atari2600", "atari5200", "atari7800", "genesis", "megadrive", "sega32x", "sms",
                     "colecovision", "intellivision", "odyssey2"))
REDACTED_DIRS = {"__macosx", "saves", "savestates", "states", "screenshots", "userdata", "backups"}


class Deferred(ValueError):
    pass


def game_id(path):
    return "gc-" + c.digest((LIBRARY + "\0" + path).encode())[:32]


def walk_slot(root, guard=lambda: None, *, versions=None):
    """Scan only names/stat on four rooted directories. Never open payloads."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    count = 0

    def scan(fd, prefix, device):
        nonlocal count
        guard()
        with os.scandir(fd) as catalog:
            for entry in catalog:
                if entry.name.startswith(".") or entry.name.casefold() in REDACTED_DIRS:
                    continue
                count += 1
                if count > MAX_ENTRIES * 2:
                    raise ValueError("Gaming inventory exceeds its listing budget")
                path = prefix + "/" + entry.name
                info = entry.stat(follow_symlinks=False)
                if info.st_dev != device:
                    raise ValueError("Unexpected filesystem inside Gaming slot")
                if stat.S_ISDIR(info.st_mode):
                    if path.count("/") >= 24:
                        raise ValueError("Gaming inventory path is too deep")
                    child = os.open(entry.name, flags, dir_fd=fd)
                    try:
                        # Opening through the parent fd and matching its observed
                        # inode fences replacement between list and traversal.
                        opened = os.fstat(child)
                        if (opened.st_dev, opened.st_ino) != (device, info.st_ino):
                            raise ValueError("Gaming directory changed during inventory")
                        yield from scan(child, path, device)
                    finally:
                        os.close(child)
                elif stat.S_ISREG(info.st_mode) and info.st_size > 0:
                    try:
                        relative_path(path)
                    except ValueError:
                        continue
                    if versions is not None:
                        versions[path] = c.digest(c.encode([path, info.st_size, info.st_mtime_ns]))
                    yield path

    fd = os.open(root, flags)
    try:
        device = os.fstat(fd).st_dev
        for parent in sorted(ROOTS):
            child = os.open(parent, flags, dir_fd=fd)
            try:
                if os.fstat(child).st_dev != device:
                    raise ValueError("Unexpected Gaming source")
                yield from scan(child, parent, device)
            finally:
                os.close(child)
    finally:
        os.close(fd)


def choices(paths):
    """Classify content independently of the set of supported engines."""
    paths = sorted(set(paths))
    seen = set(paths)
    if len(paths) > MAX_ENTRIES:
        raise ValueError("Gaming inventory exceeds its file budget")
    for path in paths:
        try:
            parts = relative_path(path).split("/")
        except ValueError:
            continue
        if any(part.startswith(".") or part.casefold() in REDACTED_DIRS for part in parts):
            continue
        file = PurePosixPath(path)
        suffix = file.suffix.lstrip(".").lower()
        if parts[0] == "roms" and PLATFORM.fullmatch(parts[1]):
            platform = parts[1]
            # Neo Geo system BIOS is a dependency, not a game.
            if (platform in {
                    "arcade", "mame", "mame2000", "mame2003",
                    "mame2003plus", "mame2010", "fbneo",
                    "fba", "neogeo"}
                    and file.name.casefold() == "neogeo.zip"):
                continue
            if suffix not in ROM_EXTENSIONS and not (suffix == "bin" and platform in CART_BIN
                    and not {str(file.with_suffix(ext)) for ext in (".cue", ".gdi", ".m3u")} & seen):
                continue
        elif parts[0] == "ports_scripts" and len(parts) == 2 and suffix == "sh":
            platform = "ports"
        else:
            continue
        # Native executables and archives can be visible but never gain a
        # launch right from this classification.
        yield path, platform, suffix, file.stem


def annotations(platforms):
    results = {}
    for platform in platforms.values():
        for game in platform["games"].values():
            launch = game["launch"]
            primary = launch.get("primary") or launch.get("port_script")
            if primary is None:
                primary = launch["discs"][0]
            path = platform["resources"][primary]["path"]
            results[path] = {field: game.get(field, default) for field, default in
                             (("title", ""), ("description", ""), ("media", {}))}
    return results


def editorial(source):
    """Map existing C12 public editorial fields to the inventory path."""
    if source is not None:
        try:
            _, library, platforms, _ = source.verified_index()
            return (annotations(platforms), None) if library == LIBRARY else ({}, None)
        except (OSError, ValueError, RuntimeError, KeyError, TypeError):
            pass
    return {}, None


def editorial_handoff(inbox):
    """Use a completed C13 export for presentation only."""
    from .gaming_catalog_runtime import editorial_snapshot, read_handoff

    marker = read_handoff(inbox, "ready.json", 4096)
    ready = c.decode(marker)
    if set(ready) != {"schema", "sha256"} or ready["schema"] != 1 or not fullmatch(c.SHA, ready["sha256"]):
        raise ValueError("Invalid Gaming editorial completion")
    prefix = "generations/" + ready["sha256"] + "/"
    raw = read_handoff(inbox, prefix + "editorial.json")
    if c.digest(raw) != ready["sha256"]:
        raise ValueError("Gaming editorial snapshot changed")
    entries = annotations(editorial_snapshot(raw)["platforms"])

    def asset(image):
        if read_handoff(inbox, "ready.json", 4096) != marker:
            raise Deferred("gaming_navigation_editorial_changed")
        return c.check_media(read_handoff(inbox, prefix + c.media_path(image), c.MEDIA_LIMIT), image)

    return entries, asset


def index(paths, annotations=None, *, versions=None, resolver=False):
    rows = {}
    annotations = annotations or {}
    for path, platform, fmt, label in choices(paths):
        source = annotations.get(path, {})
        key = game_id(path)
        if key in rows:
            raise ValueError("Gaming navigation identity collision")
        title, description, media = (source.get("title"), source.get("description"), source.get("media"))
        images = {name: image for name, image in media.items() if name in MEDIA and image_descriptor(image)
                  } if isinstance(media, dict) else {}
        rows[key] = {"platform": platform, "format": fmt,
                     "title": title if text(title, 256) else label.strip()[:256] or key,
                     "description": description if text(description, 4096, empty=True) else "",
                     "images": images,
                     "availability": "UNVERIFIED"}
        rows[key].update(editorial_fields(source))
        if versions is not None:
            rows[key]["resource_revision"] = versions[path]
        if resolver:
            rows[key]["relative_path"] = path
    return {"schema": VERSION, "library": LIBRARY, "games": rows}


def fullmatch(pattern, item):
    return isinstance(item, str) and pattern.fullmatch(item) is not None


def text(value, maximum, *, empty=False):
    return (isinstance(value, str) and (empty or bool(value.strip())) and len(value) <= maximum
            and all(char in "\n\t" or (ord(char) >= 32 and ord(char) != 127) for char in value))


def editorial_fields(source):
    """Project optional presentation fields; never use them for admission."""
    result = {}
    for key in EDITORIAL_TEXT:
        value = source.get(key)
        if text(value, 256):
            result[key] = value
    value = source.get("release_date")
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        try:
            date.fromisoformat(value)
            result["release_date"] = value
        except ValueError:
            pass
    value = source.get("players")
    if type(value) is int and 1 <= value <= 2**31 - 1:
        result["players"] = value
    elif isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,8}[-–][1-9][0-9]{0,8}", value):
        low, high = map(int, re.split("[-–]", value))
        if low <= high:
            result["players"] = value
    value = source.get("rating")
    if type(value) in (int, float) and 0 <= value <= 1:
        result["rating"] = value
    return result


def image_descriptor(image):
    return (isinstance(image, dict) and set(image) == {"bytes", "sha256", "type"}
            and fullmatch(c.SHA, image["sha256"]) and type(image["bytes"]) is int
            and 1 <= image["bytes"] <= c.MEDIA_LIMIT
            and image["type"] in ("image/png", "image/jpeg", "image/webp"))


def validate_index(raw):
    obj = c.decode(raw)
    if (set(obj) != {"schema", "library", "games"} or obj["schema"] != VERSION or obj["library"] != LIBRARY
            or not isinstance(obj["games"], dict) or len(obj["games"]) > MAX_ENTRIES):
        raise ValueError("Invalid Gaming navigation schema")
    for key, row in obj["games"].items():
        if (not re.fullmatch(r"gc-[a-f0-9]{32}", key) or not isinstance(row, dict)
                or set(row) - ({"resource_revision", "relative_path"} | EDITORIAL) != {
                    "platform", "format", "title", "description", "images", "availability"}
                or ("resource_revision" in row and not fullmatch(c.SHA, row["resource_revision"]))
                or not fullmatch(PLATFORM, row["platform"])
                or not fullmatch(PLATFORM, row["format"])
                or not text(row["title"], 256) or not text(row["description"], 4096, empty=True)
                or row["availability"] != "UNVERIFIED"
                or not isinstance(row["images"], dict) or not row["images"].keys() <= MEDIA):
            raise ValueError("Invalid Gaming navigation entry")
        if "relative_path" in row:
            path = relative_path(row["relative_path"])
            if game_id(path) != key or not any(
                    system == row["platform"] and fmt == row["format"]
                    for _, system, fmt, _ in choices([path])):
                raise ValueError("Invalid Gaming resolution entry")
        for image in row["images"].values():
            if not image_descriptor(image):
                raise ValueError("Invalid Gaming navigation image")
    return obj


def manifest(raw):
    value = c.decode(raw)
    if (set(value) != {"schema", "library", "revision", "bytes", "generation"}
            or value["schema"] != VERSION or value["library"] != LIBRARY
            or type(value["revision"]) is not int or not 1 <= value["revision"] <= 2**53 - 1
            or type(value["bytes"]) is not int or not 1 <= value["bytes"] <= LIMIT
            or not fullmatch(c.SHA, value["generation"])):
        raise ValueError("Invalid Gaming navigation manifest")
    return value


def split_index(data):
    public = {"schema": data["schema"], "library": data["library"], "games": {}}
    paths = {}
    for identity, row in data["games"].items():
        public["games"][identity] = {k: v for k, v in row.items() if k != "relative_path"}
        if "relative_path" in row:
            paths[identity] = row["relative_path"]
    return public, paths


def resolver_object(m, paths):
    return {"library": LIBRARY, "generation": m["generation"], "paths": paths}


def resolver_path(m):
    return BASE + "resolver-" + m["generation"] + ".json"


def binding_path(m):
    return BASE + "binding-" + str(m["revision"]) + "-" + m["generation"] + ".json"


def binding_body(m, resolver):
    return {"schema": "gaming-resolution/1", "manifest": m,
            "resolver_sha256": c.digest(c.encode(resolver))}


def navigation_key():
    from .gaming_storage import read_private

    path = PROFILE / DIRECTORY / "navigation-public.pem"
    try:
        key = read_private(path)
    except FileNotFoundError:
        key = r48.Pilot(r48.PROFILE, "").trusted_key()
        _private_dir(path.parent)
        _replace_private(path, key)
    if c.digest(key) != r48.KEY_SHA256:
        raise ValueError("Untrusted Gaming navigation authority")
    return key


def authenticate_binding(m, resolver, binding, *, public_key=None):
    from base64 import b64decode
    from .firmware_signature import verify_signature

    body = binding_body(m, resolver)
    if set(binding) != {"body", "signature"} or binding["body"] != body:
        raise ValueError("Gaming resolution binding mismatch")
    key = navigation_key() if public_key is None else public_key
    if public_key is not None and c.digest(key) != r48.KEY_SHA256:
        raise ValueError("Untrusted Gaming navigation authority")
    verify_signature(b"masqelec-gaming-resolution-v1\\0" + c.encode(body),
                     b64decode(binding["signature"], validate=True), key)
    return binding


def sign_binding(m, resolver, directory, *, public_key=None):
    from base64 import b64encode
    from tempfile import NamedTemporaryFile
    import subprocess
    from .gaming_storage import read_private

    body = binding_body(m, resolver)
    key = read_private(directory / "navigation-signing.pem")
    with NamedTemporaryFile(dir=directory) as message, NamedTemporaryFile(dir=directory) as sealed:
        message.write(b"masqelec-gaming-resolution-v1\\0" + c.encode(body))
        message.flush()
        sealed.write(key)
        sealed.flush()
        result = subprocess.run(["/usr/bin/openssl", "pkeyutl", "-sign", "-rawin",
                                 "-inkey", sealed.name, "-in", message.name],
                                capture_output=True, check=True, timeout=5)
    return authenticate_binding(m, resolver, {"body": body, "signature": b64encode(result.stdout).decode("ascii")},
                                public_key=public_key)


def validate_resolver(m, indexed, resolver):
    if (set(resolver) != {"library", "generation", "paths"}
            or resolver["library"] != LIBRARY or resolver["generation"] != m["generation"]
            or resolver["paths"].keys() != indexed["games"].keys()):
        raise ValueError("Invalid Gaming resolution index")
    for identity, path in resolver["paths"].items():
        row = indexed["games"][identity]
        if (relative_path(path) != path or game_id(path) != identity
                or not row.get("resource_revision") or not any(
                    system == row["platform"] and fmt == row["format"]
                    for _, system, fmt, _ in choices([path]))):
            raise ValueError("Invalid Gaming resolution path")
    return resolver


def has_native(indexed):
    return any(row.get("format") == "native" for row in indexed["games"].values())


def validate_bound_view(view):
    """Validate both signed objects before any activation or recovery."""
    keys = {"manifest", "index", "resolver", "binding"}
    if not isinstance(view, dict) or set(view) not in (keys, keys | {"native"}):
        raise ValueError("Invalid signed Gaming view")
    m = manifest(c.encode(view["manifest"]))
    if "native" in view:
        from . import gaming_native_navigation as nn, native_port_manifest as native
        # verify_parts authenticates the entire index, resolver and native row.
        nn.verify_parts(m, view["index"], view["resolver"], view["binding"],
                        native.canonical(view["native"]))
    else:
        indexed = validate_index(c.checked_bytes(c.encode(view["index"]), m["bytes"],
                                                 m["generation"], LIMIT))
        if has_native(indexed):
            raise ValueError("NATIVE_CATALOG_REQUIRED")
        validate_resolver(m, indexed, view["resolver"])
        authenticate_binding(m, view["resolver"], view["binding"])
    return m


def object_path(value):
    return BASE + "index-" + value["generation"] + ".json"


def complete(transport, value):
    raw = c.fetch(transport, object_path(value), LIMIT)
    return validate_index(c.checked_bytes(raw, value["bytes"], value["generation"], LIMIT))


@dataclass
class Store:
    root: Path

    def __post_init__(self):
        info = self.root.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o022):
            raise ValueError("Unsafe Gaming userdata directory")
        self.directory = self.root / DIRECTORY
        self.directory.mkdir(mode=0o700, exist_ok=True)
        _private_dir(self.directory)
        self.path = self.directory / "view.json"

    def cache_paths(self):
        return (self.path, self.directory / "revision-floor.json",
                PROFILE / DIRECTORY / "navigation-public.pem")

    def read(self):
        # Serialize recovery and snapshot authentication with activation.
        with timing.stage("snapshot-lock"):
            with self.media_pins().lock():
                return self._read_locked()

    def _read_locked(self):
        # Caller holds the media transaction lock, including pin acquisition.
        with timing.stage("activation-recovery"):
            self._recover_activation_locked()
        from . import gaming_snapshot_cache
        cache = gaming_snapshot_cache.active()
        with timing.stage("snapshot-read"):
            return cache.read(self) if cache is not None else self._read_uncached()

    def media_ready_view(self, view):
        from . import gaming_snapshot_cache
        cache = gaming_snapshot_cache.active()
        if cache is not None and cache.contains(view):
            return cache.media_ready(self, view)
        return self.media_ready(view["index"])

    def _read_uncached(self):
        try:
            with self.path.open("rb") as stream:
                raw = stream.read(VIEW_LIMIT + 1)
        except FileNotFoundError:
            return None
        if len(raw) > VIEW_LIMIT:
            raise ValueError("Stored Gaming navigation is oversized")
        view = c.decode(raw)
        if not isinstance(view, dict):
            raise ValueError("Invalid stored Gaming navigation view")
        if set(view) == {"manifest", "index"}:
            m = manifest(c.encode(view["manifest"]))
            indexed = validate_index(c.checked_bytes(c.encode(view["index"]),
                                                     m["bytes"], m["generation"], LIMIT))
            if has_native(indexed):
                raise ValueError("NATIVE_CATALOG_REQUIRED")
        else:
            m = validate_bound_view(view)
            self.check_floor(m)
        return view

    def revision_floor(self):
        from .gaming_storage import read_private
        try:
            return manifest(read_private(self.directory / "revision-floor.json"))
        except FileNotFoundError:
            return None

    def check_floor(self, m):
        floor = self.revision_floor()
        if floor and (m["revision"] < floor["revision"] or
                      (m["revision"] == floor["revision"] and m != floor)):
            raise ValueError("Gaming navigation rollback or revision conflict")

    def media_pins(self):
        return gaming_media_pins.Pins(self.directory)

    @contextmanager
    def activation_lock(self, guard=lambda: None):
        # Retry acquisition only: never replay a partially executed write.
        deadline = time.monotonic() + 10
        while True:
            guard()
            lock = self.media_pins().lock()
            try:
                lock.__enter__()
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise Deferred("gaming_navigation_activation_busy")
                time.sleep(0.05)
                continue
            break
        try:
            yield
        finally:
            lock.__exit__(None, None, None)

    def _record_changes_locked(self, view):
        """One bounded transition, never a second catalogue or revision floor."""
        try:
            previous = self._read_locked()
        except (OSError, ValueError, TypeError, KeyError):
            previous = None
        target = view["manifest"]
        if previous and previous["manifest"] == target:
            return
        old = previous["index"]["games"] if previous and "binding" in previous else {}
        new = view["index"]["games"]
        record = {"from": previous["manifest"]["generation"] if previous and "binding" in previous else None,
                  "to": target["generation"],
                  "upsert": sorted(gid for gid, row in new.items() if old.get(gid) != row),
                  "removed": sorted(old.keys() - new.keys())}
        _replace_private(self.directory / "changes-v1.json", c.encode(record))

    def changes(self, generation):
        """Return one authenticated active transition or explicit full recovery."""
        with self.media_pins().lock():
            view = self._read_locked()
            if not view or "binding" not in view or "resolver" not in view:
                return {"result": "UNAVAILABLE"}
            target = view["manifest"]
            if generation == target["generation"]:
                return {"result": "UNCHANGED", "manifest": target}
            fallback = {"result": "SNAPSHOT_REQUIRED", "manifest": target}
            try:
                record = c.decode(gaming_media_store.read_private_document(
                    self.directory / "changes-v1.json", 2 * LIMIT))
                if (set(record) != {"from", "to", "upsert", "removed"}
                        or record["from"] != generation or record["to"] != target["generation"]):
                    return fallback
                upsert, removed = record["upsert"], record["removed"]
                games = view["index"]["games"]
                if (not isinstance(upsert, list) or not isinstance(removed, list)
                        or any(not fullmatch(re.compile(r"gc-[a-f0-9]{32}"), gid)
                               for gid in upsert + removed)
                        or len(upsert) != len(set(upsert)) or len(removed) != len(set(removed))
                        or any(gid not in games for gid in upsert)
                        or any(gid in games for gid in removed)):
                    return fallback
                return {"result": "OK", "manifest": target,
                        "upsert": {gid: games[gid] for gid in upsert}, "removed": removed}
            except (OSError, ValueError, TypeError, KeyError):
                return fallback

    def activate(self, m, indexed, resolver, binding, *, guard=lambda: None, native=None):
        from .rclone_two_mount_journal import _sync

        with self.activation_lock(guard):
            guard()
            self._recover_activation_locked()
            self.check_floor(m)
            view = {"manifest": m, "index": indexed, "resolver": resolver, "binding": binding}
            if native is not None:
                view["native"] = native
            validate_bound_view(view)
            pending = self.directory / "view-pending.json"
            payload = c.encode(view)
            if len(payload) > VIEW_LIMIT:
                raise ValueError("Oversized Gaming view")

            # The transition is usable only if the active generation matches.
            # A crash before activation may lose the previous delta, but never
            # exposes unpublished content: callers explicitly request a snapshot.
            self._record_changes_locked(view)
            # Allocate and persist the complete candidate first.
            _replace_private(pending, payload)

            # The revision floor must remain monotonic.
            _replace_private(
                self.directory / "revision-floor.json",
                c.encode(m),
            )

            # Commit without writing another full catalogue.
            os.replace(pending, self.path)
            _sync(self.directory)

    def recover_activation(self):
        with self.media_pins().lock():
            return self._recover_activation_locked()

    def _recover_activation_locked(self):
        from .rclone_two_mount_journal import _sync

        pending = self.directory / "view-pending.json"

        try:
            raw = gaming_media_store.read_private_document(
                pending, VIEW_LIMIT,
            )
        except FileNotFoundError:
            return False

        if len(raw) > VIEW_LIMIT:
            raise ValueError("Oversized pending Gaming view")

        view = c.decode(raw)

        m = validate_bound_view(view)

        floor = self.revision_floor()

        if floor != m:
            # The floor was not committed. Keep the active view.
            pending.unlink()
            _sync(self.directory)
            return False

        os.replace(pending, self.path)
        _sync(self.directory)

        return True

    def image_root(self):
        return gaming_media_store.directory(
            self.directory / "images"
        )

    def media_receipt_path(self, data):
        generation = c.digest(c.encode(data))
        return self.directory / ("media-receipt-" + generation + ".json")

    def media_ready(self, data):
        from .gaming_storage import read_private

        try:
            receipt = c.decode(
                gaming_media_store.read_private_document(
                    self.media_receipt_path(data), 2 * LIMIT,
                )
            )

            return gaming_media_store.verify_generation(
                self.image_root(), data, receipt,
            )

        except (OSError, ValueError, TypeError, KeyError):
            return False

    def images(self, data, transport, *, batch=None, guard=lambda: None):
        items = gaming_media_store.descriptors(data)
        objects = self.image_root()

        if self.media_ready(data):
            return

        # Reuse only identities from the authenticated active generation.
        previous_items, previous_receipt = {}, {}
        try:
            previous = self.read()
            if previous and "binding" in previous and "resolver" in previous:
                previous_items = gaming_media_store.descriptors(previous["index"])
                candidate = c.decode(gaming_media_store.read_private_document(
                    self.media_receipt_path(previous["index"]), 2 * LIMIT,
                ))
                if isinstance(candidate, dict) and candidate.keys() == previous_items.keys():
                    previous_receipt = candidate
        except (OSError, ValueError, TypeError, KeyError):
            pass

        receipt = {}
        reused = 0
        local_count = 0
        remote_count = 0

        def fetch_image(image):
            nonlocal local_count, remote_count

            guard()

            if batch is not None:
                try:
                    raw = batch.verified_image(image)
                except FileNotFoundError:
                    pass
                else:
                    local_count += 1
                    return raw

            raw = c.fetch(
                transport, c.media_path(image), c.MEDIA_LIMIT,
            )
            remote_count += 1
            return raw

        for digest, image in items.items():
            guard()

            if previous_items.get(digest) == image and digest in previous_receipt:
                try:
                    observed = gaming_media_store.identity(
                        gaming_media_store.object_path(objects, digest), image,
                    )
                except (OSError, ValueError):
                    pass
                else:
                    if observed == previous_receipt[digest]:
                        receipt[digest] = observed
                        reused += 1
                        continue

            path = gaming_media_store.ensure(
                objects,
                image,
                fetch_image,
            )

            receipt[digest] = gaming_media_store.identity(
                path, image,
            )

        guard()

        _replace_private(
            self.media_receipt_path(data),
            c.encode(receipt),
        )

        print(
            "[EDITORIAL] Persistent media ready: "
            f"objects={len(receipt)} "
            f"local={local_count} remote={remote_count} reused={reused}",
            flush=True,
        )

    def sync(self, transport, guard=lambda: None):
        with locked(str(self.directory / "update")):
            try:
                before = self.read()
            except (ValueError, OSError, KeyError, TypeError):
                before = None
            m = manifest(c.fetch(transport, MANIFEST, 4096))
            self.check_floor(m)
            if before:
                current = before["manifest"]
                if m["revision"] <= current["revision"]:
                    if m != current:
                        raise ValueError("Stale or conflicting Gaming navigation revision")
                    if "resolver" in before:
                        # Reuse the receipt of the already authenticated generation.
                        if not self.media_ready_view(before):
                            self.images(before["index"], transport, guard=guard)
                        guard()
                        with self.media_pins().lock():
                            self._recover_activation_locked()
                            self.check_floor(m)
                            if self.revision_floor() != m:
                                _replace_private(
                                    self.directory / "revision-floor.json",
                                    c.encode(m),
                                )
                        return "UNCHANGED"
            indexed = complete(transport, m)
            if before and before["index"]["games"] and not indexed["games"]:
                raise ValueError("Empty navigation update would discard the library")
            resolver = c.decode(c.fetch(transport, resolver_path(m), LIMIT))
            binding = c.decode(c.fetch(transport, binding_path(m), 4096))
            native_envelope = None
            view = {"manifest": m, "index": indexed, "resolver": resolver, "binding": binding}
            if has_native(indexed):
                from . import gaming_native_catalog as nc, native_port_manifest as native
                raw = c.fetch(transport, nc.object_path(m), nc.LIMIT)
                native_envelope = native.decode(raw)
                if native.canonical(native_envelope) != raw:
                    raise ValueError("NATIVE_CATALOG_ENVELOPE")
                view["native"] = native_envelope
            validate_bound_view(view)
            self.images(indexed, transport, guard=guard)
            guard()
            if native_envelope is None:
                self.activate(m, indexed, resolver, binding, guard=guard)
            else:
                self.activate(m, indexed, resolver, binding, guard=guard, native=native_envelope)
            return "ACTIVATED"

    def publish(self, transport, data, guard=lambda: None, *, now=time.time, preserve_metadata=False,
                asset=None, editorial_mode=False, batch=None, authorize_editorial=lambda: None):
        with locked(str(self.directory / "publish")):
            previous = transport.read(MANIFEST, 4096)
            old = manifest(previous) if previous is not None else None
            if old:
                self.check_floor(old)
            elif self.revision_floor():
                raise ValueError("Gaming navigation manifest disappeared")
            # Reuse only an authenticated local view matching the remote manifest.
            # Editorial transactions retain independent remote verification.
            old_data = None
            cached = None
            if old and batch is None:
                try:
                    cached = self.read()
                except (ValueError, OSError, KeyError, TypeError):
                    cached = None
                if cached and cached["manifest"] == old and "binding" in cached:
                    old_data = cached["index"]
            if old and old_data is None:
                old_data = complete(transport, old)
            if has_native(data) or (old_data and has_native(old_data)):
                raise Deferred("gaming_native_publication_requires_ubuntu")
            remote_resolver = remote_binding = None
            if editorial_mode and old:
                if cached and cached["manifest"] == old and "binding" in cached:
                    remote_resolver = cached["resolver"]
                    remote_binding = cached["binding"]
                else:
                    resolver = validate_resolver(old, old_data, c.decode(c.fetch(transport, resolver_path(old), LIMIT)))
                    remote_binding = c.decode(c.fetch(transport, binding_path(old), 4096))
                    authenticate_binding(old, resolver, remote_binding)
                    remote_resolver = resolver
                known_generations = editorial_v2.history(self.directory, old["generation"])
            else:
                known_generations = editorial_v2.history(self.directory) if editorial_mode else frozenset()
            if old_data and (preserve_metadata or editorial_mode):
                for identity, row in data["games"].items():
                    prior = old_data["games"].get(identity)
                    if prior and row.get("resource_revision") and row["resource_revision"] == prior.get("resource_revision"):
                        for key in ("title", "description"):
                            row[key] = prior[key]
                        # Never share mutable image descriptors with an
                        # authenticated snapshot used by other workers.
                        row["images"] = {
                            label: dict(image)
                            for label, image in prior["images"].items()
                        }
                        row.update(editorial_fields(prior))
            results = None
            editorial_rejected = False
            if batch is not None:
                if not editorial_mode:
                    raise ValueError("Editorial publication not enabled")
                try:
                    results = batch.merge(data, known_generations, transport, guard, authorize_editorial)
                except editorial_v2.BatchRejected:
                    # Reject before any row changes. Keep inventory independent.
                    batch = None
                    editorial_rejected = True
            known = {image["sha256"]: image for row in (old_data or {"games": {}})["games"].values()
                     for image in row["images"].values()}
            accepted = {}
            for row in data["games"].values():
                for label, image in tuple(row["images"].items()):
                    path = c.media_path(image)
                    checksum = image["sha256"]
                    if checksum not in accepted:
                        try:
                            verified = (
                                batch is not None
                                and getattr(batch, "verified_media", {}).get(
                                    checksum
                                ) == image
                            )
                            if known.get(checksum) != image and not verified:
                                existing = transport.read(path, c.MEDIA_LIMIT)
                                if existing is None and asset is not None:
                                    result = c.check_media(asset(image), image)
                                    transport.put_immutable(path, result)
                                else:
                                    c.check_media(existing, image)
                            accepted[checksum] = image
                        except Deferred:
                            raise
                        except (FileNotFoundError, ValueError):
                            accepted[checksum] = None
                    if accepted[checksum] != image:
                        if batch is not None:
                            raise ValueError("Editorial publication lost a referenced image")
                        del row["images"][label]
            data, paths = split_index(data)
            raw = c.encode(data)
            if len(raw) > LIMIT or not validate_index(raw)["games"]:
                raise ValueError("Empty or oversized Gaming navigation publication")
            generation = c.digest(raw)

            def finish(status, m):
                if batch is not None:
                    guard()
                    authorize_editorial()
                    # Re-read the authoritative manifest and signed view before ACK.
                    if manifest(c.fetch(transport, MANIFEST, 4096)) != m or complete(transport, m) != data:
                        raise Deferred("gaming_editorial_publication_changed")
                    resolver = validate_resolver(m, data, c.decode(c.fetch(transport, resolver_path(m), LIMIT)))
                    authenticate_binding(m, resolver, c.decode(c.fetch(transport, binding_path(m), 4096)))
                    with self.activation_lock(guard):
                        self._recover_activation_locked()
                        view = self._read_uncached()
                    if not view or view["manifest"] != m or view["index"] != data or "binding" not in view:
                        raise Deferred("gaming_editorial_local_activation_pending")
                    batch.acknowledge(view, results)
                return "EDITORIAL_BATCH_PENDING" if editorial_rejected else status

            if old and old["generation"] == generation:
                try:
                    local = self.read()
                except (ValueError, OSError, KeyError, TypeError):
                    local = None
                if local and local["manifest"] == old and "binding" in local:
                    self.images(data, transport, batch=batch, guard=guard)
                    return finish("UNCHANGED", old)
                self.images(data, transport, batch=batch, guard=guard)
                guard()
                resolver = validate_resolver(old, data, resolver_object(old, paths))
                if remote_resolver is not None:
                    if resolver != remote_resolver:
                        raise ValueError("Published Gaming resolver differs")
                    binding = remote_binding
                else:
                    binding = sign_binding(old, resolver, self.directory)
                    transport.put_immutable(resolver_path(old), c.encode(resolver))
                    transport.put_immutable(binding_path(old), c.encode(binding))
                self.activate(old, data, resolver, binding, guard=guard)
                return finish("UNCHANGED", old)
            if old_data:
                removed = old_data["games"].keys() - data["games"].keys()
                if removed:
                    key = c.digest(c.encode([old["generation"], sorted(data["games"])]))
                    candidate = q.read_state(self.directory, "removal")
                    if (not candidate or candidate["key"] != key or candidate["time"] > now()):
                        q.write_state(self.directory, "removal", {"key": key, "time": now()})
                        raise Deferred("gaming_navigation_removal_pending")
                    if now() - candidate["time"] < 300:
                        raise Deferred("gaming_navigation_removal_pending")
            m = {"schema": VERSION, "library": LIBRARY, "generation": generation,
                 "revision": old["revision"] + 1 if old else 1, "bytes": len(raw)}
            resolver = validate_resolver(m, data, resolver_object(m, paths))
            if len(c.encode(resolver)) > LIMIT:
                raise ValueError("Oversized Gaming resolution index")
            binding = sign_binding(m, resolver, self.directory)
            if batch is not None:
                authorize_editorial()
                batch.check()
            def publication_guard():
                guard()
                if batch is not None:
                    authorize_editorial()
                    batch.check()

            print(
                "[EDITORIAL] Navigation publication: "
                f"revision={m['revision']} index_bytes={len(raw)}",
                flush=True,
            )

            transport.put_navigation_grouped(
                {
                    resolver_path(m): c.encode(resolver),
                    binding_path(m): c.encode(binding),
                    object_path(m): raw,
                },
                publication_guard,
            )
            if complete(transport, m) != data:
                raise ValueError("Gaming navigation publisher readback differs")
            self.images(data, transport, batch=batch, guard=guard)
            guard()
            if batch is not None:
                authorize_editorial()
                batch.check()
            if not transport.compare_and_swap(MANIFEST, previous, c.encode(m)):
                raise Deferred("gaming_navigation_publisher_conflict")
            guard()
            self.activate(m, data, resolver, binding, guard=guard)
            (self.directory / "removal").unlink(missing_ok=True)
            return finish("PUBLISHED", m)


def signed_source(boot):
    """Use the existing pinned C12 authority, independently of navigation."""
    try:
        _private_dir(r48.PROFILE)
        _private_dir(r48.PROFILE / "gaming-catalog-v2")
        pilot = r48.Pilot(r48.PROFILE, boot)
        from .gaming_catalog_runtime import schema_validator
        return c.LocalCatalog(r48.PROFILE, c.Contract(
            LIBRARY, {"r47-master-ng-lab": pilot.trusted_key()}, schema_validator()))
    except (OSError, ValueError, ImportError):
        return None


def direct_receipts():
    from .gaming_remote_direct import receipts
    return receipts()


def tick(schedule, role, profile, online, stopping):
    if role not in ("MASTER", "CLIENT") or not online or stopping() or q.closed(q.ROOT):
        return
    # All appliances are consumers. MASTER retains its unrelated multimedia
    # role and its explicitly authorized local download-manifest pilot.
    store = Store(Path(profile))

    def guard():
        if stopping() or q.closed(q.ROOT):
            raise BlockingIOError("Gaming navigation deferred during Gaming")

    def action():
        try:
            with q.operation(q.ROOT, worker="gaming_navigation"):
                guard()
                settings = q.read_state(store.directory, "transport.json") or {}
                if set(settings) - {"read_token", "publish_token"}:
                    raise ValueError("Invalid navigation transport settings")
                # Ignore a legacy write token; never pass it to the requester.
                remote = github.consumer_transport(read_token=settings.get("read_token"), guard=guard)
                status = store.sync(remote, guard)
                return status in ("UNCHANGED", "ACTIVATED")
        except Deferred as error:
            print("[GAMING NAVIGATION] Deferred: " + str(error), flush=True)
            return persistent_scheduler.Deferred(str(error))
        except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
            print("[GAMING NAVIGATION] Failure: " + type(error).__name__, flush=True)
            return persistent_scheduler.Deferred("gaming_navigation_" + type(error).__name__.lower())

    schedule.run("gaming_navigation_sync", 300, (VERSION, github.LAB_BRANCH, "consumer/1"),
                 action, cooldown=0, independent=True)


def resolve(session, boot, system, identity, generation):
    from . import gaming

    if (not gaming.uuid_text(session) or not gaming.uuid_text(boot) or not fullmatch(PLATFORM, system)
            or not re.fullmatch(r"gc-[a-f0-9]{32}", identity) or not fullmatch(c.SHA, generation)
            or boot != gaming.BOOT.read_text().strip()):
        return {"result": "BLOCKED", "reason": "INVALID_SELECTION"}
    view = Store(PROFILE).read()
    if not view or "binding" not in view or "resolver" not in view:
        return {"result": "BLOCKED", "reason": "NAVIGATION_UNAVAILABLE"}
    row = view["index"]["games"].get(identity)
    if generation != view["manifest"]["generation"] or not row or row["platform"] != system:
        return {"result": "BLOCKED", "reason": "NAVIGATION_CHANGED"}
    if row["format"] == "native":
        return {"result": "BLOCKED", "reason": "NATIVE_RUNTIME_HOLD"}
    mixed = gaming_mixed.configured(boot)
    if mixed is None:
        return {"result": "BLOCKED", "reason": "MIXED_DISABLED"}
    with q._lock("admission", EXCLUSIVE, q.ROOT):
        mixed.interface(session)
        pin = mixed.pin(session)
    from .gaming_remote_direct import eligible
    if pin["generation"] != generation:
        return {"result": "BLOCKED", "reason": "CLOUD_RESOURCE_UNVERIFIED"}
    # Resolution remains optional; use the same pinned content authorization
    # as PREPARE without returning private paths or opening any payload.
    from . import gaming_direct_policy as policy
    try:
        if pin.get("extended") == policy.CAPABILITY:
            entry = mixed.selected_entry({"game": identity}, view, pin)
            allowed = entry is not None or eligible(row)
        else:
            rules = mixed.policy()
            allowed = eligible(row) and not (rules and identity in rules["body"]["games"])
    except (OSError, ValueError, KeyError, TypeError):
        allowed = False
    if not allowed:
        return {"result": "BLOCKED", "reason": "CLOUD_RESOURCE_UNVERIFIED"}
    return {"result": "OK", "library": LIBRARY, "generation": generation,
            "system": system, "game": identity}


def _handle_args(args):
    try:
        if args == ["editorial-capabilities"]:
            result = editorial_v2.capabilities()
        elif args in (["view"], ["status"]) or (len(args) == 2 and args[0] == "view" and fullmatch(c.SHA, args[1])):
            store = Store(PROFILE).read()
            if args == ["status"]:
                # No network or mount probe: only the authenticated local snapshot.
                result = ({"result": "OK", "manifest": store["manifest"],
                           "native": "native" in store,
                           "editorial_revision": store["manifest"]["revision"],
                           "native_revision": (store["native"]["body"]["port"]["revision"]
                                               if "native" in store else None)}
                          if store and "binding" in store and "resolver" in store
                          else {"result": "UNAVAILABLE"})
            elif len(args) == 2 and store and "binding" in store and "resolver" in store and store["manifest"]["generation"] == args[1]:
                result = {"result": "UNCHANGED", "manifest": store["manifest"]}
            else:
                storage = "OFFLINE"
                with timing.stage("storage-observation"):
                    if storage_retry.link_available():
                        try:
                            direct_receipts()
                            storage = "UNVERIFIED"
                        except (OSError, ValueError):
                            storage = "MOUNT_UNAVAILABLE"
                result = ({"result": "OK", "storage": storage,
                           "view": {key: store[key] for key in ("manifest", "index")}} if store else {"result": "UNAVAILABLE"})
        elif len(args) == 2 and args[0] == "image" and fullmatch(c.SHA, args[1]):
            from base64 import b64encode

            store = Store(PROFILE)
            document = store.read()
            image = next((image for row in document["index"]["games"].values()
                          for image in row["images"].values() if image["sha256"] == args[1]), None)
            if image is None:
                raise ValueError("Gaming navigation image is unavailable")
            with (store.image_root() / ("image-" + image["sha256"])).open("rb") as stream:
                data = c.check_media(stream.read(c.MEDIA_LIMIT + 1), image)
            result = {"result": "OK", "type": image["type"], "data": b64encode(data).decode("ascii")}
        elif len(args) == 6 and args[0] == "resolve":
            result = resolve(*args[1:])
        else:
            raise ValueError("Unsupported navigation operation")
    except (OSError, ValueError, KeyError, RuntimeError, TypeError):
        result = {"result": "BLOCKED", "reason": "NAVIGATION_UNVERIFIED"}
    return {"version": VERSION, **result}



def handle_request(request):
    if not isinstance(request, dict):
        return {"version": VERSION, "result": "BLOCKED", "reason": "NAVIGATION_UNVERIFIED"}
    op = request.get("operation")
    if op == "changes" and set(request) == {"operation", "generation"} and fullmatch(c.SHA, request["generation"]):
        try:
            return {"version": VERSION, **Store(PROFILE).changes(request["generation"])}
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            return {"version": VERSION, "result": "BLOCKED", "reason": "NAVIGATION_UNVERIFIED"}
    if op in ("view", "status", "editorial-capabilities") and set(request) == {"operation"}:
        return _handle_args([op])
    if op == "view" and set(request) == {"operation", "generation"} and fullmatch(c.SHA, request["generation"]):
        return _handle_args([op, request["generation"]])
    if op == "image" and set(request) == {"operation", "sha256"}:
        return _handle_args([op, request["sha256"]])
    fields = ("session", "boot", "system", "game", "generation")
    if op == "resolve" and set(request) == {"operation", *fields}:
        return _handle_args([op, *(request[name] for name in fields)])
    return {"version": VERSION, "result": "BLOCKED", "reason": "NAVIGATION_UNVERIFIED"}


def main():
    if os.geteuid() != 0:
        return 2
    print(json.dumps(_handle_args(sys.argv[1:]), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

