#!/usr/bin/env python3
"""Build a local Kodi install candidate from tracked addon files only."""
import hashlib
from pathlib import Path
import stat
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
ADDON = "service.cloud.masqelec"


def build(output):
    sys.path.insert(0, str(ROOT / ADDON))
    from lib import gaming_native_fuse as fuse
    for arch in fuse.ARCHIVES:
        fuse.inventory(fuse.archive(arch), arch)
    files = subprocess.check_output(["git", "-C", str(ROOT), "ls-files", "-z", "--", ADDON])
    names = sorted(set(p.decode() for p in files.split(b"\0") if p))
    required = {ADDON + "/addon.xml", ADDON + "/lib/gaming_native_provider.py",
                ADDON + "/lib/gaming_native_fuse.py",
                ADDON + "/resources/native-fuse/v1/native-fuse-runtime-v1.json",
                ADDON + "/resources/native-fuse/v1/g9b6-SHA256SUMS"}
    required.update(f"{ADDON}/resources/native-fuse/v1/g9b6-runtime-{a}.tar.gz"
                    for a in fuse.ARCHIVES)
    if not required <= set(names):
        raise ValueError("Incomplete tracked addon source")
    output = Path(output).resolve()
    if output.exists() or output.is_relative_to(ROOT / ADDON):
        raise ValueError("Choose a new ZIP outside the addon source")
    hashes = {}
    with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED,
                         compresslevel=9) as archive:
        for name in names:
            path = ROOT / name
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("Nonregular tracked addon file: " + name)
            data = path.read_bytes()
            hashes[name] = hashlib.sha256(data).hexdigest()
            member = zipfile.ZipInfo(name, date_time=(2026, 12, 30, 0, 0, 0))
            member.create_system = 3
            member.external_attr = (stat.S_IFREG | (0o755 if info.st_mode & 0o111 else 0o644)) << 16
            member.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(member, data)
    with zipfile.ZipFile(output) as archive:
        if archive.testzip() is not None or archive.namelist() != names:
            raise ValueError("Invalid candidate ZIP")
        if any(hashlib.sha256(archive.read(k)).hexdigest() != v for k, v in hashes.items()):
            raise ValueError("Candidate source mismatch")
    print("CANDIDATE_FILES=" + str(len(names)))
    print("CANDIDATE_SHA256=" + hashlib.sha256(output.read_bytes()).hexdigest())
    print("CANDIDATE=" + str(output))
    print("ZIP_SOURCE_MATCH=PASS; ADDON_PUBLISHED=NO; DEVICE_MODIFIED=NO")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: build_r26_n23_g10_candidate.py NEW_ZIP")
    build(sys.argv[1])
