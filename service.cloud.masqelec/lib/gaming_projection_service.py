"""Transient systemd scope for one authenticated POSIX projection."""
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time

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
                           "PACK_SHORT", "INDEX_DIGEST", "NATIVE_CACHE_SPACE",
                           "SQUASHFS_RUNTIME_FAULT", "SQUASHFS_MEDIA_BUSY", "USB_REQUIRED",
                           "SQUASHFS_VFS_PROFILE", "SQUASHFS_RECOVERY_REQUIRED",
                           "SQUASHFS_START_FAILED", "SQUASHFS_DESCRIPTOR_PIN", "SQUASHFS_CONTENT_ROOT",
                           "SQUASHFS_CANCELLED", "SQUASHFS_REMOTE_CHANGED", "SQUASHFS_SPACE_LOW",
                           "PREPARATION_CANCELLED", "OFFLINE", "MOUNT_CHANGED", "SQUASHFS_PILOT", "SQUASHFS_GENERATION"})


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

    def squash_state(self, reservation):
        from . import gaming_mixed as mixed, gaming_native_protocol as protocol
        state = q.read_state(self.root, mixed.GAME)
        if state and state.get("reservation") == reservation and protocol.squash(state):
            return state
        return None

    def mounted(self, reservation):
        state = self.squash_state(reservation)
        if state:
            from . import gaming_squashfs_runtime as sr, gaming_squashfs_volume as volumes
            mount = sr.work(reservation)/"mount"
            # During startup readiness may not exist yet. Never treat a foreign
            # mount as an owned SquashFS merely by filesystem type.
            rows = volumes.mount_rows()
            if not any(a[4] == str(mount) or a[4].startswith(str(mount)+"/") for a,b in rows):
                return False
            info = (Path("/dev/mapper")/sr.work(reservation).name).stat()
            number = f"{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}"
            volumes.require_mount(mount, number, rows=rows)
            return True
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
            squash = self.squash_state(reservation)
            if squash:
                from . import gaming_squashfs_runtime as sr
                if not sr.absent_state(self.root, squash):
                    return False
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

    def start(self, reservation, *, cancelled=lambda: False):
        private = self.native_state(reservation)
        memory = "128M"
        squash = self.squash_state(reservation)
        if squash:
            native = None
            memory = "384M"
        elif private:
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
        if not squash:
            target.mkdir(mode=0o700, exist_ok=False)
            _private_dir(target)
        command = [
            SYSTEMD_RUN, "--quiet", "--collect", "--unit=" + self.identity(reservation),
            "--service-type=notify", "--property=NotifyAccess=main",
            "--property=TimeoutStartSec=" + ("590s" if squash else "40s"),
            "--property=TimeoutStopSec=" + ("25s" if squash else "10s"),
            "--property=KillMode=control-group", "--property=UMask=0077",
            "--property=NoNewPrivileges=yes", "--property=MemoryMax=" + memory,
            "--working-directory=" + str(Path(__file__).resolve().parents[1]),
            *(["--setenv=LD_LIBRARY_PATH=" + str(native)] if not squash else []),
            *(["--setenv=PATH=" + str(runtime / "bin") + ":/usr/bin:/bin"] if private and not squash else []),
            sys.executable, "-EB",
            "-m", "lib.gaming_projection_service", reservation,
        ]
        # -E ignores Python environment variables but the linker still uses LD_LIBRARY_PATH.
        try:
            if squash:
                # The existing preparation worker can observe daemon shutdown
                # or cancel rather than join a systemd start for ten minutes.
                with subprocess.Popen(command, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL) as child:
                    end = time.monotonic() + 595
                    try:
                        while child.poll() is None:
                            if cancelled() or time.monotonic() >= end:
                                raise ValueError("PREPARATION_CANCELLED")
                            time.sleep(.2)
                        if child.returncode:
                            raise subprocess.CalledProcessError(child.returncode, command)
                    finally:
                        if child.poll() is None:
                            child.terminate()
                            try:
                                child.wait(timeout=2)
                            except subprocess.TimeoutExpired:
                                child.kill()
                                child.wait()
                # NativeOwner must stop/reconcile the unit after a cancelled
                # systemd-run; terminating its CLI is not a service teardown.
            else:
                subprocess.run(command, check=True, timeout=45, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError) as error:
            reason = self.failure_reason(reservation, "SQUASHFS_START_FAILED" if squash else "FUSE_START_FAILED")
            print("GAMING_PROJECTION_START_FAILED=" + reason, file=sys.stderr, flush=True)
            raise ValueError(reason) from error
        if self.faulted(reservation):
            reason = self.failure_reason(reservation, "SQUASHFS_START_FAILED" if squash else "FUSE_PROJECTION_NOT_READY")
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
        squash = self.squash_state(reservation)
        if squash:
            from . import gaming_mixed as mixed
            if mixed.game_unit()[0] != "EXITED":
                raise ValueError("SQUASHFS_RECOVERY_REQUIRED")
        else:
            self.mounted(reservation)
        result = subprocess.run([SYSTEMCTL, "show", "-p", "LoadState", "--value", unit],
                                capture_output=True, text=True, timeout=3)
        load = result.stdout.strip()
        if result.returncode and load != "not-found":
            raise ValueError("Projection systemd state unverified")
        if load == "loaded":
            subprocess.run([SYSTEMCTL, "stop", unit], check=True, timeout=30 if squash else 13)
        elif load != "not-found":
            raise ValueError("Projection unit ownership unverified")
        if squash:
            from . import gaming_squashfs_runtime as sr
            # Existing NativeOwner proves exit before stop. Recheck before
            # operating orphaned block devices; never force teardown.
            from . import gaming_mixed as mixed
            if mixed.game_unit()[0] != "EXITED":
                raise ValueError("SQUASHFS_RECOVERY_REQUIRED")
            sr.recover(self.root, squash)
        if self.mounted(reservation):
            if squash:
                raise ValueError("SQUASHFS_RECOVERY_REQUIRED")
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
        if mixed.projector.squash_state(sys.argv[1]):
            pass
        elif mixed.projector.native_state(sys.argv[1]):
            gaming_native_fuse.enable(mixed.projector.native_runtime_root())
        else:
            gaming_dependencies.enable()
        mixed.serve_projection(sys.argv[1], notify)
    except (OSError, ValueError, RuntimeError, ImportError, KeyError) as error:
        # Startup codes are fixed by hold_projected; other errors are classified
        # without printing paths, catalog data or external command arguments.
        code = failure_code(error)
        if len(sys.argv) == 2:
            try:
                if mixed is not None and mixed.projector.squash_state(sys.argv[1]):
                    q.write_state(mixed.root, "projection-fault-"+sys.argv[1],
                                  {"reservation": sys.argv[1], "reason": code})
            except (OSError, ValueError, UnboundLocalError):
                pass
        print("GAMING_PROJECTION_FAILED=" + code, file=sys.stderr, flush=True)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
