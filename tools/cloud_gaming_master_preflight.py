"""One read-only SSH probe for an explicitly authorized Cloud MASTER."""
import argparse
import ast
import configparser
from datetime import datetime
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

ADDON = Path("/storage/.kodi/addons/service.cloud.masqelec")
CONFIG = Path("/storage/.config/rclone")
CANDIDATE = Path.home() / ".config/rclone/gaming-lab/c07-a-crypt-candidate/account3.conf"
FENCE = Path("/storage/.config/masqelec/rclone-writer-fence/.lock")
NATIVE = Path("/run/masqelec-cloud-quiesce/gaming-native")


def private_ini(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        metadata = os.fstat(stream.fileno())
        if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.geteuid()
                or stat.S_IMODE(metadata.st_mode) != 0o600 or metadata.st_nlink != 1):
            raise ValueError("CONFIG_PROTECTION")
        data = stream.read(1024 * 1024 + 1)
    if not data or len(data) > 1024 * 1024:
        raise ValueError("CONFIG_SIZE")
    ini = configparser.ConfigParser(interpolation=None)
    ini.read_string(data.decode("utf-8-sig"))
    if ini.defaults():
        raise ValueError("CONFIG_DEFAULTS")
    return ini


def identity_tag(key, value):
    if not value:
        raise ValueError("IDENTITY_MISSING")
    return hmac.digest(key, value.encode("utf-8"), "sha256").hex()


def compare_media(accounts, key, candidate_tag):
    ids, crypt = [], []
    for index, ini in enumerate(accounts, 1):
        wrapper = ini[f"users_library_{index}"]
        names = [entry for entry in ini.sections() if ini[entry].get("type") == "onedrive"]
        name, sep, _ = wrapper.get("remote", "").partition(":")
        if (len(ini.sections()) != 2 or names != [name] or not sep
                or wrapper.get("type") != "crypt" or not ini[name].get("drive_type")):
            raise ValueError("MEDIA_LAYOUT")
        ids.append(identity_tag(key, ini[name].get("drive_id")))
        crypt.append({
            "content_encrypted": wrapper.get("no_data_encryption", "false").lower() == "false",
            "filename_encryption_off": wrapper.get("filename_encryption", "standard") == "off",
            "directory_name_encryption_matches": (
                wrapper.get("directory_name_encryption", "").lower() == "false"
                if "directory_name_encryption" in wrapper else None
            ),
        })
    return {"media_identities_distinct": len(set(ids)) == 2,
            "gaming_identity_unique": not any(hmac.compare_digest(other, candidate_tag) for other in ids),
            "crypt": crypt}


def master_role():
    # Read the active addon's configured comparison values without importing Kodi modules.
    names = {"DEFAULT_MASTER_ETH0_MACS", "DEFAULT_MASTER_NODE_NAME_ZEROTIER", "ZT_CONFIG_DIRS"}
    settings = {}
    for node in ast.parse((ADDON / "lib/device_utils.py").read_text()).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            if node.targets[0].id in names:
                settings[node.targets[0].id] = ast.literal_eval(node.value)
    mac = Path("/sys/class/net/eth0/address").read_text().strip().lower().replace(":", "")
    if mac not in re.split(r"[,\s]+", settings["DEFAULT_MASTER_ETH0_MACS"].lower().replace(":", "").replace("-", "")):
        return False
    for directory in settings["ZT_CONFIG_DIRS"]:
        files = [p for p in Path(directory).glob("*.conf") if re.fullmatch(r"[a-f0-9]{16}", p.stem)]
        if len(files) > 32:
            return False
        candidates = []
        for path in files:
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                with os.fdopen(fd, "rb") as stream:
                    metadata = os.fstat(stream.fileno())
                    if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > 65536:
                        continue
                    fields = {}
                    for line in stream.read(65537).splitlines():
                        name, sep, value = line.partition(b"=")
                        if name in (b"C", b"COO"):
                            break
                        if sep and name in (b"n", b"nwid", b"id"):
                            if name in fields:
                                fields = {}
                                break
                            fields[name] = value.strip()
                    if fields and fields.get(b"nwid", path.stem.encode()).lower() == path.stem.encode():
                        candidates.append((metadata.st_mtime_ns, fields.get(b"n", b"")))
            except OSError:
                continue
        if candidates:
            newest = max(time for time, _ in candidates)
            winners = [name for time, name in candidates if time == newest]
            return winners == [settings["DEFAULT_MASTER_NODE_NAME_ZEROTIER"].encode()]
    return False


