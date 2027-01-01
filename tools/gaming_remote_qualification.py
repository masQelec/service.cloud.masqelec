"""R26-N17-E: read-only binding checks and an explicitly authorised synthetic probe.

No production import, catalogue publication, firmware or appliance operations.
"""
import argparse
import configparser
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import uuid

from lib import gaming_navigation as nav
from lib.gaming_resources import relative_path
from gaming_import import canonical_root, fail
import gaming_rclone_binary as rb
from gaming_import_transfer import Rclone, encode, fingerprint, lock, private_dir, record, lease_fds

REMOTE = "users_gaming_1:"
MOUNT = Path.home() / "GamingCloud"
STATE = Path.home() / ".config/masqelec/gaming-producer/qualification"
MAX_JSON = 64 * 1024**2
PROBE_NAMES = ("stage.partial", "final.bin", "collision.partial")
JOB = re.compile(r"[0-9a-f]{32}")


def unescape_mount(value):
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), value)


def mount_entry(mount, text=None):
    text = Path("/proc/self/mountinfo").read_text() if text is None else text
    matches = []
    for line in text.splitlines():
        left, right = line.split(" - ", 1)
        fields, fs = left.split(), right.split()
        if Path(unescape_mount(fields[4])) == mount:
            matches.append((fields[0], fs[0], unescape_mount(fs[1]), fields[5].split(",")))
    if len(matches) != 1:
        fail("MOUNT_MISSING_OR_AMBIGUOUS")
    mid, fstype, source, options = matches[0]
    if fstype != "fuse.rclone" or source != REMOTE:
        fail("MOUNT_SOURCE_UNEXPECTED")
    return mid, "ro" in options


def flag(args, name):
    values = []
    for i, arg in enumerate(args):
        if arg == name:
            if i + 1 == len(args) or args[i + 1].startswith("--"):
                fail("MOUNT_FLAG_AMBIGUOUS")
            values.append(args[i + 1])
        elif arg.startswith(name + "="):
            values.append(arg[len(name)+1:])
    if len(values) > 1:
        fail("MOUNT_FLAG_AMBIGUOUS")
    return values[0] if values else None


def parse_env(raw):
    return dict(item.split("=", 1) for item in raw.decode(errors="surrogateescape").split("\0")
                if "=" in item)


def private_config(path):
    path = Path(path)
    if not path.is_absolute() or path.resolve(strict=True) != path:
        fail("CONFIG_PATH_UNSAFE")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "r", encoding="utf-8-sig") as src:
        info = os.fstat(src.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_size > 1024**2):
            fail("CONFIG_NOT_PRIVATE")
        parser = configparser.ConfigParser(interpolation=None)
        parser.read_file(src)
    if parser.defaults() or REMOTE[:-1] not in parser:
        fail("CONFIG_REMOTE_MISSING")
    name = REMOTE[:-1]
    section = dict(parser[name])
    chain = {}

    if section.get("type") == "crypt":
        if (
            section.get("filename_encryption") != "off"
            or section.get("directory_name_encryption") != "false"
            or not section.get("password")
            or not section.get("password2")
        ):
            fail("CRYPT_CONFIGURATION_UNEXPECTED")

        target = section.get("remote", "")
        backend, separator, subpath = target.partition(":")

        if (
            not separator
            or subpath
            or not backend
            or backend == name
            or backend not in parser
        ):
            fail("CRYPT_REMOTE_NOT_BOUND")

        chain[name] = section
        name = backend
        section = dict(parser[name])

    if (
        section.get("type") != "onedrive"
        or not section.get("drive_id")
        or not section.get("token")
    ):
        fail("ONEDRIVE_ACCOUNT_NOT_BOUND")

    # Exclude renewable OAuth credentials from the identity.
    # Preserve crypt configuration and underlying drive binding.
    section.pop("token")
    chain[name] = section
    return fingerprint(chain)


def process_start(pid):
    raw = Path("/proc") / str(pid) / "stat"
    return raw.read_text().rsplit(")", 1)[1].split()[19]


