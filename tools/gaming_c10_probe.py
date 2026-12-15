"""Verify the single C10 fixture through the already-running Ubuntu GamingCloud."""
import argparse
import hashlib
import json
from pathlib import Path
import stat
from tempfile import TemporaryDirectory

from tools import gaming_ubuntu_mount as mount
from tools.gaming_inventory_initial import rc

NAME = "C10-GamingCloud-original.bin"
FOLDER = "Cloud-Gaming-C10"
ORIGINAL = Path.home() / "Cloud-Gaming-C10-local" / NAME
EXPECTED = "4657d9701b3d8c19c5549074a78b91463d2ba05ef40b06bd2364ea5feab47267"
SIZE = 32 * 1024**2
# rclone crypt uses a 32-byte header and 16 bytes of overhead per 64 KiB.
ENCRYPTED_SIZE = SIZE + 32 + 16 * (SIZE // (64 * 1024))
TARGET = FOLDER + "/" + NAME


def fingerprint(path):
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("Unexpected GamingCloud fixture type")
    with path.open("rb") as stream:
        return path.stat().st_size, hashlib.file_digest(stream, "sha256").hexdigest()


def remote_stat(backend, path, size):
    item = mount.rpc("operations/stat", {"fs": backend, "remote": path}).get("item")
    if item is None or item.get("IsDir") is not False or item.get("Size") != size:
        raise ValueError("Exact remote fixture not confirmed")


def verify_remote():
    # Keep the account, keys and authenticated network access in the
    # running service. RC copies only the exact authorized fixture locally.
    profile = mount.private_ini(mount.CONFIG)
    crypt = profile["gaming_crypt"]
    if (crypt.get("remote"), crypt.get("filename_encryption"), crypt.get("directory_name_encryption")) != (
            "gaming:", "off", "false"):
        raise ValueError("Unexpected installed crypt layout")
    raw_path = TARGET + ".bin"
    remote_stat(mount.REMOTE, TARGET, SIZE)
    remote_stat("gaming:", raw_path, ENCRYPTED_SIZE)
    with TemporaryDirectory(prefix="c10-readback-", dir=mount.STATE) as scratch:
        for backend, source, name in ((mount.REMOTE, TARGET, "clear"),
                                       ("gaming:", raw_path, "encrypted")):
            rc("operations/copyfile", {"srcFs": backend, "srcRemote": source,
                                      "dstFs": scratch, "dstRemote": name})
        folder = Path(scratch)
        if fingerprint(folder / "clear") != (SIZE, EXPECTED):
            raise ValueError("Remote SHA-256 differs from original")
        ciphertext = folder / "encrypted"
        with ciphertext.open("rb") as stream:
            if ciphertext.stat().st_size != ENCRYPTED_SIZE or stream.read(8) != b"RCLONE\x00\x00":
                raise ValueError("Remote rclone crypt header or size differs")


def probe(verify):
    if not mount.mount_present(require_rclone=True):
        raise ValueError("GamingCloud FUSE is unavailable")
    queue = mount.pending()
    result = {"fuse": "PASS", "vfs": queue, "fixture_visible": False}
    fixture = mount.MOUNT / TARGET
    try:
        visible = fixture.lstat()
    except FileNotFoundError:
        result["status"] = "WAITING_FOR_OPERATOR_COPY"
        return result
    result.update(fixture_visible=True, visible_bytes=visible.st_size)
    if not stat.S_ISREG(visible.st_mode) or visible.st_size != SIZE or any(queue.values()):
        result["status"] = "WAITING_FOR_COMPLETE_COPY_AND_EMPTY_QUEUE"
        return result
    if not verify:
        result["status"] = "READY_FOR_REMOTE_READBACK"
        return result

    if fingerprint(ORIGINAL) != (SIZE, EXPECTED) or fingerprint(fixture) != (SIZE, EXPECTED):
        raise ValueError("Local source and FUSE copy do not match")
    before = mount.rpc("core/stats")
    if before.get("errors") != 0:
        raise ValueError("GamingCloud has recorded transfer errors")
    verify_remote()
    after = mount.rpc("core/stats")
    if not mount.mount_present(require_rclone=True) or any(mount.pending().values()) or after.get("errors") != 0:
        raise ValueError("GamingCloud changed during verification")
    result.update(status="PASS", remote_encryption="PASS", remote_sha256=EXPECTED, remote_ciphertext_bytes=ENCRYPTED_SIZE)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true", help="Read the two exact remote views back through RC")
    args = parser.parse_args()
    try:
        print(json.dumps(probe(args.verify), sort_keys=True))
    except (OSError, ValueError, KeyError) as error:
        # RC messages may contain URL or provider identity details.
        print(json.dumps({"status": "NOT_CONFIRMED", "reason": type(error).__name__}))
        raise SystemExit(2) from None
