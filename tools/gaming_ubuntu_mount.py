"""Private Ubuntu administration for the existing C07 Gaming account."""
import argparse
import base64
import configparser
import fcntl
import json
import os
from pathlib import Path
import re
import signal
import socket
import stat
import subprocess
import time
import urllib.error
import urllib.request

import gaming_rclone_binary as rb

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


def mount_present(*, require_rclone=False):
    with Path("/proc/self/mountinfo").open() as stream:
        for line in stream:
            fields, _, filesystem = line.partition(" - ")
            if fields.split()[4] == str(MOUNT):
                if not require_rclone:
                    return True
                kind, source, _ = filesystem.split(maxsplit=2)
                # rclone can append an options hash to the backend name.
                named_source = REMOTE.endswith(":") and re.fullmatch(
                    re.escape(REMOTE[:-1]) + r"\{[A-Za-z0-9_-]+\}:", source)
                if kind == "fuse.rclone" and (source == REMOTE or named_source):
                    return True
    return False


def cached_writes(cache):
    """Use local metadata only as a conservative recovery signal."""
    metadata = cache / "vfsMeta"
    try:
        directories = [metadata]
        count = 0
        while directories:
            directory = directories.pop()
            if not stat.S_ISDIR(directory.lstat().st_mode):
                return None
            for path in directory.iterdir():
                mode = path.lstat().st_mode
                if stat.S_ISDIR(mode):
                    directories.append(path)
                    continue
                if not stat.S_ISREG(mode):
                    return None
                dirty = json.loads(path.read_bytes())["Dirty"]
                if type(dirty) is not bool:
                    return None
                count += dirty
        return count
    except FileNotFoundError:
        return None if metadata.is_symlink() or metadata.exists() else 0
    except (OSError, ValueError, KeyError, TypeError):
        return None


def notify_systemd(address, message):
    if address.startswith("@"):
        address = "\0" + address[1:]
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as channel:
        channel.sendto(message.encode(), address)


def supervise(args, env, lease, address):
    mounted = False
    last_progress = time.monotonic()
    previous_dirty = cached_writes(CACHE)
    stopping = False
    child = None

    def stop(signum, _frame):
        nonlocal stopping
        stopping = True
        if child is not None and child.poll() is None:
            child.send_signal(signum)

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    with subprocess.Popen(args, env=env, pass_fds=(lease,)) as child:
        if stopping:
            child.send_signal(signal.SIGINT)
        while child.poll() is None:
            if not stopping and not mounted:
                if mount_present(require_rclone=True):
                    notify_systemd(address, "READY=1\nSTATUS=Mounted (FUSE)")
                    mounted = True
                else:
                    dirty = cached_writes(CACHE)
                    now = time.monotonic()
                    if dirty is not None and dirty != previous_dirty:
                        last_progress = now
                    previous_dirty = dirty
                    if dirty != 0:
                        status = "Recovering VFS (cached writes still present)"
                        if now - last_progress >= 600:
                            status = "VFS recovery delayed (no confirmed metadata progress)"
                        notify_systemd(address, f"EXTEND_TIMEOUT_USEC=90000000\nSTATUS={status}")
                    else:
                        notify_systemd(address, "STATUS=Starting (waiting for FUSE)")
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
        if not stopping and child.returncode and mount_present(require_rclone=True):
            # The lock is still held and the process that owned FUSE has exited.
            # A normal unmount leaves a busy mount alone.
            subprocess.run(["/usr/bin/fusermount3", "-u", str(MOUNT)], check=False)
        if not mounted and not stopping:
            notify_systemd(address, "STATUS=rclone exited before FUSE readiness")
            return child.returncode or 1
        return 0 if stopping else child.returncode


def mount(*, supervised=False):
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
            rb.installed(), "mount", REMOTE, str(MOUNT), "--config", str(CONFIG),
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
        address = os.environ["NOTIFY_SOCKET"]
        env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "HOME": str(HOME),
               "RCLONE_CONFIG_GAMING_CRYPT_PASSWORD": keys["password"],
               "RCLONE_CONFIG_GAMING_CRYPT_PASSWORD2": keys["password2"]}
        if supervised:
            raise SystemExit(supervise(args, env, lease, address))
        env["NOTIFY_SOCKET"] = address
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
    parser.add_argument("action", choices=("mount", "supervised-mount", "pending", "quota", "safe-stop", "restart"))
    action = parser.parse_args().action
    try:
        if action in ("mount", "supervised-mount"):
            mount(supervised=action == "supervised-mount")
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