@dataclass(frozen=True)
class Binding:
    mount: Path
    mount_id: str
    readonly: bool
    pid: int
    start: str
    config: Path
    account: str
    cache_mode: str
    cache_dir: Path
    binary: str
    binary_identity: tuple

    def check(self):
        observed = discover(self.mount)
        if observed != self:
            fail("MOUNT_OR_ACCOUNT_CHANGED")


def mount_args(args, env, mount):
    try:
        index = args.index("mount")
    except ValueError:
        return None
    if args[index+1:index+3] != [REMOTE, str(mount)]:
        return None
    # No alternate filters/backend credentials/config overrides in a direct
    # process. Reject them rather than guessing how to replay them.
    prefixes = ("--onedrive-", "--crypt-", "--alias-", "--filter", "--include",
                "--exclude", "--files-from", "--config-pass", "--password-command",
                "--header", "--proxy")
    if any(arg.startswith(prefixes) for arg in args[1:]):
        fail("MOUNT_OVERRIDES_REQUIRE_REVIEW")
    allowed_env = {"RCLONE_CONFIG", "RCLONE_CACHE_DIR", "RCLONE_VFS_CACHE_MODE"}
    if any(key.startswith("RCLONE_") and key not in allowed_env for key in env):
        fail("MOUNT_ENV_OVERRIDES_REQUIRE_REVIEW")
    # The actual process must name the config, not an unrelated default.
    path = flag(args, "--config") or env.get("RCLONE_CONFIG")
    if not path:
        fail("MOUNT_CONFIG_NOT_EXPLICIT")
    cache = flag(args, "--cache-dir") or env.get("RCLONE_CACHE_DIR")
    if not cache:
        cache = str(Path(env.get("XDG_CACHE_HOME") or str(Path(env.get("HOME", str(Path.home()))) / ".cache")) / "rclone")
    mode = flag(args, "--vfs-cache-mode") or env.get("RCLONE_VFS_CACHE_MODE") or "off"
    if mode not in {"off", "minimal", "writes", "full"}:
        fail("MOUNT_CACHE_MODE_UNKNOWN")
    return Path(path), mode, Path(cache)


def discover(mount=MOUNT):
    mount = canonical_root(mount)
    mid, readonly = mount_entry(mount)
    found = []
    for proc in Path("/proc").iterdir():
        if not proc.name.isdecimal():
            continue
        # First identify the exact mount command, then verify its executable
        # and environment. An inaccessible or untrusted matching command is
        # a failure, never silently replaced by the other rclone installation.
        try:
            if proc.stat().st_uid != os.geteuid():
                continue
            args = (proc / "cmdline").read_bytes().decode(errors="surrogateescape").rstrip("\0").split("\0")
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
        if not any(args[i:i+3] == ["mount", REMOTE, str(mount)] for i in range(len(args)-2)):
            continue
        found.append(proc)
    if not found:
        fail("MOUNT_PROCESS_NOT_FOUND")
    if len(found) != 1:
        fail("MOUNT_PROCESS_NOT_UNIQUE")
    proc = found[0]
    try:
        start = process_start(proc.name)
        binary, stamp = rb.running(proc)
        args = (proc / "cmdline").read_bytes().decode(errors="surrogateescape").rstrip("\0").split("\0")
        env = parse_env((proc / "environ").read_bytes())
        spec = mount_args(args, env, mount)
        if spec is None:
            fail("MOUNT_PROCESS_CHANGED")
        path, mode, cache = spec
        if readonly and not any(arg in ("--read-only", "--read-only=true") for arg in args):
            fail("RCLONE_READ_ONLY_FLAG_REQUIRED")
        account = private_config(path)
        if (process_start(proc.name) != start or rb.running(proc) != (binary, stamp)
                or proc.stat().st_uid != os.geteuid() or mount_entry(mount) != (mid, readonly)):
            fail("MOUNT_PROCESS_CHANGED")
        return Binding(mount, mid, readonly, int(proc.name), start, path, account, mode, cache,
                       binary, stamp)
    except PermissionError:
        fail("MOUNT_PROCESS_ACCESS_DENIED")
    except (FileNotFoundError, ProcessLookupError):
        fail("MOUNT_PROCESS_CHANGED")