def command(*args):
    return subprocess.check_output(args, stderr=subprocess.DEVNULL, timeout=5,
                                   env={"PATH": "/usr/bin:/bin", "LC_ALL": "C", "RCLONE_CONFIG": "/dev/null"},
                                   text=True)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def tvheadend_status(activity):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

    def get(endpoint, *, timeout_s, query=None):
        url = "http://127.0.0.1:9981/api/" + endpoint
        if query:
            url += "?" + urllib.parse.urlencode(query)
        try:
            with opener.open(url, timeout=min(timeout_s, 2)) as result:
                data = result.read(2 * 1024 * 1024 + 1)
                if len(data) <= 2 * 1024 * 1024:
                    return True, result.status, json.loads(data), ""
        except (OSError, ValueError):
            pass
        return False, None, None, ""

    result = activity.check_legacy_activity(get).status
    return result if re.fullmatch(r"(?:IDLE|DEFERRED_[A-Z_]{1,60})", result) else "UNVERIFIED"


def lock_state(path, locks):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return "ABSENT"
    if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600 or info.st_uid != 0:
        return "UNSAFE"
    device = f"{os.major(info.st_dev):02x}:{os.minor(info.st_dev):02x}:{info.st_ino}"
    return "BUSY" if any(device in line.split() for line in locks.splitlines()) else "NO_LOCK_AT_SAMPLE"


def native_writers():
    counts = [0, 0, 0]
    for process in Path("/proc").iterdir():
        if not process.name.isdecimal():
            continue
        try:
            with (process / "cmdline").open("rb") as stream:
                args = stream.read(16385).split(b"\0")
        except (FileNotFoundError, ProcessLookupError):
            continue
        if not args or args[0].rsplit(b"/", 1)[-1] != b"rclone":
            continue
        for index in range(3):
            config = os.fsencode(CONFIG / "isolated-mounts" / f"account{index + 1}.conf")
            if config in args[1:] or b"--config=" + config in args[1:]:
                counts[index] += 1
    return counts


def running_cloud_version():
    if command("systemctl", "show", "-p", "ActiveState", "--value", "kodi.service").strip() != "active":
        return None
    age = int(command("systemctl", "show", "-p", "ActiveEnterTimestampMonotonic", "--value",
                      "kodi.service").strip()) / 1_000_000
    if age <= 0 or age > time.monotonic():
        return None
    started = time.time() - (time.monotonic() - age)
    path = Path("/storage/.kodi/userdata/addon_data/service.cloud.masqelec/service.log")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        metadata = os.fstat(stream.fileno())
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != 0:
            return None
        stream.seek(max(0, metadata.st_size - 1024 * 1024))
        log = stream.read(1024 * 1024).decode("utf-8", "replace")
    matches = re.findall(r"^\[(\d{4}-\d{2}-\d{2} [\d:]{8})\].*?Cloud ([0-9][0-9A-Za-z.+-]{1,31})"
                         r"\. Inicio del servicio\.", log, flags=re.MULTILINE)
    for timestamp, version in reversed(matches):
        if started - 3 <= datetime.fromisoformat(timestamp).timestamp() <= time.time() + 3:
            return version
    return None


