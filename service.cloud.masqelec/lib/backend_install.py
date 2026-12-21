"""Install the persistent Cloud unit without switching the backend owner.

Registration is safe on a running Kodi. Activation is a separate transaction:
never start/enable the unit or change the selector from this installer.
"""
import os
from pathlib import Path
import stat
import subprocess

from . import coreelec_systemd_dir, rclone_two_mount_atomic_install as atomic

UNIT_NAME = "masqelec-cloud-backend.service"
UNIT_DIR = Path("/storage/.config/system.d")
ADDON = Path("/storage/.kodi/addons/service.cloud.masqelec")
PROFILE = "/storage/.kodi/userdata/addon_data/service.cloud.masqelec"
PYTHON = Path("/usr/bin/python3")
UNIT = ("""[Unit]
Description=Cloud masQelec persistent backend
After=local-fs.target
Before=kodi.service
RequiresMountsFor=/storage

[Service]
Type=simple
User=root
WorkingDirectory=/storage/.kodi/addons/service.cloud.masqelec
ExecStart=/usr/bin/python3 -EBs -m lib.cloud_daemon --profile """ + PROFILE + """ --gaming-ipc --start-if-selected
Restart=on-failure
RestartSec=10
TimeoutStopSec=45
RuntimeDirectory=masqelec-cloud-quiesce
RuntimeDirectoryMode=0700
RuntimeDirectoryPreserve=yes
UMask=0077
NoNewPrivileges=yes

[Install]
WantedBy=multi-user.target
""").encode("ascii")


def _systemctl(*args):
    result = subprocess.run(["systemctl", *args], stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, timeout=10, check=True)
    return result.stdout.decode("utf-8", "strict")


def _exact(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        return (stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                and info.st_mode & 0o022 == 0 and info.st_nlink == 1
                and stream.read(len(UNIT) + 1) == UNIT)


def _properties(run):
    raw = run("show", UNIT_NAME, "-p", "LoadState", "-p", "FragmentPath",
              "-p", "DropInPaths", "--no-pager")
    return dict(line.split("=", 1) for line in raw.splitlines() if "=" in line)


def _loaded(run, path):
    values = _properties(run)
    return (values.get("LoadState") == "loaded"
            and values.get("FragmentPath") == str(path)
            and values.get("DropInPaths") == "")


def _is_root():
    return os.geteuid() == 0


def ensure_installed(*, folder=UNIT_DIR, addon=ADDON, python=PYTHON, run=_systemctl):
    """Idempotent registration: no start, stop, enable, disable or selector write."""
    if not _is_root():
        return "BLOCKED_BACKEND_PRIVILEGE"
    folder = Path(folder)
    path = folder / UNIT_NAME
    try:
        # Never install a unit pointing at a missing addon or interpreter.
        source = Path(addon) / "lib" / "cloud_daemon.py"
        if not source.is_file() or source.is_symlink() or not Path(python).is_file():
            return "BLOCKED_BACKEND_SOURCE"
        coreelec_systemd_dir.ensure_directory(str(folder))
        atomic._trusted_folder(str(folder))
        if os.path.lexists(path):
            if not _exact(path):
                return "BLOCKED_BACKEND_UNIT_CONFLICT"
            if _loaded(run, path):
                return "BACKEND_UNIT_READY"
        else:
            existing = _properties(run)
            if (existing.get("LoadState") != "not-found"
                    or existing.get("FragmentPath") or existing.get("DropInPaths")):
                return "BLOCKED_BACKEND_UNIT_CONFLICT"
            atomic.install_exclusive(str(path), UNIT, 0o644)
        run("daemon-reload")
        return "BACKEND_UNIT_READY" if _loaded(run, path) else "BLOCKED_BACKEND_UNIT_UNVERIFIED"
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        return "BLOCKED_BACKEND_INSTALL"