def cache_observation(binding):
    # Observational only: queued changes on disk may appear after the scan.
    if binding.cache_mode == "off":
        return "OFF_NO_DISK_CACHE", None
    directory = binding.cache_dir / "vfsMeta"
    if not directory.is_dir() or directory.is_symlink():
        return "UNVERIFIED", None
    count, dirty = 0, 0
    try:
        for directory, dirs, files in os.walk(directory, followlinks=False,
                                               onerror=lambda e: (_ for _ in ()).throw(e)):
            for name in dirs + files:
                if (Path(directory) / name).is_symlink():
                    return "UNVERIFIED", None
            for name in files:
                path = Path(directory) / name
                if not stat.S_ISREG(path.lstat().st_mode) or path.stat().st_size > 1024**2:
                    return "UNVERIFIED", None
                count += 1
                if count > nav.MAX_ENTRIES * 2:
                    return "UNVERIFIED", None
                value = json.loads(path.read_bytes()).get("Dirty")
                if type(value) is not bool:
                    return "UNVERIFIED", None
                dirty += int(value)
    except (OSError, ValueError, TypeError):
        return "UNVERIFIED", None
    return ("DIRTY" if dirty else "NO_DIRTY_METADATA_OBSERVED"), dirty


class DirectRead(Rclone):
    """Bound direct reader; inherited write methods are explicitly disabled."""
    def __init__(self, binding):
        super().__init__(REMOTE, binding.config, binding.binary)
        self.binding = binding

    def verify_binding(self, mount):
        fail("PRODUCTION_IMPORT_DISABLED")

    def args(self, command, *args):
        return super().args(command, *args) + ["--tpslimit", "4", "--tpslimit-burst", "4"]

    def command(self, command, *args):
        self.binding.check()
        # Do not let the calling shell inject a new account through RCLONE_*.
        env = {"PATH": "/usr/bin:/bin", "HOME": str(Path.home()), "LC_ALL": "C", "TZ": "UTC"}
        result = subprocess.run(self.args(command, *args), stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, env=env, timeout=600, pass_fds=lease_fds())
        if len(result.stdout) > MAX_JSON or result.returncode:
            raise OSError("DIRECT_" + command.upper() + "_FAILED")
        self.binding.check()
        return result.stdout

    def run(self, command, *args):
        if command not in {"lsjson", "about"}:
            fail("DIRECT_READ_ONLY")
        return self.command(command, *args)

    @contextmanager
    def plaintext(self, relative):
        relative_path(relative)
        if (relative.split("/")[0] not in {"roms", "bios"}
                or any(part.startswith(".") or part.casefold() in nav.REDACTED_DIRS
                       for part in relative.split("/"))):
            fail("PAYLOAD_PATH_DENIED")
        self.binding.check()
        env = {"PATH": "/usr/bin:/bin", "HOME": str(Path.home()), "LC_ALL": "C", "TZ": "UTC"}
        child = subprocess.Popen(self.args("cat", self.path(relative)),
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, pass_fds=lease_fds())
        try:
            yield child.stdout
            if child.wait(timeout=90):
                raise OSError("DIRECT_CAT_FAILED")
            self.binding.check()
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
            child.stdout.close()

    def digest(self, relative):
        fail("PAYLOAD_READ_NOT_AUTHORIZED")

    def upload(self, *args):
        fail("PRODUCTION_IMPORT_DISABLED")

    def promote(self, *args):
        fail("PRODUCTION_IMPORT_DISABLED")


def visible(path, size):
    try:
        relative_path(path)
    except ValueError:
        return False
    return (size > 0 and not any(p.startswith(".") or p.casefold() in nav.REDACTED_DIRS
                                for p in path.split("/")))