def oauth_flags():
    mapping = {"RCLONE_TWO_MOUNT_FEATURE_ALLOWED": "isolated_supported",
               "RCLONE_TWO_MOUNT_MASTER_SYNC_ENABLED": "master_sync_enabled",
               "RCLONE_TOKEN_SYNC_ENABLED": "legacy_sync_enabled"}
    result = {}
    for node in ast.parse((ADDON / "lib/constants.py").read_text()).body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and type(node.value.value) is bool:
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in mapping:
                    result[mapping[target.id]] = node.value.value
    service = ast.parse((ADDON / "service.py").read_text())
    result["runtime_uses_writer_fence"] = any(
        isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        and node.func.attr == "run_serialized" and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "rclone_two_mount_writer_fence" for node in ast.walk(service)
    )
    return result


def collect(key, tag):
    report = {"master_role": False}
    try:
        report["master_role"] = os.geteuid() == 0 and master_role()
    except (OSError, ValueError, KeyError, SyntaxError):
        return report
    if not report["master_role"]:
        return report
    sys.path.insert(0, str(ADDON))
    try:
        from lib import rclone_two_mount_health as health, rclone_two_mount_rollout as rollout
        from lib import tvheadend_activity as activity
    except ImportError:
        return {**report, "addon_helpers_available": False}
    report["addon_helpers_available"] = True

    def snapshot(name, probe):
        try:
            report[name] = probe()
        except (OSError, ValueError, KeyError, TypeError, configparser.Error, subprocess.SubprocessError, ET.ParseError):
            report[name] = None

    snapshot("accounts", lambda: compare_media(
        [private_ini(CONFIG / "isolated-mounts" / f"account{i}.conf") for i in (1, 2)], key, tag))

    def general():
        config = private_ini(CONFIG / "rclone.conf")
        types = [config[name].get("type") for name in config.sections()]
        return {"onedrive_sections": types.count("onedrive"), "google_drive_sections": types.count("drive"),
                "gaming_absent": "gaming" not in config and "gaming_crypt" not in config}

    def units():
        names = rollout.LEGACY_SERVICES + rollout.NEW_SERVICES + rollout.BIND_SERVICES
        return {"legacy_active": sum(command("systemctl", "show", "-p", "ActiveState", "--value", name).strip() == "active"
                                     for name in names[:4]),
                "isolated_active": sum(command("systemctl", "show", "-p", "ActiveState", "--value", name).strip() == "active"
                                       for name in names[4:])}

    snapshot("general", general)
    snapshot("units", units)
    snapshot("media_layout", lambda: health.check_two_fuse_four_bind(Path("/proc/self/mountinfo").read_text()))
    snapshot("slot3_available", lambda: not any(
        os.path.lexists(CONFIG / "isolated-mounts" / name) for name in ("account3.conf", "account3.crypt.conf")
    ) and "/storage/.mnt/cloud/3" not in health.mount_entries(Path("/proc/self/mountinfo").read_text()))
    snapshot("native_writers", native_writers)
    snapshot("locks", lambda: {name: lock_state(path, Path("/proc/locks").read_text())
                                for name, path in (("writer_fence", FENCE), ("gaming_native", NATIVE))})
    snapshot("oauth_flags", oauth_flags)
    snapshot("version_cloud_active", running_cloud_version)
    snapshot("version_cloud_installed", lambda: safe_version(ET.parse(ADDON / "addon.xml").getroot().get("version"), ""))
    snapshot("version_rclone", lambda: safe_version(command(str(CONFIG / "rclone"), "version").splitlines()[0], "rclone v"))
    snapshot("notify_advertised", lambda: "Type=notify" in command(str(CONFIG / "rclone"), "mount", "--help"))
    snapshot("tvheadend_activity", lambda: tvheadend_status(activity))
    return report


def safe_version(value, prefix):
    match = re.fullmatch(re.escape(prefix) + r"([0-9][0-9A-Za-z.+-]{1,31})", value or "")
    return match.group(1) if match else None


