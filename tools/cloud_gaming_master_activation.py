"""One explicitly authorized MASTER slot-3 transaction. No permanent enable."""
import argparse
import base64
import configparser
import fcntl
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import signal
import stat
import subprocess
import sys
import tempfile

ADDON = Path("/storage/.kodi/addons/service.cloud.masqelec")
CONFIG = Path("/storage/.config/rclone/isolated-mounts")
UNIT_NAME = "masqelec_rclone_gaming@crypt.service"
UNIT_PATH = Path("/storage/.config/system.d") / UNIT_NAME
MOUNT = Path("/storage/.mnt/cloud/3")
RCLONE = "/storage/.config/rclone/rclone"
CANDIDATE = Path.home() / ".config/rclone/gaming-lab/c07-a-crypt-candidate"
ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}
TVHEADEND_ENDPOINTS = {
    "status/subscriptions", "status/inputs", "dvr/entry/grid_upcoming",
    "mpegts/mux_sched/grid", "epggrab/config/load", "epggrab/config",
}


class TrialError(RuntimeError):
    pass


class RcloneError(TrialError):
    def __init__(self, stderr):
        super().__init__(process_failure(stderr))
        # Never retain a provider error body. Record only terms from this finite set.
        words = re.findall(r"[a-z0-9]+", stderr.decode("utf-8", "replace").casefold())
        vocabulary = set((
            "aborted access account already api auth authentication backend bad cannot capability "
            "certificate checksum client conflict connection content copy create denied directory "
            "disabled dns empty error exceeded exist exists failed file forbidden filesystem folder "
            "found forbidden graph hash header host http https identity incomplete invalid invalidrequest "
            "invalidargument invalidoperation itemnotfound locked limit malformed method microsoft missing "
            "mount name network no not object onedrive open operation outside over permission policy "
            "quota rate read readonly refused remote request response retry returned root scope server "
            "shared signature size source storage success target temp timeout token too truncated "
            "unauthenticated unauthorized unavailable unknown unsupported upload url validation version "
            "write 400 401 403 404 405 409 413 429 500 502 503 504"
        ).split())
        self.terms = [word for word in words if word in vocabulary][-32:]


def private(path, directory=False):
    meta = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if (not kind(meta.st_mode) or meta.st_uid != os.geteuid()
            or stat.S_IMODE(meta.st_mode) != (0o700 if directory else 0o600)
            or (not directory and meta.st_nlink != 1)):
        raise TrialError("MODE_OR_OWNER")


def read_private(path):
    private(path)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        return stream.read(1024 * 1024 + 1)


def ini(data):
    parser = configparser.ConfigParser(interpolation=None)
    parser.read_string(data.decode("utf-8-sig"))
    if parser.defaults():
        raise TrialError("CONFIG_DEFAULTS")
    return parser


def validate_pair(account_bytes, key_bytes, media):
    account, crypt = ini(account_bytes), ini(key_bytes)
    if (set(account) != {"DEFAULT", "gaming", "gaming_crypt"}
            or list(crypt.sections()) != ["gaming_crypt"]
            or dict(account["gaming_crypt"]) != {
                "type": "crypt", "remote": "gaming:", "filename_encryption": "off",
                "directory_name_encryption": "false",
            }):
        raise TrialError("GAMING_PROFILE")
    remote = account["gaming"]
    keys = dict(crypt["gaming_crypt"])
    if (remote.get("type") != "onedrive" or remote.get("drive_type") != "personal"
            or not remote.get("drive_id") or not json.loads(remote.get("token", "{}")).get("refresh_token")
            or set(keys) != {"password", "password2"}
            or len(set(keys.values())) != 2 or not all(keys.values())):
        raise TrialError("GAMING_PROFILE")
    ids = {remote["drive_id"]}
    for index, content in enumerate(media, 1):
        config = ini(content)
        wrapper = config[f"users_library_{index}"]
        name, sep, _ = wrapper.get("remote", "").partition(":")
        if (not sep or wrapper.get("type") != "crypt" or wrapper.get("filename_encryption") != "off"
                or wrapper.get("directory_name_encryption") != "false"
                or config[name].get("type") != "onedrive" or not config[name].get("drive_id")
                or config[name]["drive_id"] in ids
                or any(value in keys.values() for value in (wrapper.get("password"), wrapper.get("password2")))):
            raise TrialError("MEDIA_PROFILE")
        ids.add(config[name]["drive_id"])
    return {"RCLONE_CONFIG_GAMING_CRYPT_" + key.upper(): value for key, value in keys.items()}