def direct_inventory(remote):
    result, seen = {}, set()
    for root in sorted(nav.ROOTS):
        entries = json.loads(remote.run("lsjson", remote.path(root), "-R", "--files-only",
                                        "--no-mimetype", "--no-modtime", "--max-depth", "24"))
        if not isinstance(entries, list):
            fail("REMOTE_LIST_INVALID")
        for entry in entries:
            if (not isinstance(entry, dict) or type(entry.get("Size")) is not int
                    or entry.get("IsDir") is not False or not isinstance(entry.get("Path"), str)):
                fail("REMOTE_LIST_INVALID")
            path = root + "/" + entry["Path"]
            size = entry["Size"]
            if not visible(path, size):
                continue
            if path.casefold() in seen:
                fail("REMOTE_CASE_COLLISION")
            seen.add(path.casefold())
            result[path] = size
            if len(result) > nav.MAX_ENTRIES * 2:
                fail("REMOTE_LIST_BUDGET")
    return result


def mount_inventory(binding):
    result = {}
    binding.check()
    for path in nav.walk_slot(binding.mount):
        info = (binding.mount / path).lstat()
        if not stat.S_ISREG(info.st_mode):
            fail("MOUNT_ENTRY_CHANGED")
        if visible(path, info.st_size):
            result[path] = info.st_size
    binding.check()
    return result


def compare(binding, remote):
    local1 = mount_inventory(binding)
    actual = direct_inventory(remote)
    local2 = mount_inventory(binding)
    if local1 != local2:
        fail("MOUNT_INVENTORY_CHANGED")
    return dict(mount_files=len(local2), direct_files=len(actual),
                mount_only=len(local2.keys()-actual.keys()),
                direct_only=len(actual.keys()-local2.keys()),
                size_mismatches=sum(local2[k] != actual[k] for k in local2.keys() & actual.keys()))


def preflight(binding):
    remote = DirectRead(binding)
    counts = compare(binding, remote)
    cache, dirty = cache_observation(binding)
    binding.check()
    consistent = not any(counts[key] for key in ("mount_only", "direct_only", "size_mismatches"))
    return {"role": "UBUNTU_PRODUCER", "remote": REMOTE, "backend": "onedrive",
            "mount": "RO" if binding.readonly else "RW", "cache_mode": binding.cache_mode,
            "cache_observation": cache, "dirty_metadata": dirty, "inventory": counts,
            "inventory_match": consistent, "single_writer_enforced": False,
            "production_import": False, "publication": False}


def probe_prefix(job):
    if not isinstance(job, str) or not JOB.fullmatch(job):
        fail("PROBE_ID_INVALID")
    return ".masqelec-qualification-" + job


def payload(job, other=False):
    return hashlib.shake_256((job + ("-collision" if other else "-original")).encode()).digest(1024 * 1024)


def expected(job, other=False):
    data = payload(job, other)
    return len(data), hashlib.sha256(data).hexdigest()


