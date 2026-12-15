"""Prepare and exercise isolated OneDrive Personal reader profiles on Ubuntu."""
import argparse
import configparser
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
from tempfile import NamedTemporaryFile, TemporaryDirectory

from tools.gaming_ubuntu_mount import private_ini, protected


BASE = Path.home() / ".local/state/masqelec-gaming/c07-a9-reader-pilot"
DRIVE_ITEM_ID = re.compile(r"[A-Za-z0-9!_-]{1,256}")
RCLONE = "/usr/bin/rclone"
FIXTURE = "reader-probe"
SCOPES = "Files.Read offline_access"
ROLES = ("master", "client")


def private_write(path, data):
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def write_ini(path, profile):
    from io import StringIO

    contents = StringIO()
    profile.write(contents)
    private_write(path, contents.getvalue().encode())


def rclone(profile, *command, payload=None):
    return subprocess.run([RCLONE, "--config", str(profile), "--log-level", "ERROR", "--retries", "1",
                           "--low-level-retries", "1", *command], input=payload, capture_output=True,
                          timeout=45, env={"PATH": "/usr/bin:/bin", "HOME": str(Path.home())})


def prepare_fixture(root):
    if (root / "fixture.sha256").exists():
        protected(root / "fixture.sha256")
        protected(root / (FIXTURE + ".bin"))
        private_ini(root / "fixture-crypt.conf")
        return
    with TemporaryDirectory(dir=root) as directory:
        scratch = Path(directory)
        config = scratch / "rclone.conf"
        local = configparser.ConfigParser(interpolation=None)
        local["probe"] = {"type": "crypt", "remote": str(scratch / "vault"),
                          "filename_encryption": "off", "directory_name_encryption": "false"}
        for field in ("password", "password2"):
            result = rclone(config, "obscure", "-", payload=(secrets.token_urlsafe(32) + "\n").encode())
            result.check_returncode()
            local["probe"][field] = result.stdout.decode().strip()
        write_ini(config, local)
        payload = b"masQelec C07-A9 independent synthetic OneDrive reader fixture\n"
        source = scratch / "source"
        private_write(source, payload)
        rclone(config, "copyto", str(source), "probe:" + FIXTURE).check_returncode()
        cipher = (scratch / "vault" / (FIXTURE + ".bin")).read_bytes()
        if payload in cipher:
            raise ValueError("The reader fixture was not encrypted")
        local["probe"]["remote"] = "/nonexistent"
        write_ini(root / "fixture-crypt.conf", local)
        private_write(root / (FIXTURE + ".bin"), cipher)
        private_write(root / "fixture.sha256", (hashlib.sha256(payload).hexdigest() + "\n").encode())


def prepare_role(root, role, drive, folder, client_id):
    if not all(DRIVE_ITEM_ID.fullmatch(item) for item in (drive, folder, client_id)):
        raise ValueError("Invalid reader folder or client binding")
    path = root / (role + ".conf")
    if path.exists() or path.is_symlink():
        raise ValueError("Reader profile already exists")
    profile = private_ini(root / "fixture-crypt.conf")
    profile["probe"]["remote"] = "reader:"
    profile["reader"] = {"type": "onedrive", "drive_type": "personal", "drive_id": drive,
                         "root_folder_id": folder, "client_id": client_id, "access_scopes": SCOPES}
    write_ini(path, profile)
    private_write(root / (role + ".binding"), (reader_binding(profile["reader"]) + "\n").encode())


def reader_binding(reader):
    return hashlib.sha256(json.dumps({key: value for key, value in reader.items() if key != "token"},
                                     sort_keys=True).encode()).hexdigest()


