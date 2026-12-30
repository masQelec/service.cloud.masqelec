"""Private, signed direct launch closures. No ROM payloads in the public catalogue."""
from base64 import b64decode
from pathlib import Path, PurePosixPath
import os
import stat
import threading

from . import gaming_catalog as c, gaming_navigation as nav, firmware_signature
from . import gaming_discs, gaming_snapshot_cache, quiesce as q
from .gaming_resources import relative_path
from .rclone_two_mount_journal import _private_dir, _replace_private

CAPABILITY = "direct-content/1"
DOMAIN = b"masqelec-gaming-direct-content-v1\0"
REMOTE = "bios/.masqelec-direct-content-v1.json"
LOCAL = "direct-content-v1.json"
FLOOR = "direct-content-floor.json"
LIMIT = 4 * 1024 * 1024
MAX_FILES = 32
MAX_TECHNICAL = 32 * 1024 * 1024
MAX_DESCRIPTOR = gaming_discs.MAX_DESCRIPTOR_BYTES
ARCADE = {"arcade", "mame", "mame2000", "mame2003", "mame2003plus", "mame2010", "fbneo", "fba", "neogeo"}
SINGLE = {
    "nes": {"nes"}, "snes": {"sfc", "smc"}, "gb": {"gb"}, "gbc": {"gbc"},
    "gba": {"gba"}, "megadrive": {"md", "gen", "smd", "bin"},
    "genesis": {"md", "gen", "smd", "bin"}, "mastersystem": {"sms"}, "sms": {"sms"},
    "gamegear": {"gg"}, "psx": {"chd"},
    "sega32x": {"32x", "bin"}, "n64": {"n64", "z64", "v64"},
    "nds": {"nds"}, "psp": {"iso", "cso"},
    "pcengine": {"pce"},
}
DISC = {"dreamcast": {"chd", "gdi", "cue"}, "segacd": {"chd", "cue"},
        "megacd": {"chd", "cue"}, "psx": {"chd", "cue", "gdi", "iso", "pbp"},
        "pcenginecd": {"chd", "cue"}, "saturn": {"chd", "cue"}}
BIOS_REQUIRED = {"dreamcast", "segacd", "megacd", "pcenginecd", "saturn"}
FDS = {"nes", "fds", "famicom"}
DEFERRED = {"naomi", "atomiswave", "naomigd", "naomi2"}
KINDS = {"primary", "parent", "arcade_bios", "chd", "track", "bios"}
_lock = threading.Lock()
_cached = None


def suffix(path):
    return PurePosixPath(path).suffix.lower().lstrip(".")


def requires_policy(row):
    system, fmt = row["platform"], row["format"]
    return (system in ARCADE | BIOS_REQUIRED | DEFERRED | {"pcengine"}
            or fmt in {"cue", "gdi", "fds", "m3u"})


def simple(row):
    return row["format"] in SINGLE.get(row["platform"], ())


def revision(path, identity):
    return c.digest(c.encode([path, identity[2], identity[4]]))


def signed_bytes(body):
    return DOMAIN + c.digest(c.encode(body)).encode("ascii")


