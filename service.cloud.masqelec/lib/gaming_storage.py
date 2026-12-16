"""Private, optional Gaming slot. Independent from multimedia and MQC2."""
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
import os
import stat

from . import backend_owner, quiesce, rclone_token_policy as policy
from . import rclone_two_mount_health as health
from . import rclone_two_mount_journal as journal
from . import rclone_two_mount_plan as plan, rclone_two_mount_startup_stage as stage

CRYPT_REMOTE = policy.GAMING_CRYPT_REMOTE
NATIVE_LOCK = "gaming-native"
RCLONE = "/storage/.config/rclone/rclone"
CRYPT_CONF = Path(plan.GAMING_CONF).with_name("account3.crypt.conf")
CRYPT_KEYS = {"password", "password2"}


def read_private(path):
    raw, _ = stage._read_file(path, confidential=True)
    metadata = Path(path).lstat()
    if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.geteuid()
            or metadata.st_nlink != 1 or stat.S_IMODE(metadata.st_mode) != 0o600):
        raise ValueError("Untrusted Gaming configuration")
    return raw


def validate_crypt(raw, media_configs=()):
    config = policy.sections(raw)
    if set(config) != {CRYPT_REMOTE}:
        raise ValueError("Gaming crypt requires one separate wrapper")
    opts = config[CRYPT_REMOTE]
    if set(opts) != CRYPT_KEYS or not opts["password"] or not opts["password2"]:
        raise ValueError("Untrusted Gaming crypt key file")
    media_keys = {value for raw in media_configs for section in policy.sections(raw).values()
                  if section.get("type") == "crypt"
                  for key in ("password", "password2") if (value := section.get(key))}
    if opts["password"] == opts["password2"] or media_keys.intersection((opts["password"], opts["password2"])):
        raise ValueError("Gaming crypt requires independent secrets")
    return opts


def configure_account(raw, *, encrypted):
    """Add the non-secret crypt stanza; the OneDrive OAuth bytes are unchanged."""
    policy.validate_gaming_account(raw)
    if CRYPT_REMOTE in policy.sections(raw):
        if not encrypted:
            raise ValueError("Explicit migration required to switch Gaming encryption")
        return raw
    if not encrypted:
        return raw
    layout = "\n".join(f"{key} = {value}" for key, value in policy.GAMING_CRYPT_LAYOUT.items())
    configured = raw.rstrip(b"\r\n") + f"\n\n[{CRYPT_REMOTE}]\n{layout}\n".encode()
    policy.validate_gaming_account(configured)
    return configured


def prepare_account(raw, media_configs, *, crypt=None):
    """Validate a staged account without changing canonical config or any file."""
    media_configs = tuple(media_configs)
    if len(media_configs) != 2:
        raise ValueError("Expected both multimedia accounts")
    ids = set()
    for media in media_configs:
        identity = policy.onedrive_ids(policy.sections(media))
        if len(identity) != 1 or ids.intersection(identity):
            raise ValueError("Invalid multimedia identities")
        ids.update(identity)
    policy.validate_gaming_account(raw, ids)
    raw = configure_account(raw, encrypted=crypt is not None)
    if crypt is not None:
        validate_crypt(crypt, media_configs)
    return raw, crypt


def mount_command(mode, options=None):
    # The keys are supplied by rclone's standard remote environment options.
    # This keeps the durable OAuth file as the sole token refresh target.
    if mode == "plain" and options is None:
        remote, environment = policy.GAMING_REMOTE, {}
    elif mode == "crypt" and options is not None and set(options) == CRYPT_KEYS:
        remote = CRYPT_REMOTE
        environment = {f"RCLONE_CONFIG_{CRYPT_REMOTE.upper()}_{key.upper()}": value
                       for key, value in options.items()}
    else:
        raise ValueError("Gaming mount mode and key configuration disagree")
    return [RCLONE, "mount", remote + ":", plan.GAMING_ROOT, "--config",
            plan.GAMING_CONF, "--read-only", "--log-level", "ERROR"], environment


def mount(mode):
    notify = os.environ.get("NOTIFY_SOCKET")
    if os.geteuid() != 0 or not notify:
        raise PermissionError("Gaming mount requires the managed local service")
    journal._private_dir(Path(plan.GAMING_CONF).parent)
    with quiesce.operation(worker="gaming_mount", classification="CRITICAL_BLOCKER"), \
            quiesce._lock(NATIVE_LOCK, backend_owner.EXCLUSIVE, quiesce.ROOT) as fd:
        raw = read_private(plan.GAMING_CONF)
        media = tuple(read_private(path) for path in plan.ACCOUNT_CONFS)
        crypt = read_private(CRYPT_CONF) if mode == "crypt" else None
        configured, _ = prepare_account(raw, media, crypt=crypt)
        if configured != raw:
            raise ValueError("Install the prepared account configuration before starting the unit")
        command, secrets = mount_command(mode, validate_crypt(crypt, media) if crypt is not None else None)
        # Discover executable and files only at fixed trusted paths. No RC or config overrides.
        env = {"PATH": "/usr/bin:/bin", "LANG": "C", "NOTIFY_SOCKET": notify, **secrets}
        os.set_inheritable(fd, True)
        os.execve(command[0], command, env)


class MountState(Enum):
    MISSING = "MISSING_CONFIG"
    ABSENT = "ABSENT"
    STARTING = "STARTING"
    ACTIVE = "ACTIVE"
    DEGRADED = "DEGRADED"
    UNKNOWN = "UNKNOWN"


def observe_mount(mountinfo, *, mode):
    """Classify kernel topology only, without touching content or asserting health."""
    if (mode not in ("plain", "crypt", "unified") or not isinstance(mountinfo, str)
            or not mountinfo or len(mountinfo) > 1024 * 1024):
        return MountState.UNKNOWN
    try:
        entry = health.mount_entries(mountinfo).get(plan.GAMING_ROOT)
    except (ValueError, TypeError):
        return MountState.UNKNOWN
    if entry is None:
        return MountState.ABSENT
    rows = [line.partition(" - ")[0].split() for line in mountinfo.splitlines()]
    targets = [row for row in rows if health._decode(row[4]) == plan.GAMING_ROOT]
    source = {"plain": policy.GAMING_REMOTE, "crypt": CRYPT_REMOTE,
              "unified": "users_gaming_1"}[mode]
    if (len(targets) != 1 or "ro" not in targets[0][5].split(",")
            or entry["fstype"] != "fuse.rclone" or entry["fsroot"] != "/"
            or entry["source"] != source + ":"):
        return MountState.DEGRADED
    return MountState.ACTIVE


@dataclass(frozen=True)
class Quota:
    total: int | None
    used: int | None
    free: int | None

    def __post_init__(self):
        if any(value is not None and (type(value) is not int or value < 0)
               for value in (self.total, self.used, self.free)):
            raise ValueError("Invalid quota")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--mount", required=True, choices=("plain", "crypt"))
    mount(parser.parse_args().mount)
