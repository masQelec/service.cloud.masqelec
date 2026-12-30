"""Read-only import planner for Ubuntu; never transfers or publishes."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import stat
from lib import gaming_navigation as nav
from lib.gaming_resources import relative_path

DEPENDENCIES = frozenset("cue gdi ccd m3u m3u8 toc mds bin img sub raw wav zip 7z".split())
MAX_FILES = nav.MAX_ENTRIES


def fail(reason):
    raise ValueError(reason)


def classify(path, platform=None, *, verified_archives=False):
    suffix = Path(path).suffix.lower().lstrip(".")
    if verified_archives and suffix in {"zip","7z"}:
        from gaming_import_archives import ARCADE
        if platform in ARCADE:
            return "NEW"
    if suffix in DEPENDENCIES:
        return "REVIEW_DEPENDENCIES"
    return "NEW" if suffix in nav.ROM_EXTENSIONS else "REVIEW_FORMAT"


def canonical_root(path):
    path = Path(path).absolute()
    if path != path.resolve(strict=True) or not path.is_dir():
        fail("Unsafe input root")
    return path


def separate(a, b):
    if a == b or a in b.parents or b in a.parents:
        fail("Source, destination and state must be separate")


def safe_destination(path):
    relative_path(path)
    parts = path.split("/")
    valid_root = ((parts[0]=="roms" and len(parts)>=3 and nav.PLATFORM.fullmatch(parts[1]))
                  or (parts[0]=="ports" and len(parts)>=3)
                  or (parts[0]=="ports_scripts" and len(parts)==2 and Path(parts[1]).suffix.lower()==".sh"))
    if (not valid_root or len(parts) > 24 or any(
                p.startswith(".") or p.casefold() in nav.REDACTED_DIRS
                or p.endswith((" ", ".")) or any(c in '<>"|*' for c in p)
                for p in parts)):
        fail("Unsafe import path")
    return parts


def destination_platform(parts):
    return parts[1] if parts[0]=="roms" else "ports"


def staging_path(destination, fingerprint):
    parts=safe_destination(destination)
    prefix="/".join(parts[:2]) if parts[0]=="roms" else parts[0]
    return prefix+"/.masqelec-import/"+fingerprint+"/"+hashlib.sha256(destination.encode()).hexdigest()+".partial"


def open_source(root, parts):
    """Walk with directory descriptors, never following symlink components."""
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    # Fence ancestors as well as root; a resolved pathname alone is not a lease.
    fd = os.open("/", flags)
    try:
        for part in (*root.parts[1:], *parts[:-1]):
            if part in ("", ".", ".."):
                fail("Unsafe source component")
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        return os.fdopen(os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW |
                                os.O_NONBLOCK, dir_fd=fd), "rb")
    finally:
        os.close(fd)


def hash_stream(f, copy=None):
    before = os.fstat(f.fileno())
    if not stat.S_ISREG(before.st_mode) or not before.st_size:
        fail("Not a nonempty regular file")
    h = hashlib.sha256()
    size = 0
    for block in iter(lambda: f.read(1024 * 1024), b""):
        size += len(block)
        h.update(block)
        if copy is not None:
            copy.write(block)
    after = os.fstat(f.fileno())
    def stamp(info):
        return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    if size != before.st_size or stamp(before) != stamp(after):
        fail("File changed during read")
    return size, h.hexdigest()


def digest(path):
    path = Path(path)
    with open_source(path.parent, (path.name,)) as f:
        return hash_stream(f)


def lookup(mount, parts):
    """Conservative case-insensitive lookup, including existing directory names."""
    path = mount
    for part in parts:
        if not path.is_dir() or path.is_symlink():
            fail("Destination not a safe directory")
        names = [entry.name for entry in path.iterdir() if entry.name.casefold() == part.casefold()]
        if not names:
            return None
        if names != [part]:
            fail("Case-insensitive destination collision")
        path = path / part
        if path.is_symlink():
            fail("Destination symlink")
    return path


def plan(source, mount, platform=None, *, verified_archives=False):
    source, mount = canonical_root(source), canonical_root(mount)
    separate(source, mount)
    if platform is not None and not nav.PLATFORM.fullmatch(platform):
        fail("Invalid platform")
    rows, seen = [], set()
    def walk_error(exc):
        raise exc
    for directory, dirs, files in os.walk(source, followlinks=False, onerror=walk_error):
        dirs.sort()
        files.sort()
        for name in dirs + files:
            if (Path(directory) / name).is_symlink():
                fail("Symlink in import source")
        dirs[:] = [name for name in dirs if not name.startswith(".")
                   and name.casefold() not in nav.REDACTED_DIRS]
        for name in files:
            path = Path(directory) / name
            parts = path.relative_to(source).parts
            if name.startswith(".") or name.casefold() in nav.REDACTED_DIRS:
                continue
            if platform=="ports":
                system="ports"
                if parts[0] not in {"ports","ports_scripts"}: fail("Port source requires ports/ and ports_scripts/")
                relative="/".join(parts)
            else:
                system = platform if platform is not None else (parts[0] if len(parts) > 1 else "")
                if not nav.PLATFORM.fullmatch(system):
                    fail("Explicit platform required")
                tail = parts if platform is not None else parts[1:]
                relative = "/".join(("roms", system, *tail))
            dest_parts = safe_destination(relative)
            if relative.casefold() in seen:
                fail("Case-insensitive destination collision")
            seen.add(relative.casefold())
            with open_source(source, parts) as f:
                size, sha = hash_stream(f)
            state = "NEW" if platform=="ports" else classify(path, system, verified_archives=verified_archives)
            dest = lookup(mount, dest_parts)
            if dest is not None:
                if not dest.is_file() or digest(dest) != (size, sha):
                    state = "CONFLICT"
                elif state == "NEW":
                    state = "IDENTICAL"
            rows.append(dict(source=str(path), destination=relative, platform=system,
                             size=size, sha256=sha, state=state))
            if len(rows) > MAX_FILES:
                fail("Import exceeds file budget")
    if platform=="ports":
        if not any(r["destination"].startswith("ports/") for r in rows) or not any(r["destination"].startswith("ports_scripts/") for r in rows):
            fail("Port requires data and entrypoint")
        # Make menu entry visible only after data is verified.
        rows.sort(key=lambda r:(r["destination"].startswith("ports_scripts/"),r["destination"]))
    return dict(schema=2, source_root=str(source), mount_root=str(mount),
                platform=platform, transfer_authorized=False,
                publication_authorized=False, files=rows)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", required=True, type=Path)
    p.add_argument("--mount", required=True, type=Path)
    p.add_argument("--platform")
    p.add_argument("--output", required=True, type=Path)
    a = p.parse_args()
    if not a.mount.is_mount():
        fail("GamingCloud mount required")
    result = plan(a.source, a.mount, a.platform)
    if not a.mount.is_mount():
        fail("Mount lost")
    out = a.output.absolute()
    parent = canonical_root(out.parent)
    for root in (a.source.resolve(), a.mount.resolve()):
        if out == root or root in out.parents:
            fail("Output outside source and mount required")
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    print(dict(Counter(r["state"] for r in result["files"])))
    print("TRANSFER=NO PUBLICATION=NO")


if __name__ == "__main__":
    main()
