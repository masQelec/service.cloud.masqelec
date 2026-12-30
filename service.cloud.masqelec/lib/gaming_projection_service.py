"""Transient systemd scope for one authenticated POSIX projection."""
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys

from . import gaming, gaming_dependencies, gaming_native_fuse, quiesce as q
from .rclone_two_mount_journal import _private_dir

SYSTEMCTL = "/usr/bin/systemctl"
SYSTEMD_RUN = "/usr/bin/systemd-run"
FAILURE_CODES = frozenset({"FUSE_INIT_FAILED", "FUSE_LOOP_EXITED", "FUSE_LOOP_FAILED",
                           "FUSE_METADATA_TIMEOUT", "FUSE_METADATA_UNVERIFIED",
                           "FUSE_READY_NOTIFY_FAILED", "FUSE_IO_FAILED",
                           "FUSE_START_FAILED", "FUSE_PROJECTION_NOT_READY",
                           "PACK_PILOT_MARKER", "PACK_IDENTITY", "PACK_REVISION",
                           "PACK_FILES", "PACK_DIRS", "PACK_SOURCE_CHANGED", "PACK_SIZE",
                           "PACK_CACHE_DIRECTORY", "PACK_PRIVATE_FILE", "PACK_CACHE_ENTRY",
                           "PACK_DISK_HASH", "PACK_CACHE_SPACE", "PACK_HASH",
                           "PACK_SHORT", "INDEX_DIGEST", "NATIVE_CACHE_SPACE"})