def checked_role(root, role):
    path = root / (role + ".conf")
    profile = private_ini(path)
    baseline = private_ini(root / "fixture-crypt.conf")
    expected_crypt = dict(baseline["probe"], remote="reader:")
    if set(profile.sections()) != {"reader", "probe"} or dict(profile["probe"]) != expected_crypt:
        raise ValueError("Unexpected reader profile sections or crypt binding")
    reader = profile["reader"]
    if (set(reader) - {"type", "drive_type", "drive_id", "root_folder_id", "client_id", "access_scopes", "token"}
            or reader.get("type") != "onedrive" or reader.get("drive_type") != "personal"
            or not all(DRIVE_ITEM_ID.fullmatch(reader.get(key, "")) for key in ("drive_id", "root_folder_id", "client_id"))
            or set(reader.get("access_scopes", "").split()) != set(SCOPES.split())):
        raise ValueError("Unverified reader configuration")
    token = json.loads(reader.get("token", "{}"))
    if not token.get("access_token") or not token.get("refresh_token"):
        raise ValueError("Interactive consent remains pending")
    expected = root / (role + ".binding")
    protected(expected)
    binding = reader_binding(reader)
    if binding != expected.read_text().strip():
        raise ValueError("Authentication changed the pinned reader folder or client")
    return path, profile, token, binding


def access_denied(result):
    message = result.stderr.decode(errors="replace").lower()
    # A transport failure, token expiry or OAuth error is not folder revocation.
    return (result.returncode != 0 and not re.search(r"401|invalidauthenticationtoken|invalid_grant", message)
            and bool(re.search(r"(?:http[/\d. ]*|status(?: code)?[:= ]+)\s*(?:403|404)\b"
                               r"|\b(?:accessdenied|itemnotfound)\b", message)))


def probe(root, role, action):
    path, profile, original, binding = checked_role(root, role)
    marker = root / (role + ".verified")
    if action == "revoked":
        protected(marker)
        if marker.read_text().strip() != binding:
            raise ValueError("First verify this precise reader/folder binding")
        result = rclone(path, "cat", "probe:" + FIXTURE, "--count", "65537")
        if not access_denied(result):
            raise ValueError("No definitive provider denial on a fresh remote read")
        return "PASS remote_read_denied_after_revocation"
    if action == "refresh":
        expired = dict(original, expiry="2000-01-01T00:00:00Z")
        profile["reader"]["token"] = json.dumps(expired)
        write_ini(path, profile)
    result = rclone(path, "lsf", "probe:", "--max-depth", "1", "--files-only")
    if result.returncode or result.stdout.decode().splitlines() != [FIXTURE]:
        raise ValueError("Native rclone did not list the isolated delegated root")
    result = rclone(path, "cat", "probe:" + FIXTURE, "--count", "65537")
    expected = root / "fixture.sha256"
    protected(expected)
    if result.returncode or hashlib.sha256(result.stdout).hexdigest() != expected.read_text().strip():
        raise ValueError("Native rclone crypt failed the fixture SHA-256")
    if action == "refresh":
        _, _, renewed, _ = checked_role(root, role)
        expiry = datetime.fromisoformat(renewed["expiry"].replace("Z", "+00:00"))
        if renewed["access_token"] == original["access_token"] or expiry <= datetime.now(timezone.utc):
            raise ValueError("A new OAuth access token was not demonstrated")
    private_write(marker, (binding + "\n").encode())
    return "PASS listing_and_crypt_sha256" + (" oauth_refreshed" if action == "refresh" else " fresh_rclone_connection")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("prepare")
    init = commands.add_parser("init-role")
    init.add_argument("role", choices=ROLES)
    for field in ("drive", "folder", "client-id"):
        init.add_argument("--" + field, required=True)
    for name in ("verify", "refresh", "revoked"):
        commands.add_parser(name).add_argument("role", choices=ROLES)
    args = parser.parse_args()
    BASE.mkdir(mode=0o700, parents=True, exist_ok=True)
    protected(BASE, directory=True)
    if args.action == "prepare":
        prepare_fixture(BASE)
        print("PASS synthetic_fixture_ready " + str(BASE / (FIXTURE + ".bin")))
    elif args.action == "init-role":
        prepare_role(BASE, args.role, args.drive, args.folder, args.client_id)
        print("Reader config prepared for interactive consent")
    else:
        print(probe(BASE, args.role, args.action))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        # Diagnostics and stdout from rclone may contain private identifiers.
        print("Pilot not confirmed (" + type(error).__name__ + ").")
        raise SystemExit(2) from None