class Probe:
    """A narrowly scoped write capability: only synthetic data and one namespace."""

    def __init__(self, remote, job):
        self.remote, self.job, self.prefix = remote, job, probe_prefix(job)

    def path(self, name):
        if name not in PROBE_NAMES:
            fail("PROBE_PATH_INVALID")
        return self.prefix + "/" + name

    def namespace(self):
        # Resolve the synthetic namespace directly, no FUSE cache.
        root = json.loads(self.remote.run("lsjson", self.remote.path(), "--max-depth", "1",
                                          "--no-mimetype", "--no-modtime"))
        hits = [entry for entry in root if entry["Name"].casefold() == self.prefix.casefold()]
        if not hits:
            return None
        if len(hits) != 1 or hits[0]["Name"] != self.prefix or not hits[0]["IsDir"]:
            fail("PROBE_NAMESPACE_CONFLICT")
        return True

    def listed(self):
        if self.namespace() is None:
            return set()
        entries = json.loads(self.remote.run("lsjson", self.remote.path(self.prefix),
                                             "--max-depth", "1", "--no-mimetype", "--no-modtime"))
        names = set()
        for item in entries:
            if item["IsDir"] or item["Name"] not in PROBE_NAMES or item["Name"] in names:
                fail("PROBE_NAMESPACE_NOT_EXCLUSIVE")
            names.add(item["Name"])
        return names

    def digest(self, name):
        raw = self.remote.command("cat", self.remote.path(self.path(name)),
                                  "--count", str(1024*1024+1))
        return len(raw), hashlib.sha256(raw).hexdigest()

    def upload(self, name, local, other=False):
        if name not in ("stage.partial", "collision.partial"):
            fail("PROBE_UPLOAD_PATH_INVALID")
        want = expected(self.job, other)
        if name not in self.listed():
            with tempfile.NamedTemporaryFile(dir=local) as temp:
                temp.write(payload(self.job, other))
                temp.flush()
                os.fsync(temp.fileno())
                self.remote.command("copyto", temp.name, self.remote.path(self.path(name)),
                                    "--ignore-existing", "--immutable")
        if name not in self.listed() or self.digest(name) != want:
            fail("PROBE_STAGE_INTEGRITY")

    def verify_copy_collision(self, local):
        if self.digest("stage.partial") != expected(self.job):
            fail("PROBE_STAGED_OBJECT_CHANGED")
        with tempfile.NamedTemporaryFile(dir=local) as temp:
            temp.write(payload(self.job, True))
            temp.flush()
            os.fsync(temp.fileno())
            self.remote.command("copyto", temp.name, self.remote.path(self.path("stage.partial")),
                                "--ignore-existing", "--immutable")
        if self.digest("stage.partial") != expected(self.job):
            fail("PROBE_COPY_NO_REPLACE_FAILED")

    def move(self, name):
        if name not in ("stage.partial", "collision.partial"):
            fail("PROBE_MOVE_PATH_INVALID")
        self.remote.command("moveto", self.remote.path(self.path(name)),
                            self.remote.path(self.path("final.bin")),
                            "--ignore-existing", "--immutable")

    def cleanup(self):
        # Only known exact synthetic payloads; never purge a directory.
        names = self.listed()
        for name in sorted(names):
            if self.digest(name) != expected(self.job, name == "collision.partial"):
                fail("PROBE_CLEANUP_UNVERIFIED")
        for name in sorted(names):
            self.remote.command("deletefile", self.remote.path(self.path(name)))
        if self.listed():
            fail("PROBE_CLEANUP_INCOMPLETE")
        # No recursion; rmdir only accepts an empty directory.
        self.remote.command("rmdir", self.remote.path(self.prefix))
        if self.namespace() is not None:
            fail("PROBE_CLEANUP_INCOMPLETE")


def probe_prepare(binding, job, state, *, authorized=False):
    if not authorized:
        fail("SYNTHETIC_PROBE_NOT_AUTHORIZED")
    probe_prefix(job)
    directory = private_dir(state / job)
    probe = Probe(DirectRead(binding), job)
    receipt = directory / "receipt.json"
    if receipt.exists():
        fail("PROBE_ALREADY_STARTED_USE_RESUME")
    if probe.namespace() is not None:
        fail("PROBE_NAMESPACE_ALREADY_EXISTS")
    record(directory, {"schema": 1, "id": job, "account": binding.account, "status": "PREPARING"})
    probe.upload("stage.partial", directory)
    probe.verify_copy_collision(directory)
    record(directory, {"schema": 1, "id": job, "account": binding.account, "status": "STAGED"})
    return "STAGED"


