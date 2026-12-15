"""Prepare and verify the single delegated C10 reader on Ubuntu."""
import argparse
import configparser
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import mkdtemp

from lib.gaming_slot3_delivery import READER_SCOPES
from lib.gaming_storage import read_private
from tools import gaming_c10_probe as fixture
from tools import gaming_ubuntu_mount as mount
from tools.gaming_native_reader_pilot import private_write, write_ini

READER = mount.STATE / "c10-reader"
ACCOUNT = "account3.conf"
CRYPT = "account3.crypt.conf"
PIN = "binding.json"
ID = re.compile(r"[A-Za-z0-9!_-]{1,160}")


def prepare(client_id):
    mount.protected(mount.STATE, directory=True)
    if os.path.lexists(READER):
        raise ValueError("The isolated reader profile already exists")
    writer = mount.private_ini(mount.CONFIG)
    folder = mount.rpc("operations/stat", {"fs": "gaming:", "remote": fixture.FOLDER}).get("item")
    if not folder or folder.get("IsDir") is not True:
        raise ValueError("The uploaded pilot folder is unavailable")
    binding = {"drive_id": writer["gaming"]["drive_id"], "root_folder_id": folder["ID"], "client_id": client_id}
    if not all(isinstance(value, str) and ID.fullmatch(value) for value in binding.values()):
        raise ValueError("Invalid pilot binding")
    account = configparser.ConfigParser(interpolation=None)
    account["gaming"] = {"type": "onedrive", "drive_type": "personal", "access_scopes": "Files.Read offline_access",
                         **binding}
    account["gaming_crypt"] = dict(writer["gaming_crypt"])
    source_keys = mount.PROFILE / CRYPT
    keys = mount.private_ini(source_keys)
    if keys.sections() != ["gaming_crypt"] or set(keys["gaming_crypt"]) != {"password", "password2"}:
        raise ValueError("Unexpected Gaming crypt key layout")
    scratch = Path(mkdtemp(prefix=".c10-reader-", dir=mount.STATE))
    try:
        write_ini(scratch / ACCOUNT, account)
        write_ini(scratch / CRYPT, keys)
        private_write(scratch / PIN, json.dumps(binding).encode())
        os.rename(scratch, READER)
    finally:
        if scratch.exists():
            shutil.rmtree(scratch)
    return "READER_PREPARED_AWAITING_CONSENT"


def verify(acl_confirmed):
    if acl_confirmed is not True:
        raise ValueError("The folder-reader ACL must be confirmed by the operator")
    mount.protected(READER, directory=True)
    mount.protected(READER / PIN)
    binding = json.loads((READER / PIN).read_bytes())

    def checked():
        raw = read_private(READER / ACCOUNT)
        profile = configparser.ConfigParser(interpolation=None)
        profile.read_string(raw.decode("utf-8-sig"))
        if profile.defaults():
            raise ValueError("Unexpected Gaming profile defaults")
        reader = profile["gaming"]
        if (set(profile.sections()) != {"gaming", "gaming_crypt"}
                or set(reader) != {"type", "drive_type", "access_scopes", "token", *binding}
                or reader.get("type") != "onedrive" or reader.get("drive_type") != "personal"
                or any(reader.get(name) != value for name, value in binding.items())
                or set(reader.get("access_scopes", "").split()) != READER_SCOPES
                or dict(profile["gaming_crypt"]) != {"type": "crypt", "remote": "gaming:",
                                                    "filename_encryption": "off", "directory_name_encryption": "false"}):
            raise ValueError("Unexpected Gaming reader configuration")
        token = json.loads(reader["token"])
        if not token.get("access_token") or not token.get("refresh_token"):
            raise ValueError("Gaming consent is missing")
        if "scope" in token and not {"Files.Read"} <= set(token["scope"].split()) <= READER_SCOPES:
            raise ValueError("Gaming grant is not read-only")
        return raw

    checked()
    keys = mount.private_ini(READER / CRYPT)
    env = {"PATH": "/usr/bin:/bin", "LANG": "C"}
    for key in ("password", "password2"):
        env["RCLONE_CONFIG_GAMING_CRYPT_" + key.upper()] = keys["gaming_crypt"][key]
    result = subprocess.run(["/usr/bin/rclone", "--config", str(READER / ACCOUNT), "cat",
                             "gaming_crypt:" + fixture.NAME, "--count", str(fixture.SIZE + 1)],
                            env=env, capture_output=True, timeout=160)
    if (result.returncode or len(result.stdout) != fixture.SIZE
            or hashlib.sha256(result.stdout).hexdigest() != fixture.EXPECTED):
        raise ValueError("Reader could not prove the exact OneDrive fixture")
    attested = checked()
    private_write(READER / "verified.sha256", hashlib.sha256(attested).hexdigest().encode())
    return "PASS_CRYPT_SHA256_READER"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="action", required=True)
    subparsers.add_parser("prepare").add_argument("--client-id", required=True)
    subparsers.add_parser("verify").add_argument("--acl-confirmed", action="store_true")
    args = parser.parse_args()
    try:
        print(prepare(args.client_id) if args.action == "prepare" else verify(args.acl_confirmed))
    except (OSError, KeyError, ValueError, subprocess.SubprocessError) as error:
        print("READER_NOT_CONFIRMED " + type(error).__name__)
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
