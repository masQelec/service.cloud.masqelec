"""Private Ubuntu administration for the existing C07 Gaming account."""
import argparse
import base64
import configparser
import fcntl
import json
import os
from pathlib import Path
import stat
import subprocess
import urllib.error
import urllib.request

HOME = Path.home()
MOUNT = HOME / "GamingCloud"
PROFILE = HOME / ".config/rclone/gaming-lab/c07-a-crypt-candidate"
STATE = HOME / ".config/masqelec-gaming"
CACHE = HOME / ".cache/masqelec-gaming"
CONFIG = PROFILE / "account3.conf"
UNIT = "gaming-cloud.service"
RC = "http://127.0.0.1:5578/"
REMOTE = "gaming_crypt:"


def protected(path, directory=False):
    data = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if (not kind(data.st_mode) or data.st_uid != os.geteuid()
            or stat.S_IMODE(data.st_mode) != (0o700 if directory else 0o600)
            or not directory and data.st_nlink != 1):
        raise ValueError("Unsafe GamingCloud ownership or permissions")


def private_ini(path):
    protected(path)
    config = configparser.ConfigParser(interpolation=None)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "r", encoding="utf-8-sig") as stream:
        config.read_file(stream)
    if config.defaults():
        raise ValueError("Unexpected GamingCloud defaults")
    return config


def mount_present():
    with Path("/proc/self/mountinfo").open() as stream:
        return any(line.partition(" - ")[0].split()[4] == str(MOUNT) for line in stream)


def mount():
    protected(PROFILE, directory=True)
    protected(STATE, directory=True)
    protected(CACHE, directory=True)
    if mount_present():
        raise ValueError("GamingCloud target is already mounted")
    protected(MOUNT, directory=True)
    if any(MOUNT.iterdir()):
        raise ValueError("GamingCloud target contains local files")
    lease = os.open(PROFILE / ".c07-a4-admin.lock",
                    os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        protected(PROFILE / ".c07-a4-admin.lock")
        fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        profile = private_ini(CONFIG)
        if (set(profile.sections()) != {"gaming", "gaming_crypt"}
                or profile["gaming"].get("type") != "onedrive"
                or profile["gaming"].get("drive_type") != "personal"
                or not profile["gaming"].get("drive_id")
                or not profile["gaming"].get("token")
                or dict(profile["gaming_crypt"]) != {
                    "type": "crypt", "remote": "gaming:", "filename_encryption": "off",
                    "directory_name_encryption": "false",
                }):
            raise ValueError("Unexpected GamingCloud profile")
        crypt = private_ini(PROFILE / "account3.crypt.conf")
        if crypt.sections() != ["gaming_crypt"] or set(crypt["gaming_crypt"]) != {"password", "password2"}:
            raise ValueError("Unexpected GamingCloud key layout")
        keys = crypt["gaming_crypt"]
        if not all(keys.values()) or keys["password"] == keys["password2"]:
            raise ValueError("Invalid GamingCloud crypt keys")
        protected(STATE / "rc.htpasswd")
        args = [
            "/usr/bin/rclone", "mount", REMOTE, str(MOUNT), "--config", str(CONFIG),
            "--cache-dir", str(CACHE), "--vfs-cache-mode", "writes",
            "--vfs-cache-max-size", "8G", "--vfs-write-back", "10s",
            "--dir-perms", "0700", "--file-perms", "0600", "--default-permissions",
            "--transfers", "2", "--checkers", "4", "--tpslimit", "4",
            "--tpslimit-burst", "4", "--retries", "3", "--retries-sleep", "20s",
            "--log-level", "ERROR", "--rc", "--rc-addr", "127.0.0.1:5578",
            "--rc-htpasswd", str(STATE / "rc.htpasswd"),
        ]
        # Only the native rclone process receives the crypt options. The lock
        # follows that process across exec and covers natural OAuth renewal.
        env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "HOME": str(HOME),
               "NOTIFY_SOCKET": os.environ["NOTIFY_SOCKET"],
               "RCLONE_CONFIG_GAMING_CRYPT_PASSWORD": keys["password"],
               "RCLONE_CONFIG_GAMING_CRYPT_PASSWORD2": keys["password2"]}
        os.set_inheritable(lease, True)
        os.execve(args[0], args, env)
    finally:
        os.close(lease)


class DirectOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def rpc(method, args=None):
    if method not in ("vfs/stats", "operations/about", "operations/stat",
                      "core/stats", "core/transferred"):
        raise ValueError("Unsupported GamingCloud control method")
    secret = STATE / "rc.password"
    protected(STATE, directory=True)
    protected(secret)
    token = base64.b64encode(b"gaming:" + secret.read_bytes().strip()).decode()
    request = urllib.request.Request(
        RC + method, data=json.dumps(args or {}).encode(),
        headers={"Authorization": "Basic " + token, "Content-Type": "application/json"},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), DirectOnly())
    with opener.open(request, timeout=12) as result:
        raw = result.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError("GamingCloud control response too large")
    return json.loads(raw)


def pending():
    data = rpc("vfs/stats")
    disk = data["diskCache"]
    result = {key: disk[key] for key in ("uploadsQueued", "uploadsInProgress", "erroredFiles")}
    if not all(type(value) is int and value >= 0 for value in result.values()) or type(disk.get("outOfSpace")) is not bool:
        raise ValueError("Unknown upload state")
    return {**result, "outOfSpace": disk["outOfSpace"]}


def safe_stop():
    state = pending()
    if any(state.values()):
        raise ValueError("Hay subidas pendientes. El montaje sigue activo.")
    # A normal unmount refuses a busy filesystem. Never use lazy or force.
    subprocess.run(["/usr/bin/fusermount3", "-u", str(MOUNT)], check=True)
    subprocess.run(["systemctl", "--user", "stop", UNIT], check=True)
    if mount_present():
        raise ValueError("El montaje sigue activo.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("mount", "pending", "quota", "safe-stop", "restart"))
    action = parser.parse_args().action
    try:
        if action == "mount":
            mount()
        elif action == "pending":
            print(json.dumps(pending(), sort_keys=True))
        elif action == "quota":
            data = rpc("operations/about", {"fs": REMOTE})
            print(json.dumps({key: value for key, value in data.items()
                              if key in ("total", "used", "free") and type(value) is int}))
        else:
            safe_stop()
            if action == "restart":
                subprocess.run(["systemctl", "--user", "start", UNIT], check=True)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        # Never include rclone or HTTP diagnostic bodies in user output.
        if type(error) is ValueError and str(error) in (
            "Hay subidas pendientes. El montaje sigue activo.", "El montaje sigue activo.",
        ):
            print(error)
        else:
            print("GamingCloud: operación no confirmada (" + type(error).__name__ + ").")
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