def validate_entry(gid, entry):
    if (not isinstance(entry, dict) or set(entry) != {"system", "romset", "files"}
            or not nav.fullmatch(nav.PLATFORM, entry["system"])
            or not isinstance(entry["files"], list) or not 1 <= len(entry["files"]) <= MAX_FILES):
        raise ValueError("Invalid direct content entry")
    system, romset, files = entry["system"], entry["romset"], entry["files"]
    paths, technical = set(), 0
    for i, item in enumerate(files):
        if (not isinstance(item, dict) or set(item) != {"path", "kind", "bytes", "revision", "sha256"}
                or item["kind"] not in KINDS or (item["kind"] == "primary") != (i == 0)
                or type(item["bytes"]) is not int or not 0 < item["bytes"] <= 2**53-1
                or not nav.fullmatch(c.SHA, item["revision"])):
            raise ValueError("Invalid direct content resource")
        path = relative_path(item["path"])
        parts = path.split("/")
        if path in paths or any(p.startswith(".") or p.casefold() in nav.REDACTED_DIRS for p in parts):
            raise ValueError("Unsafe direct content path")
        paths.add(path)
        kind, fmt = item["kind"], suffix(path)
        if kind == "bios":
            if (parts[0] != "bios" or fmt not in {"bin", "rom", "dat", "bios", "zip", "img", "nds", "fd", "nes", "fds", "pce", "gg", "sms"}
                    or not nav.fullmatch(c.SHA, item["sha256"])):
                raise ValueError("Unauthorised BIOS")
            technical += item["bytes"]
        elif parts[:2] != ["roms", system]:
            raise ValueError("Cross-platform dependency")
        elif kind == "primary" and fmt in {"cue", "gdi"}:
            if not nav.fullmatch(c.SHA, item["sha256"]) or item["bytes"] > MAX_DESCRIPTOR:
                raise ValueError("Unsigned descriptor")
        elif item["sha256"] is not None:
            raise ValueError("Unexpected content checksum")
    primary = files[0]["path"]
    fmt = suffix(primary)
    if nav.game_id(primary) != gid or technical > MAX_TECHNICAL:
        raise ValueError("Invalid content identity or BIOS budget")
    kinds = {item["kind"] for item in files[1:]}
    if system in ARCADE:
        allowed = {
            "mame": {"fbneo", "mame2003-plus", "mame2010"},
            "mame2003": {"mame2003-plus"},
            "mame2003plus": {"mame2003-plus"},
            "mame2010": {"mame2010"},
            "fbneo": {"fbneo"},
            "fba": {"fbneo"},
            "neogeo": {"fbneo", "mame2010"},
        }
        if (romset not in allowed.get(system, {"fbneo"} if system == "arcade" else set())
                or fmt != "zip" or not kinds <= {"parent", "arcade_bios", "chd", "bios"}):
            raise ValueError("Unsupported arcade ROMset")
        for item in files[1:]:
            p = PurePosixPath(item["path"])
            if item["kind"] in {"parent", "arcade_bios"} and (
                    p.suffix.lower() != ".zip" or p.parent != PurePosixPath(primary).parent):
                raise ValueError("Invalid arcade archive dependency")
            if item["kind"] == "chd" and (p.suffix.lower() != ".chd" or
                    not p.is_relative_to(PurePosixPath(primary).parent)):
                raise ValueError("Invalid arcade CHD dependency")
    elif system == "pcengine":
        if romset != "mednafen-pce-fast" or fmt != "pce" or kinds:
            raise ValueError("Invalid PC Engine HuCard content")
    elif romset is not None:
        raise ValueError("Unexpected ROMset")
    elif fmt in DISC.get(system, ()):
        if not kinds <= {"track", "bios"} or (system in BIOS_REQUIRED and "bios" not in kinds):
            raise ValueError("Missing or invalid disc BIOS")
        if (fmt in {"cue", "gdi"}) != ("track" in kinds):
            raise ValueError("Missing or unexpected tracks")
        for item in files[1:]:
            if item["kind"] == "track":
                p = PurePosixPath(item["path"])
                if (not p.is_relative_to(PurePosixPath(primary).parent)
                        or p.suffix.lower() not in gaming_discs.TRACK_FILES | gaming_discs.IMPLICIT_FILES
                        or (p.suffix.lower() in gaming_discs.IMPLICIT_FILES
                            and p.with_suffix("") != PurePosixPath(primary).with_suffix(""))):
                    raise ValueError("Invalid track")
    elif (system in FDS and fmt == "fds") or simple({"platform": system, "format": fmt}):
        if not kinds <= {"bios"} or (fmt == "fds" and "bios" not in kinds):
            raise ValueError("Invalid cartridge BIOS")
    else:
        raise ValueError("Unsupported direct content platform")
    return entry


def authenticate(raw):
    if not 0 < len(raw) <= LIMIT:
        raise ValueError("Invalid private content policy size")
    envelope = c.decode(raw)
    if not isinstance(envelope, dict) or set(envelope) != {"body", "signature"}:
        raise ValueError("Invalid private content policy")
    body = envelope["body"]
    validate_body(body)
    firmware_signature.verify_signature(signed_bytes(body), b64decode(envelope["signature"], validate=True),
                                        nav.navigation_key())
    return body


def validate_body(body):
    if (not isinstance(body, dict) or set(body) != {"schema", "library", "revision", "games"}
            or body["schema"] != CAPABILITY or body["library"] != nav.LIBRARY
            or type(body["revision"]) is not int or not 1 <= body["revision"] <= 2**53-1
            or not isinstance(body["games"], dict) or len(body["games"]) > nav.MAX_ENTRIES):
        raise ValueError("Invalid private content policy body")
    for gid, entry in body["games"].items():
        validate_entry(gid, entry)
    return body


def floor(body):
    return {"revision": body["revision"], "digest": c.digest(c.encode(body))}


