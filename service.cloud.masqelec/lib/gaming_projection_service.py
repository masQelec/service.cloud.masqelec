"""Transient systemd scope for one authenticated POSIX projection."""
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys

from . import gaming, gaming_dependencies, quiesce as q
from .rclone_two_mount_journal import _private_dir

SYSTEMCTL = "/usr/bin/systemctl"
SYSTEMD_RUN = "/usr/bin/systemd-run"


def available():
    return (gaming_dependencies.native_library() is not None
            and Path("/dev/fuse").exists() and Path(SYSTEMD_RUN).is_file())


class SystemProjection:
    def __init__(self, root):
        self.root = root

    def path(self, reservation):
        if not gaming.uuid_text(reservation):
            raise ValueError("Invalid projection identity")
        return self.root / ("projection-" + reservation)

    def identity(self, reservation):
        return "masqelec-cloud-projection-" + self.path(reservation).name.removeprefix("projection-")

    def mounted(self, reservation):
        mount = self.path(reservation)
        records = []
        for line in Path("/proc/self/mountinfo").read_text().splitlines():
            left, _, right = line.partition(" - ")
            fields, filesystem = left.split(), right.split()
            if len(fields) >= 6 and fields[4] == str(mount):
                records.append((fields, filesystem))
        if not records:
            return False
        if (len(records) != 1 or len(records[0][1]) < 2 or not records[0][1][0].startswith("fuse")
                or records[0][1][1] != self.identity(reservation)
                or not {"ro", "nosuid", "nodev", "noexec"} <= set(records[0][0][5].split(","))):
            raise ValueError("Foreign or unsafe Gaming projection")
        return True

    def start(self, reservation):
        native = gaming_dependencies.native_library()
        if native is None or not available():
            raise ValueError("Projection dependencies unavailable")
        target = self.path(reservation)
        target.mkdir(mode=0o700, exist_ok=False)
        _private_dir(target)
        command = [
            SYSTEMD_RUN, "--quiet", "--collect", "--unit=" + self.identity(reservation),
            "--service-type=notify", "--property=NotifyAccess=main",
            "--property=TimeoutStartSec=40s", "--property=TimeoutStopSec=10s",
            "--property=KillMode=control-group", "--property=UMask=0077",
            "--property=NoNewPrivileges=yes", "--property=MemoryMax=128M",
            "--working-directory=" + str(Path(__file__).resolve().parents[1]),
            "--setenv=LD_LIBRARY_PATH=" + str(native), sys.executable, "-EB",
            "-m", "lib.gaming_projection_service", reservation,
        ]
        # -E ignores Python environment variables but the linker still uses LD_LIBRARY_PATH.
        subprocess.run(command, check=True, timeout=45, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if not self.mounted(reservation):
            raise ValueError("Gaming projection failed to become ready")

    def stop(self, reservation):
        path = self.path(reservation)
        unit = self.identity(reservation) + ".service"
        result = subprocess.run([SYSTEMCTL, "show", "-p", "LoadState", "--value", unit],
                                capture_output=True, text=True, timeout=3)
        load = result.stdout.strip()
        if result.returncode and load != "not-found":
            raise ValueError("Projection systemd state unverified")
        if load == "loaded":
            subprocess.run([SYSTEMCTL, "stop", unit], check=True, timeout=13)
        elif load != "not-found":
            raise ValueError("Projection unit ownership unverified")
        if self.mounted(reservation):
            # A killed worker can leave its FUSE superblock behind. This target
            # was proved ours above, and the caller has already proved game exit.
            fusermount = shutil.which("fusermount3", path="/storage/.config/rclone:/usr/bin:/bin")
            if fusermount is None:
                raise ValueError("Projection cannot be unmounted safely")
            subprocess.run([fusermount, "-u", str(path)], check=True, timeout=5)
        if self.mounted(reservation):
            raise ValueError("Gaming projection remains mounted")
        if path.exists():
            _private_dir(path)
            path.rmdir()
        (self.root / ("projection-fault-" + reservation)).unlink(missing_ok=True)

    def faulted(self, reservation):
        return (q.read_state(self.root, "projection-fault-" + reservation) is not None
                or not self.mounted(reservation))


def notify():
    address = os.environ.get("NOTIFY_SOCKET")
    if not address:
        raise ValueError("Projection requires a managed service")
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sender:
        sender.sendto(b"READY=1", "\0" + address[1:] if address.startswith("@") else address)


def main():
    from . import gaming_mixed

    if os.geteuid() != 0 or len(sys.argv) != 2 or not gaming.uuid_text(sys.argv[1]):
        return 2
    try:
        boot = gaming.BOOT.read_text().strip()
        mixed = gaming_mixed.configured(boot)
        if mixed is None:
            return 2
        gaming_dependencies.enable()
        mixed.serve_projection(sys.argv[1], notify)
    except (OSError, ValueError, RuntimeError, ImportError, KeyError):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
