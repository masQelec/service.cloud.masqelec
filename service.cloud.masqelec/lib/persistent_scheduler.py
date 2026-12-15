"""Private maintenance schedule. Gaming admission remains with quiesce v1."""
from contextlib import contextmanager
from dataclasses import dataclass
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import stat
import threading
import time

from .rclone_two_mount_journal import _private_dir, _replace_private


def fingerprint(*values):
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def number(value):
    return type(value) in (int, float) and 0 <= value < math.inf


@dataclass(frozen=True)
class Deferred:
    reason: str


class StateError(RuntimeError):
    """The schedule could not safely read or record state."""


class Busy(RuntimeError):
    """Another routine job owns dispatch."""


class Schedule:
    def __init__(self, path, boot_id, process, version, *, clock=time.monotonic,
                 wall=time.time, report=lambda: None, owner="kodi"):
        self.path = Path(path) if path is not None else None
        self._memory = {"schema": 1}
        self._locks = {name: threading.Lock() for name in ("dispatch.lock", "state.lock")}
        self.boot = boot_id
        self.version = version
        self.clock = clock
        self.wall = wall
        self.report = report
        if self.path is not None:
            self.path.mkdir(mode=0o700, exist_ok=True)
            _private_dir(self.path)
        with self.edit() as state:
            if owner is None:
                self.start = "frontend_attached"
                return
            previous = state.get("owner", {})
            if previous.get("boot") != boot_id:
                self.start = "boot"
            elif previous.get("version") != version:
                self.start = "update"
            elif previous.get("process") != process:
                self.start = "kodi_restart" if owner == "kodi" else "daemon_restart"
            else:
                self.start = "addon_restart"
            state["owner"] = {"boot": boot_id, "process": process, "version": version, "kind": owner}

    @contextmanager
    def lock(self, name, *, wait=False):
        if self.path is None:
            lock = self._locks[name]
            if not lock.acquire(blocking=wait):
                raise Busy
            try:
                yield
            finally:
                lock.release()
            return
        try:
            fd = os.open(self.path / name, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        except OSError as error:
            raise StateError from error
        try:
            try:
                self.check_file(fd)
                fcntl.flock(fd, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
            except BlockingIOError as error:
                raise Busy from error
            except (OSError, ValueError) as error:
                raise StateError from error
            yield
        finally:
            os.close(fd)

    @staticmethod
    def check_file(fd):
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
            raise ValueError("Unsafe scheduler file")

    def read(self):
        fd = os.open(self.path / "state.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            self.check_file(fd)
            raw = os.read(fd, 262145)
        finally:
            os.close(fd)
        try:
            state = json.loads(raw)
            if not isinstance(state, dict) or len(raw) > 262144:
                raise ValueError
        except ValueError:
            self.report()
            return {"schema": 1}
        if "schema" in state and state["schema"] != 1:
            raise OSError("Unrecognized scheduler schema")
        if state.get("schema") != 1 or any(
            not isinstance(state.get(k, {}), dict) for k in ("owner", "tasks", "checkpoints")
        ):
            self.report()
            return {"schema": 1}
        return state

    @contextmanager
    def edit(self):
        # The dispatch lock spans one routine job. State edits themselves are short.
        with self.lock("state.lock", wait=True):
            try:
                state = self.read() if self.path is not None else self._memory
            except FileNotFoundError:
                state = {"schema": 1}
            except (OSError, ValueError) as error:
                raise StateError from error
            before = json.dumps(state, sort_keys=True)
            yield state
            after = json.dumps(state, sort_keys=True)
            if self.path is not None and after != before:
                try:
                    _replace_private(self.path / "state.json", (after + "\n").encode())
                except OSError as error:
                    raise StateError from error

    def elapsed(self, record, *, across_boot=False):
        if record.get("boot") == self.boot:
            current, previous = self.clock(), record.get("mono")
        elif across_boot:
            current, previous = self.wall(), record.get("wall")
        else:
            return None
        if number(previous) and number(current) and current >= previous:
            return current - previous
        return None

    def stamp(self):
        return {"boot": self.boot, "mono": self.clock(), "wall": self.wall()}

    def run(self, name, interval, config, action, *, once_per_boot=False,
            cooldown=10, initial_delay=0, retry_min=30, pending_only=False, independent=False):
        """Return SUCCESS, PENDING, NOT_DUE or BUSY; only True certifies success."""
        try:
            dispatch = name + ".dispatch.lock" if independent else "dispatch.lock"
            with self.lock(dispatch):
                with self.edit() as state:
                    tasks = state.setdefault("tasks", {})
                    previous = tasks.get(name)
                    previous = previous if isinstance(previous, dict) else {}
                    if (pending_only and previous.get("status") == "success"
                            and previous.get("boot") == self.boot):
                        return "NOT_DUE"
                    key = fingerprint(self.version, config)
                    if previous.get("config") == key:
                        elapsed = self.elapsed(previous, across_boot=not once_per_boot)
                        if (elapsed is not None and previous.get("status") == "success"
                                and previous.get("last_success") == {k: previous.get(k) for k in ("boot", "mono", "wall")}):
                            if (once_per_boot and interval == 0) or elapsed < interval:
                                return "NOT_DUE"
                        delay = previous.get("delay")
                        if (previous.get("status") == "pending"
                                and (previous.get("boot") == self.boot or previous.get("reason") == "initial_interval")
                                and elapsed is not None and number(delay) and elapsed < delay):
                            return "NOT_DUE" if previous.get("reason") == "initial_interval" else "PENDING"
                    pace = state.get("pace")
                    since = self.elapsed(pace) if isinstance(pace, dict) else None
                    if since is not None and since < cooldown:
                        return "BUSY"
                    if previous.get("config") != key and initial_delay > 0:
                        stamp = self.stamp()
                        tasks[name] = dict(stamp, config=key, status="pending", reason="initial_interval",
                                           delay=initial_delay, next=stamp["mono"] + initial_delay,
                                           last_success=previous.get("last_success"))
                        return "NOT_DUE"
                    failures = previous.get("failures", 0) if previous.get("config") == key else 0
                    failures = failures if type(failures) is int and 0 <= failures <= 6 else 0
                    last_success = previous.get("last_success")
                    tasks[name] = dict(self.stamp(), config=key, status="running",
                                       failures=failures, last_success=last_success)
                success = False
                reason = "unconfirmed"
                try:
                    result = action()
                    success = result is True
                    if isinstance(result, Deferred):
                        reason = result.reason
                except BaseException:
                    reason = "interrupted"
                    raise
                finally:
                    with self.edit() as state:
                        stamp = self.stamp()
                        if cooldown > 0:
                            state["pace"] = stamp
                        record = dict(stamp, config=key, status="success" if success else "pending",
                                      last_success=stamp if success else last_success)
                        if success:
                            record["next"] = stamp["mono"] + interval if interval > 0 else None
                        else:
                            failures = min(failures + 1, 6)
                            delay = min(900, retry_min * 2 ** (failures - 1))
                            record.update(reason=reason, failures=failures, delay=delay,
                                          next=stamp["mono"] + delay)
                        state.setdefault("tasks", {})[name] = record
                return "SUCCESS" if success else "PENDING"
        except Busy:
            return "BUSY"

    def checkpoint(self, name, value=None, *, independent=False):
        with self.edit() as state:
            records = state.setdefault("checkpoints", {})
            old = records.get(name)
            old = old if isinstance(old, dict) else {}
            if value is not None and (old.get("value") != value or old.get("boot") != self.boot
                                      or old.get("version") != self.version):
                records[name] = dict(self.stamp(), version=self.version, value=value)
            if independent or (old.get("version") == self.version and old.get("boot") == self.boot):
                return old
            return {}