def install_new(path, data, mode, created):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    created.append(path)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(parent)
    finally:
        os.close(parent)


def process_failure(stderr):
    text = stderr.decode("utf-8", "replace").casefold()
    checks = (
        ("OAUTH_AUTH_FAILURE", ("invalid_grant", "invalid refresh token", "invalid_client", "token expired", "unauthenticated")),
        ("REMOTE_WRITE_ACCESS_DENIED", ("403", "insufficientpermissions", "accessdenied", "access denied", "unauthorized")),
        ("CONFIG_READ_ONLY", ("read-only", "read only")),
        ("PROVIDER_RATE_LIMIT", ("429", "throttl", "rate limit")),
        ("DNS_FAILURE", ("no such host", "dns")),
        ("UNSUPPORTED_COMMAND_OR_FLAG", ("unknown command", "unknown flag", "not supported")),
        ("OBJECT_NOT_FOUND", ("object not found", "directory not found")),
        ("TLS_VALIDATION_FAILURE", ("x509", "certificate")),
        ("NETWORK_TIMEOUT", ("timeout", "timed out", "deadline exceeded")),
    )
    return next((code for code, signals in checks if any(signal in text for signal in signals)),
                "SUBPROCESS_FAILED")


def transaction(payload):
    sys.path.insert(0, str(ADDON))
    from lib import quiesce as q, rclone_two_mount_health as health
    from lib import rclone_two_mount_writer_fence as fence, tvheadend_activity as activity
    import urllib.parse
    import urllib.request

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

    def api(endpoint, *, timeout_s, query=None):
        if not (endpoint in TVHEADEND_ENDPOINTS or re.fullmatch(r"[a-z0-9_/]+", endpoint)):
            return False, None, None, ""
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

    def child(*args, environment=ENV, source=None, timeout=70):
        # If the SSH parent disappears, a running worker still owns admission.
        fd = getattr(q._owner, "fd", None)
        capture = subprocess.run(args, input=source, cwd="/", env=environment,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 timeout=timeout, pass_fds=(fd,) if fd is not None else ())
        if capture.returncode:
            if args[0] == RCLONE:
                raise RcloneError(capture.stderr)
            raise TrialError(process_failure(capture.stderr))
        return capture.stdout

    def unit(prop):
        return child("/usr/bin/systemctl", "show", "-p", prop, "--value", UNIT_NAME).decode().strip()

    def mounted():
        return health.mount_entries(Path("/proc/self/mountinfo").read_text()).get(str(MOUNT))

    def verify_topology():
        raw = Path("/proc/self/mountinfo").read_text()
        entries = health.mount_entries(raw)
        entry = entries.get(str(MOUNT))
        if (not entry or entry["fstype"] != "fuse.rclone" or entry["source"] != "gaming_crypt:"
                or entry["fsroot"] != "/"):
            raise TrialError("UNEXPECTED_MOUNT")
        rows = [line.partition(" - ")[0].split() for line in raw.splitlines()]
        flags = [row[5].split(",") for row in rows if row[4] == str(MOUNT)]
        if len(flags) != 1 or "ro" not in flags[0] or not health.check_two_fuse_four_bind(raw):
            raise TrialError("TOPOLOGY_OR_PERMISSIONS")

    report = {"result": "BLOCKED", "installed": False, "readiness": False,
              "native_writer_lock": False, "digest_verified": False, "synthetic_removed": False,
              "final_active": False, "rollback": "NOT_NEEDED"}
    created = []
    made_mount = False
    needs_cleanup = False
    probe = "masqelec-c07-a3-" + secrets.token_hex(16) + ".bin"
    target = "gaming_crypt:" + probe
    data = b"masQelec C07-A3 Gaming synthetic integrity check\n" * 64
    account_path, key_path = CONFIG / "account3.conf", CONFIG / "account3.crypt.conf"
    environment = ENV

    def start_mount():
        child("/usr/bin/systemctl", "start", UNIT_NAME)
        if unit("ActiveState") != "active" or unit("SubState") != "running" or unit("Type") != "notify":
            raise TrialError("SYSTEMD_NOT_READY")
        pid = int(unit("MainPID"))
        if pid <= 0 or not os.path.samefile(f"/proc/{pid}/exe", RCLONE):
            raise TrialError("UNEXPECTED_MAIN_PROCESS")
        try:
            with q._lock("gaming-native", fcntl.LOCK_EX | fcntl.LOCK_NB, q.ROOT):
                pass
        except BlockingIOError:
            report["native_writer_lock"] = True
        else:
            raise TrialError("NO_NATIVE_WRITER_LOCK")
        verify_topology()
        report["readiness"] = True
        report["gaming_fuse_observed"] = True

    def stop_mount():
        child("/usr/bin/systemctl", "stop", UNIT_NAME, timeout=45)
        if mounted() or unit("MainPID") != "0":
            raise TrialError("STOP_UNVERIFIED")

    def listing():
        return child(RCLONE, "--config", str(account_path), "--retries", "1",
                     "--contimeout", "6s", "--timeout", "12s", "lsf", "gaming_crypt:",
                     "--files-only", "--max-depth", "1", "--include", "/" + probe,
                     environment=environment, timeout=24).decode().splitlines()

    def remove_probe():
        names = listing()
        if names == [probe]:
            child(RCLONE, "--config", str(account_path), "--retries", "1", "deletefile", target,
                  environment=environment, timeout=24)
        elif names:
            raise TrialError("SYNTHETIC_OWNERSHIP_UNVERIFIED")
        if listing():
            raise TrialError("SYNTHETIC_REMOVAL_UNVERIFIED")
        report["synthetic_removed"] = True

    def operation():
        nonlocal made_mount, needs_cleanup, environment
        phase = "GATE"
        try:
            if os.geteuid() != 0:
                raise TrialError("ROOT_REQUIRED")
            # Cloud must be alive. Trying to take the service lock here must fail.
            try:
                with q.service():
                    pass
            except BlockingIOError:
                report["cloud_alive"] = True
            else:
                raise TrialError("CLOUD_NOT_RUNNING")
            session = q.ROOT / "session-v1"
            if session.exists() and json.loads(session.read_text()).get("mode") != "NORMAL":
                raise TrialError("GAME_SESSION_ACTIVE")
            if activity.check_legacy_activity(api).status != "IDLE":
                raise TrialError("TVHEADEND_ACTIVITY_UNSAFE")
            if not health.check_two_fuse_four_bind(Path("/proc/self/mountinfo").read_text()):
                raise TrialError("MEDIA_LAYOUT_UNSAFE")
            if (unit("LoadState") != "not-found" or mounted()
                    or any(os.path.lexists(file) for file in (UNIT_PATH, account_path, key_path))):
                raise TrialError("SLOT3_NOT_FREE")
            private(CONFIG, directory=True)
            data_conf, keys, unit_body = (base64.b64decode(payload[name], validate=True)
                                         for name in ("config", "keys", "unit"))
            media = tuple(read_private(CONFIG / f"account{i}.conf") for i in (1, 2))
            environment = {**ENV, **validate_pair(data_conf, keys, media)}
            phase = "INSTALL"
            if not MOUNT.exists():
                MOUNT.mkdir(mode=0o700)
                made_mount = True
            else:
                info = MOUNT.lstat()
                if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022 or any(MOUNT.iterdir()):
                    raise TrialError("UNSAFE_MOUNT_TARGET")
            install_new(account_path, data_conf, 0o600, created)
            install_new(key_path, keys, 0o600, created)
            install_new(UNIT_PATH, unit_body, 0o644, created)
            child("/usr/bin/systemctl", "daemon-reload")
            report["installed"] = True
            if payload.get("readiness_already_verified") is not True:
                phase = "START"
                start_mount()
                stop_mount()
            phase = "SYNTHETIC_WRITE"
            with q._lock("gaming-native", fcntl.LOCK_EX | fcntl.LOCK_NB, q.ROOT):
                quota = json.loads(child(RCLONE, "--config", str(account_path), "--retries", "1",
                                         "about", "gaming:", "--json", timeout=24))
                report["quota"] = {name: quota[name] for name in ("total", "used", "free")
                                   if type(quota.get(name)) is int and quota[name] >= 0}
                if listing():
                    raise TrialError("SYNTHETIC_NAME_ALREADY_EXISTS")
                needs_cleanup = True
                phase = "SYNTHETIC_COPYTO"
                with tempfile.TemporaryDirectory(prefix="c07-a3-", dir="/run") as temp:
                    source_file = Path(temp) / "probe.bin"
                    source_file.write_bytes(data)
                    child(RCLONE, "--config", str(account_path), "--retries", "1",
                          "--contimeout", "6s", "--timeout", "12s",
                          "copyto", str(source_file), target, environment=environment, timeout=30)
                phase = "SYNTHETIC_LIST_AFTER_WRITE"
                if listing() != [probe]:
                    raise TrialError("SYNTHETIC_WRITE_UNVERIFIED")
                report["synthetic_written"] = True
            phase = "SYNTHETIC_READ"
            start_mount()
            result = child("/bin/cat", str(MOUNT / probe), timeout=12)
            if not hmac.compare_digest(hashlib.sha256(data).digest(), hashlib.sha256(result).digest()):
                raise TrialError("SHA256_MISMATCH")
            report["digest_verified"] = True
            report["synthetic_sha256"] = hashlib.sha256(data).hexdigest()
            stop_mount()
            phase = "SYNTHETIC_DELETE"
            with q._lock("gaming-native", fcntl.LOCK_EX | fcntl.LOCK_NB, q.ROOT):
                remove_probe()
                needs_cleanup = False
            phase = "FINAL_START"
            start_mount()
            if unit("UnitFileState") not in ("static", "disabled"):
                raise TrialError("UNEXPECTED_ENABLEMENT")
            after_oauth = ini(read_private(account_path))["gaming"]
            before_oauth = ini(data_conf)["gaming"]
            report["oauth_token_changed"] = not hmac.compare_digest(
                after_oauth.get("token", "").encode(), before_oauth.get("token", "").encode())
            report.update(result="PASS", final_active=True, permanently_enabled=False)
        except (Exception, KeyboardInterrupt) as error:
            report["result"] = "FAIL" if created or made_mount else "BLOCKED"
            report["phase"] = phase
            report["reason"] = str(error) if isinstance(error, TrialError) else type(error).__name__
            if isinstance(error, RcloneError):
                report["rclone_diagnostic_terms"] = error.terms
            if created or made_mount:
                try:
                    if UNIT_PATH in created:
                        stop_mount()
                    if needs_cleanup:
                        with q._lock("gaming-native", fcntl.LOCK_EX | fcntl.LOCK_NB, q.ROOT):
                            remove_probe()
                        needs_cleanup = False
                    for path in reversed(created):
                        path.unlink(missing_ok=True)
                    if made_mount:
                        MOUNT.rmdir()
                    if UNIT_PATH in created:
                        child("/usr/bin/systemctl", "daemon-reload")
                    report.update(rollback="PASS_SLOT3_ONLY", installed=False, final_active=False)
                except (Exception, KeyboardInterrupt):
                    report["rollback"] = "BLOCKED_SLOT3_REQUIRES_INSPECTION"
                    if needs_cleanup:
                        report["synthetic_cleanup_target"] = probe

    try:
        with q._lock("gaming-master-window", fcntl.LOCK_EX | fcntl.LOCK_NB, q.ROOT):
            result = fence.run_serialized(operation, feature_allowed=True)
            if result != "EXECUTED":
                report["reason"] = result
    except (OSError, ValueError):
        report["reason"] = "WINDOW_OR_ADMISSION_UNAVAILABLE"
    report["media_layout_preserved"] = health.check_two_fuse_four_bind(Path("/proc/self/mountinfo").read_text())
    report["tvheadend_activity_final"] = activity.check_legacy_activity(api).status
    return report