def probe_resume(binding, job, state, *, authorized=False):
    if not authorized:
        fail("SYNTHETIC_PROBE_NOT_AUTHORIZED")
    probe_prefix(job)
    directory = private_dir(state / job)
    receipt_path = directory / "receipt.json"
    if receipt_path.is_symlink() or not receipt_path.is_file():
        fail("PROBE_RECEIPT_ABSENT")
    receipt = json.loads(receipt_path.read_bytes())
    if (receipt.get("schema") != 1 or receipt.get("id") != job
            or receipt.get("account") != binding.account
            or receipt.get("status") not in {"PREPARING", "STAGED", "PROMOTING",
                                             "COLLISION_CHECK", "CLEANING", "PASS"}):
        fail("PROBE_RECEIPT_NOT_BOUND")
    probe = Probe(DirectRead(binding), job)
    names = probe.listed()
    if receipt.get("status") == "PASS":
        if probe.namespace() is not None:
            fail("PROBE_NAMESPACE_REAPPEARED")
        return "PASS"
    def mark(status):
        record(directory, {"schema": 1, "id": job, "account": binding.account, "status": status})
    # If interrupted while cleaning, finish only verified known objects.
    if receipt.get("status") == "CLEANING":
        if probe.namespace() is not None:
            probe.cleanup()
        mark("PASS")
        return "PASS"
    if "final.bin" not in names:
        if "stage.partial" not in names:
            if receipt.get("status") != "PREPARING":
                fail("PROBE_STAGED_OBJECT_LOST")
            probe.upload("stage.partial", directory)
        probe.verify_copy_collision(directory)
        mark("PROMOTING")
        probe.move("stage.partial")
    if "final.bin" not in probe.listed() or probe.digest("final.bin") != expected(job):
        fail("PROBE_FINAL_INTEGRITY")
    if "stage.partial" in probe.listed():
        fail("PROBE_PROMOTION_NOT_COMPLETED")
    mark("COLLISION_CHECK")
    probe.upload("collision.partial", directory, other=True)
    # With rclone --ignore-existing this single-file move returns success
    # without replacing final or deleting collision.partial. Direct hashes
    # certify the exact outcome; exit status alone is not evidence.
    probe.move("collision.partial")
    if (probe.listed() != {"final.bin", "collision.partial"}
            or probe.digest("final.bin") != expected(job)
            or probe.digest("collision.partial") != expected(job, True)):
        fail("PROBE_NO_REPLACE_FAILED")
    mark("CLEANING")
    probe.cleanup()
    mark("PASS")
    return "PASS"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("preflight", "probe-prepare", "probe-resume"))
    parser.add_argument("--job")
    parser.add_argument("--authorize-synthetic-probe", action="store_true")
    args = parser.parse_args()
    try:
        if args.action == "preflight":
            if args.job or args.authorize_synthetic_probe:
                fail("PREFLIGHT_READ_ONLY")
            result = preflight(discover())
            print(json.dumps(result, indent=2))
            if not result["inventory_match"]:
                fail("INVENTORY_MISMATCH")
            print("R26N17E_PREFLIGHT=PASS")
        else:
            if not args.authorize_synthetic_probe:
                fail("SYNTHETIC_PROBE_NOT_AUTHORIZED")
            job = args.job
            probe_prefix(job)
            binding = discover()
            # Fixed state root, shared exclusive lease. The probe never uses
            # the real import namespace, nor is it an import authorisation.
            if not STATE.parent.is_dir():
                fail("PRODUCER_STATE_MISSING")
            private_dir(STATE)
            with lock(STATE):
                if args.action == "probe-prepare":
                    result = preflight(binding)
                    if not result["inventory_match"] or result["cache_observation"] == "DIRTY":
                        fail("PROBE_PREFLIGHT_BLOCKED")
                    status = probe_prepare(binding, job, STATE, authorized=True)
                else:
                    status = probe_resume(binding, job, STATE, authorized=True)
            print("PROBE_JOB=" + job)
            print("PROBE_STATUS=" + status)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, configparser.Error,
            subprocess.SubprocessError) as exc:
        # Never print config data, tokens, subprocess stderr or arbitrary paths.
        reason = str(exc)
        if not re.fullmatch(r"[A-Z0-9_]{3,100}", reason):
            reason = type(exc).__name__
        print("BLOCKED=" + reason)
        raise SystemExit(2) from None
    finally:
        print("PRODUCTION_IMPORT=NO; PUBLICATION=NO; MASTER_MODIFIED=NO")


if __name__ == "__main__":
    main()
