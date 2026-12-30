"""Private, hash-pinned G9B6 runtime; no system install or loader mutation."""
import fcntl
import hashlib
import io
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import sys
import sysconfig
import tarfile
import tempfile

from . import quiesce as q
from .rclone_two_mount_journal import _private_dir

RESOURCES = Path(__file__).resolve().parents[1] / "resources/native-fuse/v1"
ARCHIVES = {
    "NG": "2ef694dbfeb9f655514c1c462b4f768f867c4a26209522891a345fc5840e745c",
    "NE": "cf7e9c0d9cdefd8ddf33e30f5c5a8f87599e89e7108709f7ef4b33d8851f7352",
}
MANIFEST = "c747f1076a22c02be03b4ffe30183f945ba877026f38ee1813c5e230965a4696"
ABIS = {"cpython-311-arm-linux-gnueabihf": "NG",
        "cpython-311-aarch64-linux-gnu": "NE"}
MAX_ARCHIVE = 2 * 1024**2
MAX_EXPANDED = 16 * 1024**2
MAX_MEMBERS = 1000


def target():
    return ABIS.get(sysconfig.get_config_var("SOABI"))


def require(ok):
    if not ok:
        raise ValueError("NATIVE_FUSE_RUNTIME_UNVERIFIED")


def checked(path, expected, limit):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                and not info.st_mode & 0o022 and 0 < info.st_size <= limit)
        raw = stream.read(limit + 1)
    require(len(raw) == info.st_size and hashlib.sha256(raw).hexdigest() == expected)
    return raw


def archive(arch):
    require(arch in ARCHIVES)
    checked(RESOURCES / "native-fuse-runtime-v1.json", MANIFEST, MAX_ARCHIVE)
    return checked(RESOURCES / ("g9b6-runtime-" + arch + ".tar.gz"), ARCHIVES[arch], MAX_ARCHIVE)


def inventory(raw, arch):
    """Only allow directories, files and the two known libfuse SONAME links."""
    result = {}
    total = 0
    links = {"lib/libfuse3.so": "libfuse3.so.3",
             "lib/libfuse3.so.3": "libfuse3.so.3.16.2"}
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tar:
        for i, member in enumerate(tar):
            require(i < MAX_MEMBERS)
            p = PurePosixPath(member.name)
            require(not p.is_absolute() and p.parts and p.parts[0] == arch
                    and ".." not in p.parts)
            name = "/".join(p.parts[1:])
            require(name not in result)
            if not name:
                require(member.isdir())
                result[name] = ("dir", None)
                continue
            require(p.parts[1] in ("bin", "lib", "python", "include"))
            if member.isdir():
                result[name] = ("dir", None)
            elif member.issym():
                require(links.get(name) == member.linkname)
                result[name] = ("link", member.linkname)
            else:
                require(member.isreg() and not member.issparse()
                        and 0 <= member.size <= MAX_EXPANDED - total)
                total += member.size
                data = tar.extractfile(member).read(member.size + 1)
                require(len(data) == member.size)
                result[name] = ("file", data)
    result.setdefault("", ("dir", None))
    for name in tuple(result):
        if name:
            for parent in PurePosixPath(name).parents:
                key = str(parent) if str(parent) != "." else ""
                require(result.setdefault(key, ("dir", None))[0] == "dir")
    require(result.get("bin/fusermount3", ("",))[0] == "file"
            and result.get("lib/libfuse3.so.3.16.2", ("",))[0] == "file")
    for name, link in links.items():
        if name in result:
            require(result[name] == ("link", link) or result[name] == result["lib/libfuse3.so.3.16.2"])
    require("lib/libfuse3.so.3" in result)
    abi = next(k for k, v in ABIS.items() if v == arch)
    require(result.get("python/pyfuse3/__init__." + abi + ".so", ("",))[0] == "file"
            and result.get("python/trio/__init__.py", ("",))[0] == "file")
    return result


def mode(name):
    return 0o700 if name == "bin/fusermount3" else 0o600


def verify(root, entries):
    _private_dir(root)
    actual = {""}
    for path, dirs, files in os.walk(root, followlinks=False):
        actual.update(str((Path(path)/n).relative_to(root)) for n in dirs + files)
    require(actual == set(entries))
    for name, (kind, data) in entries.items():
        path = root / name
        info = path.lstat()
        require(info.st_uid == os.geteuid())
        if kind == "dir":
            _private_dir(path)
        elif kind == "link":
            require(stat.S_ISLNK(info.st_mode) and os.readlink(path) == data)
        else:
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                    and stat.S_IMODE(info.st_mode) == mode(name)
                    and info.st_size == len(data) and path.read_bytes() == data)


def install(root, arch=None):
    arch = target() if arch is None else arch
    require(arch in ARCHIVES)
    entries = inventory(archive(arch), arch)
    _private_dir(root)
    with q._lock("native-fuse-runtime", fcntl.LOCK_EX, root):
        dest = root / ("native-fuse-v1-" + arch + "-" + ARCHIVES[arch][:16])
        try:
            dest.lstat()
        except FileNotFoundError:
            stage = Path(tempfile.mkdtemp(prefix=".native-fuse-", dir=root))
            try:
                for name, (kind, data) in sorted(entries.items(), key=lambda x: (x[0].count("/"), x[0])):
                    if not name:
                        continue
                    path = stage / name
                    if kind == "dir":
                        path.mkdir(mode=0o700)
                    elif kind == "link":
                        path.symlink_to(data)
                    else:
                        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode(name)), "wb") as stream:
                            stream.write(data)
                verify(stage, entries)
                stage.rename(dest)
            finally:
                if stage.exists():
                    shutil.rmtree(stage)
        verify(dest, entries)
    return dest


def available():
    try:
        arch = target()
        require(arch is not None and Path("/dev/fuse").exists())
        archive(arch)
        return True
    except (OSError, ValueError, KeyError):
        return False


def private_root(profile):
    # Use the same private addon data area as the native cache. /run may
    # be mounted noexec on a target; no executable code is unpacked there.
    info = profile.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid()
            and not info.st_mode & 0o022)
    path = profile / "native-fuse-runtime"
    path.mkdir(mode=0o700, exist_ok=True)
    _private_dir(path)
    return path


def enable(root):
    """Only called in the transient projection process, before FUSE imports."""
    path = install(root)
    sys.path.insert(0, str(path / "python"))
    import pyfuse3
    import trio
    import attr
    import attrs
    import sortedcontainers
    import outcome
    import sniffio
    import idna
    for module in (pyfuse3, trio, attr, attrs, sortedcontainers, outcome, sniffio, idna):
        require(Path(module.__file__).resolve().is_relative_to(path / "python"))
    require(pyfuse3.__file__.endswith("." + sysconfig.get_config_var("SOABI") + ".so"))
    mapped = [line.split(maxsplit=5)[-1] for line in Path("/proc/self/maps").read_text().splitlines()
              if "/libfuse3.so" in line]
    require(bool(mapped) and all(Path(name).resolve() == path / "lib/libfuse3.so.3.16.2"
                                 for name in mapped))
    return path