def check_floor(directory, body):
    previous = q.read_state(directory, FLOOR)
    current = floor(body)
    if previous and (current["revision"] < previous["revision"] or
                     current["revision"] == previous["revision"] and current != previous):
        raise ValueError("Private content rollback")
    return current


def read_local(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1
                or not 0 < info.st_size <= LIMIT):
            raise ValueError("Unsafe private content snapshot")
        return stream.read(LIMIT+1)


def load(directory):
    global _cached
    paths = (directory / LOCAL, directory / FLOOR, nav.PROFILE / nav.DIRECTORY / "navigation-public.pem")
    with _lock:
        try:
            _private_dir(directory)
            before = (paths, gaming_snapshot_cache.identity(paths))
            if before[1][0] is None or before[1][1] is None:
                _cached = None
                return None
            if _cached and _cached[0] == before:
                return _cached[1]
            body = authenticate(read_local(paths[0]))
            marker = floor(body)
            if q.read_state(directory, FLOOR) != marker:
                raise ValueError("Private content floor mismatch")
            if before != (paths, gaming_snapshot_cache.identity(paths)):
                raise ValueError("Private content changed during verification")
            snapshot = {"body": body, "marker": marker}
            _cached = (before, snapshot)
            return snapshot
        except (OSError, ValueError, TypeError, KeyError):
            _cached = None
            return None


def activate(directory, raw):
    _private_dir(directory)
    body = authenticate(raw)
    marker = check_floor(directory, body)
    current = load(directory)
    if current and current["marker"] == marker:
        return
    q.write_state(directory, FLOOR, marker)
    _replace_private(directory / LOCAL, raw)


def selection(doc, gid, policy):
    row = doc["index"]["games"][gid]
    path = doc["resolver"]["paths"].get(gid)
    if path is None or row.get("format") == "native":
        return None
    entry = policy["body"]["games"].get(gid) if policy else None
    if entry and (entry["system"] == row["platform"] and entry["files"][0]["path"] == path
                  and entry["files"][0]["revision"] == row.get("resource_revision")):
        return entry
    return None


def sync(schedule, profile, stopping):
    """Normal-mode only; producer publishes the signed file on private Slot3."""
    from . import gaming_remote_direct as direct
    from . import persistent_scheduler
    directory = Path(profile) / nav.DIRECTORY

    def action():
        with q.operation(q.ROOT, worker="gaming_direct_content"):
            if stopping():
                raise BlockingIOError("Gaming policy deferred")
            worker = direct.Direct(schedule.boot)
            before = worker.receipts()
            try:
                _, raw = worker.remote_identity(worker.mount / REMOTE, before[1]["id"], read_limit=LIMIT)
                if stopping() or before != worker.receipts():
                    raise BlockingIOError("Gaming mount changed")
                activate(directory, raw)
                return True
            except FileNotFoundError:
                # A missing fixed policy revokes advanced availability; the
                # monotonic floor remains to prevent a replay.
                if stopping() or before != worker.receipts():
                    raise BlockingIOError("Gaming mount changed")
                (directory / LOCAL).unlink(missing_ok=True)
                return True
            except (ValueError, TypeError, KeyError):
                (directory / LOCAL).unlink(missing_ok=True)
                return persistent_scheduler.Deferred("gaming_direct_content_invalid")
    if directory.is_dir() and not stopping():
        schedule.run("gaming_direct_content", 300, (CAPABILITY,), action, cooldown=0, independent=True, once_per_boot=True)