def sanitize(report):
    """Treat SSH stdout as an external boundary; never echo arbitrary values."""
    if not isinstance(report, dict) or type(report.get("master_role")) is not bool:
        raise ValueError("REMOTE_RESPONSE_UNVERIFIED")
    allowed_flags = ("master_role", "addon_helpers_available", "media_layout", "slot3_available",
                     "notify_advertised")
    cleaned = {name: report[name] for name in allowed_flags
               if name in report and (type(report[name]) is bool or report[name] is None)}
    for key in ("version_cloud_installed", "version_cloud_active", "version_rclone"):
        value = report.get(key)
        cleaned[key] = safe_version(value, "") if isinstance(value, str) else None
    status = report.get("tvheadend_activity")
    cleaned["tvheadend_activity"] = status if status in (
        "IDLE", "DEFERRED_TVH_SUBSCRIPTIONS", "DEFERRED_RECORDING", "DEFERRED_UPCOMING_RECORDING",
        "DEFERRED_BACKGROUND_ACTIVITY", "DEFERRED_ACTIVITY_UNKNOWN",
    ) else "UNVERIFIED"
    for key, fields in {
        "general": ("onedrive_sections", "google_drive_sections", "gaming_absent"),
        "units": ("legacy_active", "isolated_active"),
        "locks": ("writer_fence", "gaming_native"),
        "accounts": ("media_identities_distinct", "gaming_identity_unique"),
        "oauth_flags": ("isolated_supported", "master_sync_enabled", "legacy_sync_enabled", "runtime_uses_writer_fence"),
    }.items():
        value = report.get(key)
        if isinstance(value, dict):
            cleaned[key] = {field: value[field] for field in fields if field in value and (
                type(value[field]) is bool or (key in ("general", "units")
                                              and type(value[field]) is int and 0 <= value[field] <= 1024)
                or (key == "locks" and value[field] in ("ABSENT", "UNSAFE", "BUSY", "NO_LOCK_AT_SAMPLE"))
            )}
    if "accounts" in cleaned:
        rows = report["accounts"].get("crypt")
        if isinstance(rows, list) and len(rows) == 2 and all(isinstance(row, dict) for row in rows):
            cleaned["accounts"]["crypt"] = [
                {field: row[field] for field in ("content_encrypted", "filename_encryption_off",
                                                  "directory_name_encryption_matches")
                 if field in row and (type(row[field]) is bool or row[field] is None)}
                for row in rows
            ]
    writers = report.get("native_writers")
    if isinstance(writers, list) and len(writers) == 3 and all(type(n) is int and 0 <= n <= 1024 for n in writers):
        cleaned["native_writers"] = writers
    return cleaned


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--authorized-master", required=True, help="host or user@host explicitly authorized for this probe")
    parser.add_argument("--identity", type=Path, help="optional SSH identity path")
    args = parser.parse_args()
    if not re.fullmatch(r"(?:[A-Za-z0-9_][A-Za-z0-9_.-]*@)?[A-Za-z0-9][A-Za-z0-9_.-]*", args.authorized_master):
        parser.error("Use an SSH host or alias")
    try:
        key = secrets.token_bytes(32)
        tag = identity_tag(key, private_ini(CANDIDATE)["gaming"].get("drive_id"))
        # No private config is transferred. Only the ephemeral comparison input travels by stdin.
        payload = Path(__file__).read_text() + f"\nprint(json.dumps(collect(bytes.fromhex('{key.hex()}'), '{tag}')))\n"
        command_line = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=5"]
        if args.identity:
            command_line.extend(["-o", "IdentitiesOnly=yes", "-i", str(args.identity)])
        command_line.extend([args.authorized_master, "/usr/bin/python3 -B -"])
        remote = subprocess.check_output(command_line, input=payload, text=True, stderr=subprocess.DEVNULL, timeout=45)
        report = sanitize(json.loads(remote))
        print(json.dumps(report, sort_keys=True))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, configparser.Error):
        print('{"result":"BLOCKED","reason":"READ_ONLY_PROBE_UNAVAILABLE"}')
        return 2
    return 0 if report["master_role"] else 2


if __name__ == "__main__" and __file__ != "<stdin>":
    raise SystemExit(main())