def remote():
    os.umask(0o077)

    def interrupted(*_):
        raise KeyboardInterrupt

    for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, interrupted)
    try:
        payload = json.load(sys.stdin)
        print(json.dumps(transaction(payload), sort_keys=True))
    except (Exception, KeyboardInterrupt):
        print('{"result":"BLOCKED","reason":"TRANSACTION_UNAVAILABLE"}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--authorized-master", required=True)
    parser.add_argument("--identity", type=Path, required=True)
    parser.add_argument("--verified-backup", type=Path, required=True)
    parser.add_argument("--readiness-evidence", type=Path)
    args = parser.parse_args()
    if not re.fullmatch(r"root@(?:[0-9]{1,3}\.){3}[0-9]{1,3}", args.authorized_master):
        parser.error("Use the preflight-authorized root address")
    backup = json.loads(args.verified_backup.read_bytes())
    if not all(backup.get(name) is True for name in ("encrypted_backup_verified", "restore_identical", "bad_unlock_rejected")):
        parser.error("Verified key backup required")
    private(CANDIDATE, directory=True)
    source = Path(__file__).read_text()
    unit = Path(__file__).resolve().parents[1] / "service.cloud.masqelec/lab" / UNIT_NAME
    raw = {"config": read_private(CANDIDATE / "account3.conf"),
           "keys": read_private(CANDIDATE / "account3.crypt.conf"), "unit": unit.read_bytes()}
    contents = {name: base64.b64encode(value).decode() for name, value in raw.items()}
    if args.readiness_evidence:
        verified = json.loads(args.readiness_evidence.read_bytes())
        if not (verified.get("readiness") is True and verified.get("native_writer_lock") is True
                and verified.get("gaming_fuse_observed") is True and verified.get("rollback") == "PASS_SLOT3_ONLY"):
            parser.error("Evidence of previous readiness and complete rollback required")
        contents["readiness_already_verified"] = True
    payload = json.dumps(contents)
    command = ["/usr/bin/python3", "-Bu", "-c", source, "--remote"]
    result = subprocess.run(
        ["ssh", "-i", str(args.identity), "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
         "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=5", args.authorized_master, shlex.join(command)],
        input=payload, text=True, capture_output=True, timeout=440,
    )
    if result.returncode:
        print('{"result":"BLOCKED","reason":"SSH_TRANSACTION_INTERRUPTED"}')
        return 2
    report = json.loads(result.stdout)
    print(json.dumps(report, sort_keys=True))
    return 0 if report.get("result") == "PASS" else 2


if __name__ == "__main__":
    # C07-A3 is retained for audit. MASTER no longer has a writer role.
    print('{"result":"BLOCKED","reason":"MASTER_READ_ONLY_POLICY"}')
    raise SystemExit(2)
