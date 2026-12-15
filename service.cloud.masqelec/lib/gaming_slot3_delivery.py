"""Opt-in C10 MASTER delivery and CLIENT staging for the Gaming reader pair."""
import hashlib
from pathlib import Path
import re

from . import chacha_pure, gaming_catalog, gaming_storage
from . import rclone_token_policy as policy
from . import rclone_two_mount_journal as journal

MAX_ENVELOPE = 96 * 1024
MAX_CONF = 24 * 1024
DESTINATION = re.compile(r"[A-Za-z0-9_-]{1,64}")
READER_SCOPES = {"Files.Read", "offline_access"}
READER_OPTIONS = {"type", "drive_type", "drive_id", "root_folder_id", "client_id", "access_scopes", "token"}
STAGED = "gaming-reader-candidate.mqc2"


def logical_path(device):
    if not isinstance(device, str) or not DESTINATION.fullmatch(device):
        raise ValueError("Invalid Gaming delivery destination")
    return f"gaming/config/slot3/{device}.mqc2"


def _reader_pair(account, crypt, media_configs, identity):
    if type(account) is not bytes or type(crypt) is not bytes or not (
            0 < len(account) <= MAX_CONF and 0 < len(crypt) <= MAX_CONF):
        raise ValueError("Invalid Gaming reader pair")
    options = policy.sections(account).get("gaming", {})
    scopes = set(options.get("access_scopes", "").split())
    if (set(options) != READER_OPTIONS
            or tuple(options[name] for name in ("drive_id", "root_folder_id", "client_id")) != identity
            or not all(options[name] for name in ("drive_id", "root_folder_id", "client_id"))
            or scopes != READER_SCOPES):
        raise ValueError("Unbound or non-reader Gaming profile")
    token = policy.oauth_tokens(account)["gaming"]
    if not isinstance(token.get("access_token"), str) or not token["access_token"]:
        raise ValueError("Gaming consent is missing")
    if "scope" in token and (not isinstance(token["scope"], str) or
                             not {"Files.Read"} <= set(token["scope"].split()) <= READER_SCOPES):
        raise ValueError("Unexpected Gaming token grant")
    return gaming_storage.prepare_account(account, media_configs, crypt=crypt)


def _revision(value):
    if type(value) is not int or not 1 <= value <= 2**53 - 1:
        raise ValueError("Invalid Gaming delivery revision")
    return value


def seal_reader(account, crypt, *, device, revision, identity, media_configs,
                secret_key, attested_sha256, master_authorized=False):
    """Package the exact consented reader. The caller operates the private channel."""
    if master_authorized is not True:
        raise PermissionError("Gaming delivery publisher is unauthorised")
    logical_path(device)
    _revision(revision)
    # Scope text alone is insufficient. Require an external ACL/read
    # attestation bound to the exact supplied profile, including its grant.
    if type(account) is not bytes or hashlib.sha256(account).hexdigest() != attested_sha256:
        raise ValueError("Gaming reader profile lacks matching attestation")
    account, crypt = _reader_pair(account, crypt, media_configs, identity)
    raw = gaming_catalog.encode({"slot": 3, "device": device, "revision": revision,
                                 "account": account.decode("utf-8"), "crypt": crypt.decode("utf-8")})
    boxed = chacha_pure.encrypt_v2(raw, secret_key).encode("ascii")
    if len(boxed) > MAX_ENVELOPE:
        raise ValueError("Gaming delivery exceeds size limit")
    return boxed


def _open_reader(boxed, *, device, identity, media_configs, secret_key):
    if type(boxed) is not bytes or not 0 < len(boxed) <= MAX_ENVELOPE:
        raise ValueError("Gaming delivery exceeds size limit")
    value = gaming_catalog.decode(chacha_pure.decrypt_v2(boxed, secret_key))
    if (not isinstance(value, dict) or set(value) != {"slot", "device", "revision", "account", "crypt"}
            or value["slot"] != 3 or value["device"] != device
            or not all(isinstance(value[item], str) for item in ("account", "crypt"))):
        raise ValueError("Wrong Gaming slot or destination")
    _revision(value["revision"])
    _reader_pair(value["account"].encode(), value["crypt"].encode(), media_configs, identity)
    return value


def stage_reader(get_private, *, device, identity, media_configs, secret_key,
                 authorized, staging_dir, enabled=False):
    """Receive one Gaming candidate. Never apply it to a live configuration."""
    if enabled is not True:
        return "DISABLED"
    if authorized(device) is not True:
        return "BLOCKED_DEVICE"
    path = logical_path(device)
    destination = Path(staging_dir)
    journal._private_dir(destination)
    media_configs = tuple(media_configs)
    args = dict(device=device, identity=identity, media_configs=media_configs, secret_key=secret_key)
    boxed = get_private(path, MAX_ENVELOPE)
    candidate = _open_reader(boxed, **args)
    with journal.locked(str(destination)):
        if authorized(device) is not True:
            return "BLOCKED_DEVICE"
        candidate_path = destination / STAGED
        if candidate_path.exists() or candidate_path.is_symlink():
            previous = _open_reader(gaming_storage.read_private(candidate_path), **args)
            if candidate["revision"] <= previous["revision"]:
                return "UNCHANGED" if candidate == previous else "BLOCKED_REVISION"
        journal._replace_private(str(candidate_path), boxed)
    return "STAGED"
