"""Build the Kodi ZIP from exact Git blobs and locked CPython 3.11 dependencies."""
import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path, PurePosixPath
import subprocess
import urllib.request
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ADDON = "service.cloud.masqelec"
LOCK = "tools/gaming-navigation-dependencies.json"


def git(*args):
    return subprocess.check_output(["git", *args])


def locked_wheel(record, cache):
    name = record["name"]
    assert Path(name).name == name
    path = cache / name
    if not path.is_file():
        with urllib.request.urlopen(record["url"], timeout=25) as response:
            data = response.read(4 * 1024**2 + 1)
        if sha256(data).hexdigest() != record["sha256"]:
            raise ValueError(f"Hash mismatch for {name}")
        path.write_bytes(data)
    data = path.read_bytes()
    if sha256(data).hexdigest() != record["sha256"]:
        raise ValueError(f"Hash mismatch for {name}")
    return ZipFile(BytesIO(data))


def package(revision, output, cache):
    commit = git("rev-parse", revision).decode().strip()
    lock = json.loads(git("show", f"{commit}:{LOCK}"))
    expected = {}
    prefix = f"{ADDON}/resources/gaming-python/"
    with ZipFile(BytesIO(git("archive", "--format=zip", commit, ADDON))) as source:
        expected.update({item.filename: (item, source.read(item)) for item in source.infolist() if not item.is_dir()})
    assets = {}
    for record in lock:
        target = record["target"]
        if target not in ("common", "armhf", "arm64"):
            raise ValueError("Unexpected Gaming wheel target")
        with locked_wheel(record, cache) as wheel:
            for item in wheel.infolist():
                parts = PurePosixPath(item.filename)
                if (parts.is_absolute() or ".." in parts.parts or "\\" in item.filename
                        or (item.external_attr >> 16) & 0o170000 == 0o120000):
                    raise ValueError("Unsafe wheel entry")
                if item.is_dir():
                    continue
                path = prefix + target + "/" + item.filename
                if path in assets or path in expected:
                    raise ValueError("Conflicting Gaming wheel entry")
                assets[path] = wheel.read(item)
    dependency_manifest = {"commit": commit, "artifacts": lock,
                           "files": {path.removeprefix(prefix): sha256(data).hexdigest()
                                     for path, data in sorted(assets.items())}}
    assets[prefix + "dependencies.json"] = (json.dumps(dependency_manifest, sort_keys=True, indent=2) + "\n").encode()
    temporary = output.with_name(output.name + ".pending")
    try:
        with ZipFile(temporary, "w") as archive:
            for item, data in expected.values():
                archive.writestr(item, data)
            for path, data in sorted(assets.items()):
                item = ZipInfo(path)
                item.external_attr = 0o100644 << 16
                archive.writestr(item, data, compress_type=ZIP_DEFLATED)
        with ZipFile(temporary) as archive:
            if archive.testzip() is not None or len(archive.namelist()) != len(expected) + len(assets):
                raise ValueError("Gaming ZIP CRC or entries mismatch")
            for path, (_, data) in expected.items():
                if archive.read(path) != data:
                    raise ValueError(f"Gaming ZIP source mismatch for {path}")
            for path, data in assets.items():
                if archive.read(path) != data:
                    raise ValueError(f"Gaming ZIP dependency mismatch for {path}")
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)
    checksum = sha256(output.read_bytes()).hexdigest()
    output.with_suffix(".zip.sha256").write_text(f"{checksum}  {output.name}\n")
    print(f"{commit} · {len(expected)} Git blobs · {len(assets)} dependency entries · {checksum}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", default="HEAD")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    package(args.commit, args.output, args.cache)
