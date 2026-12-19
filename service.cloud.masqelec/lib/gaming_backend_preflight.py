"""C14: offline preflight for the opt-in Gaming catalogue systemd drop-in."""
import argparse
from base64 import b64encode
import os
from pathlib import Path
import re
import stat

from . import firmware_signature, gaming_catalog, gaming_catalog_runtime, gaming_github, quiesce
from .rclone_two_mount_journal import _private_dir

RUNTIME_DIR = "gaming-runtime-v1"
COMMON = {"role", "branch", "library_id", "public_keys"}
MASTER = {"inbox", "spool", "baseline", "confirmed_export"}
MASTER_OPTIONAL = {"signing_key"}
OPTIONAL = {"read_token", "publish_token"}
KEY_FILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\.pem")
MASTER_PATHS = {"inbox": "inbox", "spool": "spool",
                "baseline": "baseline.json", "confirmed_export": "confirmed.json"}


def private_file(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o600):
        raise ValueError("Unsafe Gaming runtime file")


def validate_layout(profile):
    profile = Path(profile)
    if not profile.is_absolute():
        raise ValueError("Gaming profile must be absolute")
    root = profile / RUNTIME_DIR
    for directory in (root, root / "spool", profile / "gaming-catalog-v2"):
        _private_dir(directory)
    path = root / "config.json"
    private_file(path)
    config = gaming_catalog.decode(gaming_catalog_runtime.read_handoff(root, "config.json", 16384))
    if not isinstance(config, dict) or config.get("role") not in ("MASTER", "CLIENT"):
        raise ValueError("Invalid Gaming role")
    required = COMMON | (MASTER if config["role"] == "MASTER" else set())
    allowed = required | OPTIONAL | (MASTER_OPTIONAL if config["role"] == "MASTER" else set())
    if not required <= config.keys() or not config.keys() <= allowed:
        raise ValueError("Invalid Gaming runtime fields")
    if config["branch"] != gaming_github.LAB_BRANCH:
        raise ValueError("Only the isolated Gaming lab channel is admitted")
    if not isinstance(config["library_id"], str) or not config["library_id"].strip():
        raise ValueError("Invalid Gaming library identity")
    for field in OPTIONAL & config.keys():
        if not isinstance(config[field], str) or not config[field].strip():
            raise ValueError("Invalid Gaming token field")
    if config["role"] == "CLIENT" and "publish_token" in config:
        raise ValueError("CLIENT cannot publish")
    keys = config["public_keys"]
    if not isinstance(keys, dict) or not keys:
        raise ValueError("Missing pinned Gaming public keys")
    for key_id, filename in keys.items():
        if (not isinstance(key_id, str) or not key_id.strip()
                or not isinstance(filename, str) or not KEY_FILE.fullmatch(filename)):
            raise ValueError("Invalid Gaming key reference")
        private_file(root / filename)
        gaming_catalog_runtime.read_handoff(root, filename, 4096)
    if config["role"] == "MASTER":
        if any(config[key] != value for key, value in MASTER_PATHS.items()):
            raise ValueError("Invalid fixed MASTER handoff layout")
        _private_dir(root / "inbox")
        for filename in ("baseline.json", "confirmed.json"):
            private_file(root / filename)
        if "signing_key" in config:
            name = config["signing_key"]
            if not isinstance(name, str) or not KEY_FILE.fullmatch(name) or not config.get("publish_token"):
                raise ValueError("Invalid Gaming signing key reference")
            private_file(root / name)
    return path


def verify_ed25519():
    # RFC 8032 test vector 2: public data only, no private key or network.
    public = bytes.fromhex("3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c")
    pem = (b"-----BEGIN PUBLIC KEY-----\n"
           + b64encode(firmware_signature.ED25519_DER_PREFIX + public)
           + b"\n-----END PUBLIC KEY-----\n")
    signature = bytes.fromhex(
        "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da"
        "085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00")
    firmware_signature.verify_signature(b"\x72", signature, pem)


def check(profile):
    path = validate_layout(profile)
    # Instantiate the existing runtime: loads jsonschema, pinned keys and
    # local paths, but does not tick the scheduler or make a network request.
    gaming_catalog_runtime.configured(quiesce.ROOT, Path(profile), path, lambda: False)
    verify_ed25519()


def main():
    parser = argparse.ArgumentParser(description="Offline Gaming backend preflight")
    parser.add_argument("--profile", required=True, type=Path)
    args = parser.parse_args()
    try:
        check(args.profile)
    except Exception as error:
        # Never log config data, tokens, file contents or exception arguments.
        print("GAMING_BACKEND_PREFLIGHT=FAIL (" + type(error).__name__ + ")", flush=True)
        return 1
    print("GAMING_BACKEND_PREFLIGHT=PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