def build_body(root, entries, revision_number):
    """Producer-only helper; explicit audited ROMsets, auto-resolve CUE/GDI tracks."""
    from .gaming_remote_direct import Direct
    root = Path(root)
    worker = object.__new__(Direct)
    worker.mount = root
    fd = os.open(root, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        mount = worker.mount_id(fd)
    finally:
        os.close(fd)
    games = {}
    if not isinstance(entries, list) or len(entries) > nav.MAX_ENTRIES:
        raise ValueError("Invalid producer content list")
    if type(revision_number) is not int or not 1 <= revision_number <= 2**53-1:
        raise ValueError("Invalid producer revision")
    for entry in entries:
        if set(entry) != {"system", "romset", "primary", "dependencies"}:
            raise ValueError("Invalid producer content request")
        primary = relative_path(entry["primary"])
        gid = nav.game_id(primary)
        if gid in games:
            raise ValueError("Duplicate producer game")
        descriptors = [{"path": primary, "kind": "primary"}] + list(entry["dependencies"])
        if len(descriptors) > MAX_FILES:
            raise ValueError("Producer resource budget")
        primary_raw = None
        if suffix(primary) in {"cue", "gdi"}:
            _, primary_raw = worker.remote_identity(root / primary, mount, read_limit=MAX_DESCRIPTOR)
            # Strict parser rejects malformed and unsafe references at signing.
            text = primary_raw.decode("utf-8-sig").replace("\r\n", "\n")
            names = gaming_discs._references(PurePosixPath(primary), text)
            tracks = []
            for name in names:
                if any(part in ("", ".", "..") for part in name.split("/")):
                    raise ValueError("Unsafe disc reference")
                track = relative_path(str(PurePosixPath(primary).parent / name))
                if track not in tracks:
                    tracks.append(track)
            implicit = [row for row in descriptors if row["kind"] == "track"]
            for row in implicit:
                path = PurePosixPath(relative_path(row["path"]))
                if (path.suffix.lower() not in gaming_discs.IMPLICIT_FILES
                        or path.with_suffix("") != PurePosixPath(primary).with_suffix("")):
                    raise ValueError("Explicit tracks are limited to same-stem implicit sidecars")
            descriptors = [row for row in descriptors if row["kind"] != "track"]
            descriptors += [{"path": path, "kind": "track"} for path in tracks] + implicit
            gaming_discs.verify_descriptor(primary, tracks + [row["path"] for row in implicit], primary_raw)
        if len(descriptors) > MAX_FILES:
            raise ValueError("Producer resource budget")
        files = []
        technical = 0
        for row in descriptors:
            if set(row) != {"path", "kind"}:
                raise ValueError("Invalid producer dependency")
            path = relative_path(row["path"])
            kind = row["kind"]
            if kind == "bios":
                if not path.startswith("bios/"):
                    raise ValueError("BIOS outside private root")
                identity, raw = worker.remote_identity(root / path, mount,
                                                       read_limit=MAX_TECHNICAL-technical)
                technical += len(raw)
            elif kind == "primary" and primary_raw is not None:
                identity, raw = worker.remote_identity(root / path, mount, read_limit=MAX_DESCRIPTOR)
                if raw != primary_raw:
                    raise ValueError("Descriptor changed during producer scan")
            else:
                identity = worker.remote_identity(root / path, mount)
                raw = None
            files.append({"path": path, "kind": kind, "bytes": identity[2],
                          "revision": revision(path, identity),
                          "sha256": c.digest(raw) if raw is not None else None})
        games[gid] = validate_entry(gid, {"system": entry["system"], "romset": entry["romset"], "files": files})
    return {"schema": CAPABILITY, "library": nav.LIBRARY, "revision": revision_number, "games": games}


def main():
    import argparse
    from base64 import b64encode
    import subprocess
    from tempfile import NamedTemporaryFile
    from .gaming_storage import read_private
    from .gaming_local_pilot import KEY_SHA256

    parser = argparse.ArgumentParser(description="Build or sign private GamingCloud launch closures")
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("build")
    build.add_argument("--root", type=Path, required=True)
    build.add_argument("--spec", type=Path, required=True)
    build.add_argument("--revision", type=int, required=True)
    build.add_argument("--output", type=Path, required=True)
    sign = sub.add_parser("sign")
    sign.add_argument("--body", type=Path, required=True)
    sign.add_argument("--key", type=Path, required=True)
    sign.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "build":
        body = build_body(args.root, c.decode(read_local(args.spec)), args.revision)
        raw = c.encode(body)
    else:
        body = c.decode(read_local(args.body))
        validate_body(body)
        key = read_private(args.key)
        with NamedTemporaryFile() as sealed, NamedTemporaryFile() as message:
            sealed.write(key)
            sealed.flush()
            public = subprocess.check_output(["openssl", "pkey", "-in", sealed.name, "-pubout"], timeout=5)
            if c.digest(public) != KEY_SHA256:
                raise ValueError("Signing key is not the installed navigation authority")
            message.write(signed_bytes(body))
            message.flush()
            sig = subprocess.check_output(["openssl", "pkeyutl", "-sign", "-rawin", "-inkey",
                                           sealed.name, "-in", message.name], timeout=5)
        raw = c.encode({"body": body, "signature": b64encode(sig).decode("ascii")})
    if len(raw) > LIMIT:
        raise ValueError("Private content policy exceeds budget")
    _replace_private(args.output, raw)


if __name__ == "__main__":
    main()
