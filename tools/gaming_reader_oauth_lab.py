"""Interactive, read-only OneDrive Personal pilot for an authorised fixture."""
import argparse
import configparser
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory

from lib.gaming_reader import GraphReader, ReaderAccessDenied, ReaderGrant


def crypt_fixture(raw, path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
        raise ValueError("Invalid isolated fixture crypt config")
    profile = configparser.ConfigParser(interpolation=None)
    profile.read(path, encoding="utf-8")
    if (profile.sections() != ["probe"] or profile.defaults()
            or dict(profile["probe"]).keys() != {"type", "remote", "filename_encryption",
                                                "directory_name_encryption", "password", "password2"}
            or profile["probe"]["type"] != "crypt" or profile["probe"]["remote"] != "/nonexistent"
            or profile["probe"]["filename_encryption"] != "off"
            or profile["probe"]["directory_name_encryption"] != "false"):
        raise ValueError("Expected a local-only synthetic crypt profile")
    with TemporaryDirectory(prefix="gaming-reader-") as temporary:
        root = Path(temporary)
        (root / "reader-probe.bin").write_bytes(raw)
        result = subprocess.run(["/usr/bin/rclone", "--config", str(path), "cat", "probe:reader-probe"],
                                env={"PATH": "/usr/bin:/bin", "HOME": str(Path.home()),
                                     "RCLONE_CONFIG_PROBE_REMOTE": temporary}, capture_output=True,
                                check=True, timeout=20)
        return hashlib.sha256(result.stdout).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("client-id", "account", "drive", "folder", "item", "sha256"):
        parser.add_argument("--" + option, required=True)
    parser.add_argument("--crypt-profile", type=Path, required=True)
    args = parser.parse_args()
    if not sys.stdin.isatty() or not sys.stdout.isatty() or not re.fullmatch(r"[0-9a-f]{64}", args.sha256):
        raise ValueError("Use a private interactive terminal with a fixture SHA-256")
    import msal

    app = msal.PublicClientApplication(args.client_id, authority="https://login.microsoftonline.com/consumers")
    scopes = ["https://graph.microsoft.com/Files.Read"]
    flow = app.initiate_device_flow(scopes=scopes)
    if "user_code" not in flow:
        raise PermissionError("Could not start the reader consent")
    print(flow["message"])
    grant = app.acquire_token_by_device_flow(flow)
    accounts = app.get_accounts(username=args.account)
    if "access_token" not in grant or len(accounts) != 1 or len(app.get_accounts()) != 1:
        raise PermissionError("Reader consent did not match the specified identity")
    account = accounts[0]

    def authorize(*, force_refresh):
        nonlocal grant
        if force_refresh:
            grant = app.acquire_token_silent_with_error(scopes, account=account, force_refresh=True)
        if not grant or "access_token" not in grant or "scope" not in grant:
            raise PermissionError("Reader grant unavailable")
        granted_scopes = frozenset(scope.removeprefix("https://graph.microsoft.com/")
                                   for scope in grant["scope"].split())
        return ReaderGrant(account["home_account_id"], granted_scopes, grant["access_token"])

    reader = GraphReader(account=account["home_account_id"], drive=args.drive, folder=args.folder, authorize=authorize)
    if args.item not in reader.list_authorized():
        raise PermissionError("Synthetic fixture absent from the authorised list")
    for attempt in range(2):
        if attempt:
            authorize(force_refresh=True)
            reader.list_authorized()
        result = crypt_fixture(reader.read_fixture(args.item, max_bytes=1024 * 1024), args.crypt_profile)
        if result != args.sha256:
            raise ValueError("Decrypted synthetic fixture SHA-256 mismatch")
    print("PASS autenticación, listado, crypt, SHA-256, renovación y nueva lectura")
    input("Retira en OneDrive el acceso de esta identidad a la carpeta sintética y pulsa Intro. ")
    try:
        reader.list_authorized()
    except ReaderAccessDenied:
        print("PASS revocación del acceso a la carpeta")
        return
    raise PermissionError("The provider still permits listing after revocation")


if __name__ == "__main__":
    try:
        main()
    except (ImportError, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print("Prueba lectora sin confirmar (" + type(error).__name__ + ").", file=sys.stderr)
        raise SystemExit(2) from None