def failure_code(error):
    code = str(error)
    return code if code in FAILURE_CODES else type(error).__name__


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
        lines = Path("/proc/self/mountinfo").read_text().splitlines()
        if not lines:
            raise ValueError("Projection mount inventory unverified")
        identity = self.identity(reservation)
        for line in lines:
            left, sep, right = line.partition(" - ")
            fields, filesystem = left.split(), right.split()
            if not sep or len(fields) < 6 or len(filesystem) < 3:
                raise ValueError("Projection mount inventory unverified")
            if (fields[4] == str(mount)
                    or fields[4].startswith(str(mount) + "/")
                    or filesystem[1] == identity):
                records.append((fields, filesystem))
        if not records:
            return False
        if (len(records) != 1 or len(records[0][1]) < 2 or not records[0][1][0].startswith("fuse")
                or records[0][0][4] != str(mount) or records[0][0][3] != "/"
                or records[0][1][1] != self.identity(reservation)
                or not {"ro", "nosuid", "nodev", "noexec"} <= set(records[0][0][5].split(","))):
            raise ValueError("Foreign or unsafe Gaming projection")
        return True

    def absent(self, reservation):
        """Prove no projection for this identity, without stopping anything."""
        target = self.path(reservation)
        identity = self.identity(reservation)
        unit = identity + ".service"
        group = "/system.slice/" + unit

        def state():
            result = subprocess.run(
                [SYSTEMCTL, "show", "--all", "-p", "LoadState", "-p", "ActiveState",
                 "-p", "MainPID", "-p", "ControlGroup", "-p", "Job", unit],
                capture_output=True, text=True, timeout=1)
            fields = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
            if result.returncode and not (result.returncode == 1 and fields.get("LoadState") == "not-found"):
                raise ValueError("Projection unit state unverified")
            return fields

        def no_mount():
            lines = Path("/proc/self/mountinfo").read_text().splitlines()
            if not lines:
                raise ValueError("Projection mount inventory unverified")
            for line in lines:
                left, sep, right = line.partition(" - ")
                fields, filesystem = left.split(), right.split()
                if not sep or len(fields) < 6 or len(filesystem) < 3:
                    raise ValueError("Projection mount inventory unverified")
                if (fields[4] == str(target) or fields[4].startswith(str(target) + "/")
                        or filesystem[1] == identity):
                    return False
            return True

        def no_path():
            for path in (target, self.root / ("projection-fault-" + reservation)):
                try:
                    path.lstat()
                except FileNotFoundError:
                    continue
                return False
            return True

        before = state()
        if (before["LoadState"] not in ("loaded", "not-found")
                or before["ActiveState"] not in ("inactive", "failed")
                or before["MainPID"] != "0" or before["Job"] not in gaming.NO_JOB
                or before["ControlGroup"] not in ("", group)):
            return False
        return (no_mount() and no_path() and not gaming._processes((group,))[group]
                and before == state() and no_mount() and no_path())

    def native_state(self, reservation):
        from . import gaming_mixed as mixed
        state = q.read_state(self.root, mixed.GAME)
        return bool(state and state.get("native") and state.get("reservation") == reservation)

    def native_runtime_root(self):
        from . import gaming_navigation as nav
        return gaming_native_fuse.private_root(nav.PROFILE)

    def start(self, reservation):
        private = self.native_state(reservation)
        memory = "128M"
        if private:
            from . import gaming_pack_pilot as pack, gaming_mixed as mixed
            state = q.read_state(self.root, mixed.GAME)
            if pack.marker(self.root, state.get("boot"), state["native"]):
                memory = "384M"
            runtime = gaming_native_fuse.install(self.native_runtime_root())
            native = runtime / "lib"
        else:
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
            "--property=NoNewPrivileges=yes", "--property=MemoryMax=" + memory,
            "--working-directory=" + str(Path(__file__).resolve().parents[1]),
            "--setenv=LD_LIBRARY_PATH=" + str(native),
            *(["--setenv=PATH=" + str(runtime / "bin") + ":/usr/bin:/bin"] if private else []),
            sys.executable, "-EB",
            "-m", "lib.gaming_projection_service", reservation,
        ]
        # -E ignores Python environment variables but the linker still uses LD_LIBRARY_PATH.
        try:
            subprocess.run(command, check=True, timeout=45, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError) as error:
            reason = self.failure_reason(reservation, "FUSE_START_FAILED")
            print("GAMING_PROJECTION_START_FAILED=" + reason, file=sys.stderr, flush=True)
            raise ValueError(reason) from error
        if self.faulted(reservation):
            reason = self.failure_reason(reservation, "FUSE_PROJECTION_NOT_READY")
            print("GAMING_PROJECTION_START_FAILED=" + reason, file=sys.stderr, flush=True)
            raise ValueError(reason)

    def failure_reason(self, reservation, fallback):
        record = q.read_state(self.root, "projection-fault-" + reservation)
        if record and record.get("reservation") == reservation:
            code = record.get("reason")
            if isinstance(code, str) and code in FAILURE_CODES:
                return code
        return fallback

    def stop(self, reservation):
        path = self.path(reservation)
        unit = self.identity(reservation) + ".service"
        # Refuse foreign/aliased mounts before stopping any worker.
        self.mounted(reservation)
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
            if self.native_state(reservation):
                fusermount = str(gaming_native_fuse.install(self.native_runtime_root()) / "bin/fusermount3")
            else:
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
        if (q.read_state(self.root, "projection-fault-" + reservation) is not None
                or not self.mounted(reservation)):
            return True
        # A dead worker can leave an apparently valid FUSE mount behind.
        try:
            result = subprocess.run([SYSTEMCTL, "is-active", "--quiet",
                                     self.identity(reservation) + ".service"],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1)
            return (result.returncode != 0 or
                    q.read_state(self.root, "projection-fault-" + reservation) is not None)
        except (OSError, subprocess.SubprocessError):
            return True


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
        if mixed.projector.native_state(sys.argv[1]):
            gaming_native_fuse.enable(mixed.projector.native_runtime_root())
        else:
            gaming_dependencies.enable()
        mixed.serve_projection(sys.argv[1], notify)
    except (OSError, ValueError, RuntimeError, ImportError, KeyError) as error:
        # Startup codes are fixed by hold_projected; other errors are classified
        # without printing paths, catalog data or external command arguments.
        print("GAMING_PROJECTION_FAILED=" + failure_code(error), file=sys.stderr, flush=True)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
