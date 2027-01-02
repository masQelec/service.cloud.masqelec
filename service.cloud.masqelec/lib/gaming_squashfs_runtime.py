"""Opt-in native SquashFS transport in the existing mixed reservation/unit.

The sole content cache remains slot3 rclone VFS. No IPC-supplied path,
mount, hash, rate or activity claim is accepted.
"""
import os
import json
from datetime import datetime, timezone
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import time
import fcntl

from . import gaming, gaming_native_protocol as protocol, quiesce as q
from . import gaming_squashfs_session as session, gaming_squashfs_volume as volumes
from . import gaming_squashfs_manifest as sq, gaming_squashfs_adaptive as adaptive
from . import gaming_squashfs_verity as dv, native_port_manifest as native
from . import gaming_runtime_evidence as evidence, gaming_runtime_observations as observations
from . import gaming_port_calibration_platform as platform
from . import gaming_squashfs_cache_policy as cache_policy
from .rclone_two_mount_journal import _private_dir, _sync

PILOT = "native-squashfs-pilot-v1"
DIRECTORY = "native-squashfs-pilot-v1"
AUTHORIZATION = "authorization-v1"
AUTH_FIELDS = platform.PIN_FIELDS
CACHE = "native-squashfs-vfs"
BUDGET = 6 * 1024**3
FLOOR = 4 * 1024**3
PREPARE_TIMEOUT = 600
RECLAIM_SECONDS = 12
TOOLS = ("dmsetup", "losetup", "mount", "umount", "modprobe")


def failure(error):
    code = str(error)
    return code if code in {
        "USB_REQUIRED", "SQUASHFS_MEDIA_BUSY", "SQUASHFS_VFS_PROFILE", "SQUASHFS_CACHE_SETTINGS", "SQUASHFS_CACHE_POLICY",
        "SQUASHFS_DESCRIPTOR_PIN", "SQUASHFS_PILOT", "SQUASHFS_GENERATION",
        "SQUASHFS_RECOVERY_REQUIRED", "SQUASHFS_START_FAILED",
        "SQUASHFS_CANCELLED", "PREPARATION_CANCELLED", "SQUASHFS_SPACE_LOW",
        "SQUASHFS_REMOTE_CHANGED", "MOUNT_CHANGED", "OFFLINE",
    } else "SQUASHFS_PREPARATION_FAILED"


def runtime_fault_detail(error):
    """Bounded diagnostic, never an exception message containing paths/credentials."""
    code = str(error)
    if code in frozenset((
        "NATIVE_RESERVATION_UNVERIFIED", "BOOT_MISMATCH", "NAVIGATION_CHANGED",
        "NATIVE_SELECTION_UNVERIFIED", "SQUASHFS_PILOT", "MOUNT_CHANGED", "OFFLINE",
        "SQUASHFS_REMOTE_CHANGED", "SQUASHFS_SPACE_LOW", "SQUASHFS_SHORT_READ",
        "SQUASHFS_DM_CHANGED", "SQUASHFS_DM_STATUS", "SQUASHFS_RANGE",
    )):
        return code
    if isinstance(error, subprocess.TimeoutExpired):
        return "SUBPROCESS_TIMEOUT"
    if isinstance(error, subprocess.SubprocessError):
        return "SUBPROCESS_FAILED"
    if isinstance(error, OSError):
        return "IO_ERROR"
    if isinstance(error, (KeyError, TypeError)):
        return "STATE_INVALID"
    return "UNKNOWN_RUNTIME_FAULT"


def verified_game_exit(owner, state, *, revoked=False, trace_identity=None):
    """Negative game proof for this exact reservation, never a read permit.

    The native owner revokes reads before stopping the projection. A worker
    can see that revocation before SIGTERM; only a stable matching RUNNING
    journal and a fresh EXITED proof allow normal shutdown classification.
    """
    from . import gaming_native_runtime as runtime, gaming_mixed as mixed
    try:
        current = q.read_state(owner.root, mixed.GAME)
        if not (runtime.same(current, state) and current["boot"] == owner.boot
                and current["state"] == "RUNNING"
                and current["squashfs_digest"] == state["squashfs_digest"]
                and current["receipt"] == state["receipt"]
                and owner.clock() < current["expires_at"]
                and (not revoked or current.get("native_revoked") is True)):
            return False
        invocation = current["invocation"]
        attachment = current["native_attachment"]
        if not (isinstance(invocation, str) and len(invocation) == 32
                and invocation != "0"*32 and all(c in "0123456789abcdef" for c in invocation)):
            return False
        if trace_identity is not None and (
                attachment["pid"], attachment["start"], invocation) != tuple(trace_identity[1:]):
            return False
        observed = owner.probe()
        return (observed[0] == "EXITED" and observed[1] in ("", invocation)
                and q.read_state(owner.root, mixed.GAME) == current)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError):
        return False


def running_checkpoint(guard, lease_guard, sample):
    """Only sample after both live fences; also called during scheduler pauses."""
    guard()
    lease_guard()
    sample()


def limits():
    from . import gaming_navigation as nav
    policy = cache_policy.read(nav.PROFILE) if nav.PROFILE.is_dir() else cache_policy.LEGACY
    return {"integrity": ["DM_VERITY"], "readonly": True, "cache_bytes": policy["budget"],
            "reserve_bytes": policy["floor"], "prepare_timeout_seconds": PREPARE_TIMEOUT,
            "status_poll_ms": 1000, "progressive": True}


def marker(root, boot):
    row = q.read_state(root, PILOT)
    if row is None or row.get("boot") != boot:
        return None
    platform.authorization_target(row, boot=True, expected=platform.require_target())
    return row


def platform_ready():
    from . import gaming_editorial
    return (os.geteuid() == 0 and platform.target() in platform.EXISTING_RUNTIME_TARGETS
            and gaming_editorial.role() in ("MASTER", "CLIENT")
            and all(shutil.which(x) for x in TOOLS)
            and "squashfs" in Path("/proc/filesystems").read_text().split())


def enabled(boot):
    return platform_ready() and marker(q.ROOT, boot) is not None


def persistent_row(profile, boot):
    base = profile/DIRECTORY
    if not os.path.lexists(base/AUTHORIZATION):
        return None
    _private_dir(base)
    row = q.read_state(base, AUTHORIZATION)
    platform.authorization_target(row, expected=platform.require_target())
    return dict(row, boot=boot)


def request_for(state):
    return {"version": protocol.VERSION, "operation": "prepare",
            "extensions": list(protocol.SQUASH_EXTENSIONS),
            **{k: state[k] for k in protocol.IDENTITY}}


def bind(owner, request, selected):
    from . import gaming_navigation as nav
    row = marker(owner.root, owner.boot)
    native.require(row is not None, "SQUASHFS_PILOT")
    _private_dir(owner.profile / DIRECTORY)
    from .gaming_native_fuse import checked
    raw = checked(owner.profile / DIRECTORY / "descriptor.json",
                  row["descriptor_sha256"], native.LIMIT)
    pin = {k: row[k] for k in ("generation", "manifest_digest", "descriptor_sha256")}
    return session.bind(request, selected, raw, nav.navigation_key(), target=platform.runtime_target(), pin=pin)


def token(rid):
    native.require(gaming.uuid_text(rid), "SQUASHFS_RESERVATION")
    return rid.replace("-", "")


def work(rid):
    return Path("/run/masqelec-j4-" + token(rid))


def progress_name(rid):
    return "squashfs-progress-" + rid


def progress(root, state):
    row = q.read_state(root, progress_name(state["reservation"]))
    if row is None:
        return {"phase": "VALIDATING", "bytes_verified": 0, "bytes_total": state.get("squashfs_size"),
                "bytes_required": None, "background_rate": 0}
    native.require(row["reservation"] == state["reservation"] and row["boot"] == state["boot"]
                   and row["descriptor"] == state.get("squashfs_digest"),
                   "SQUASHFS_PROGRESS")
    return row["progress"]


class Progress:
    def __init__(self, owner, state, total, required, clock=time.monotonic):
        self.owner, self.state, self.clock = owner, state, clock
        self.last = float("-inf")
        self.persisted = None
        self.value = {"phase": "PRELOADING", "bytes_verified": 0, "bytes_total": total,
                      "bytes_required": required, "background_rate": 0}

    def publish(self, *, force=False, **changes):
        self.value.update(changes)
        now = self.clock()
        if force or (self.value != self.persisted and now-self.last >= .5):
            q.write_state(self.owner.root, progress_name(self.state["reservation"]),
                          {"boot": self.state["boot"], "reservation": self.state["reservation"],
                           "descriptor": self.state["squashfs_digest"], "progress": dict(self.value)})
            self.last = now
            self.persisted = dict(self.value)


def flag(argv, name):
    """Recognize both rclone option spellings, reject duplicates."""
    values = []
    for i, item in enumerate(argv):
        if item == name and i+1 < len(argv):
            values.append(argv[i+1])
        elif item.startswith(name+"="):
            values.append(item[len(name)+1:])
    native.require(len(values) == 1, "SQUASHFS_VFS_PROFILE")
    return values[0]


def profile_options(cache, config, policy=None):
    """Single definition for the authorized mount arguments and live proof."""
    return {"--cache-dir": str(cache), "--vfs-cache-mode": "full",
            **cache_policy.flags(policy if policy is not None else cache_policy.LEGACY),
            "--vfs-read-chunk-size": str(config["read_chunk_mib"])+"M",
            "--vfs-read-chunk-streams": str(config["read_streams"]),
            "--vfs-read-ahead": str(config["read_ahead_mib"])+"M",
            "--buffer-size": "8M"}


def check_profile(argv, cache, config, policy=None):
    native.require(all(flag(argv, k) == val for k, val in profile_options(cache, config, policy).items()),
                   "SQUASHFS_VFS_PROFILE")


def configured_profile(boot, row, profile, policy=None, *, return_body=False):
    """Authenticate the same generation-bound pilot before slot3 starts."""
    from . import gaming_navigation as nav, gaming_remote_direct as direct
    from . import gaming_native_catalog as nc, gaming_native_tree as tree
    from .gaming_native_fuse import checked
    _private_dir(profile/DIRECTORY)
    _private_dir(profile/CACHE)
    raw = checked(profile/DIRECTORY/"descriptor.json", row["descriptor_sha256"], native.LIMIT)
    doc = direct.document()
    envelope = nc.authenticated_embedded(doc)
    native.require(envelope is not None, "SQUASHFS_DESCRIPTOR_PIN")
    public = nav.navigation_key()
    selected = tree.Selection(envelope, doc["manifest"], public)
    native.require(row["boot"] == boot and row["generation"] == selected.navigation["generation"]
                   and row["manifest_digest"] == selected.digest, "SQUASHFS_DESCRIPTOR_PIN")
    body = sq.authenticate(raw, selected.port, public)
    target = platform.runtime_target()
    platform.authorization_target(row, boot=True, expected=target)
    native.require(body["schema"] == sq.VERITY_SCHEMA,
                   "SQUASHFS_TARGET")
    native.require(body["image"]["bytes"] <= (policy if policy is not None else cache_policy.read(profile))["budget"], "USB_REQUIRED")
    config = platform.profile(body, target)
    return body if return_body else config


def pilot_mount_options(boot):
    """Normal slot3 stays available if the optional pilot cannot be granted.

    Restore only an operator-persisted pin, after local signature and generation
    verification. No service restart or remote content read here.
    """
    from . import gaming_navigation as nav
    import sys
    try:
        policy = cache_policy.read(nav.PROFILE)
        row = marker(q.ROOT, boot)
        if row is not None:
            native.require(enabled(boot), "SQUASHFS_PILOT")
            config = configured_profile(boot, row, nav.PROFILE, policy)
        else:
            if not os.path.lexists(nav.PROFILE/DIRECTORY/AUTHORIZATION):
                return []
            with q._lock("squashfs-policy", fcntl.LOCK_EX, q.ROOT):
                native.require(platform_ready(), "SQUASHFS_PILOT")
                row = persistent_row(nav.PROFILE, boot)
                if row is None:
                    return []
                config = configured_profile(boot, row, nav.PROFILE, policy)
                q.write_state(q.ROOT, PILOT, row)
        return [part for key, value in profile_options(nav.PROFILE/CACHE, config, policy).items()
                for part in (key, value)]
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.SubprocessError):
        print("SQUASHFS_SLOT_PROFILE=BLOCKED", file=sys.stderr, flush=True)
        return []


def slot_profile(owner, cache, config, policy=None):
    from . import gaming_slot3_runtime as slot
    unit = slot.runtime.GAMING_MOUNT
    raw = volumes.run("/usr/bin/systemctl", "show", "-p", "MainPID", "--value", unit)
    pid = int(raw)
    native.require(pid > 1, "SQUASHFS_VFS_PROFILE")
    proc = Path("/proc")/str(pid)
    group = "/system.slice/"+unit
    def snapshot():
        return (proc/"stat").read_text().rsplit(")", 1)[1].split()[19]
    before = snapshot()
    native.require(gaming.pid_in_group(pid, group), "SQUASHFS_VFS_PROFILE")
    argv = (proc/"cmdline").read_bytes().decode().rstrip("\0").split("\0")
    native.require(Path(argv[0]).name == "rclone" and argv[1:4] ==
                   ["mount", slot.CRYPT+":", slot.plan.GAMING_ROOT],
                   "SQUASHFS_VFS_PROFILE")
    check_profile(argv, cache, config, policy)
    native.require(snapshot() == before and gaming.pid_in_group(pid, group) and
                   volumes.run("/usr/bin/systemctl", "show", "-p", "MainPID", "--value", unit) == raw,
                   "SQUASHFS_VFS_PROFILE")
    return pid, before, group


def full_vfs_hint(cache, remote, relative, size, remote_mtime):
    """Read-only scheduling hint, NOT integrity or storage admission proof.

    Match the exact rclone cache name, path, size, fingerprint and full range.
    Unknown metadata (including in-flight writes) keeps the normal scheduler.
    Never open/read the cached payload or count it as dm-verity coverage.
    """
    try:
        relative = Path(relative)
        if relative.is_absolute() or ".." in relative.parts:
            return False
        data = cache/"vfs"/remote/relative
        meta = cache/"vfsMeta"/remote/relative
        if data.resolve(strict=True) != data or meta.resolve(strict=True) != meta:
            return False
        d = data.lstat()
        if (not stat.S_ISREG(d.st_mode) or d.st_uid != os.geteuid()
                or d.st_size != size or d.st_blocks*512 < size):
            return False
        fd = os.open(meta, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            m = os.fstat(stream.fileno())
            if (not stat.S_ISREG(m.st_mode) or m.st_uid != os.geteuid()
                    or m.st_size > 65536):
                return False
            raw = stream.read(65537)
            after = os.fstat(stream.fileno())
        def stamp(value):
            return (value.st_dev, value.st_ino, value.st_size,
                    value.st_mtime_ns, value.st_ctime_ns)
        if (len(raw) > 65536 or stamp(m) != stamp(after)
                or stamp(m) != stamp(meta.lstat()) or stamp(d) != stamp(data.lstat())):
            return False
        row = json.loads(raw)
        # rclone's size/mtime fingerprint, exact format observed on MASTER.
        # Any alternative representation conservatively falls back to reads.
        timestamp = datetime.fromtimestamp(remote_mtime, timezone.utc)
        if timestamp.microsecond:
            return False
        fingerprint = str(size)+","+timestamp.strftime("%Y-%m-%d %H:%M:%S +0000 UTC")
        return (type(row.get("Size")) is int and row["Size"] == size
                and row.get("Dirty") is False and row.get("Fingerprint") == fingerprint
                and row.get("Rs") == [{"Pos": 0, "Size": size}])
    except (OSError, ValueError, TypeError, AttributeError, OverflowError):
        return False


class Activity:
    """Bounded real Kodi/TVH observation; unknown pauses speculative work."""
    def __init__(self, *, clock=time.monotonic):
        self.clock = clock
        self.last = float("-inf")
        self.idle = False
        self.cpu = adaptive.CpuPressure()

    def media_idle(self):
        now = self.clock()
        if now-self.last >= 2:
            self.idle = False
            try:
                from .rclone_two_mount_early_boot_recovery import kodi_process_absent
                from . import tvheadend_activity as tvh
                from .pvr_http import _tvh_api_get_json
                def kodi_idle():
                    result = subprocess.run(
                        ["/usr/bin/systemctl", "show", "--all", "-p", "LoadState",
                         "-p", "ActiveState", "-p", "MainPID", "-p", "Job", "kodi.service"],
                        capture_output=True, text=True, timeout=1, check=True)
                    fields = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
                    return (fields["LoadState"] in ("loaded", "not-found")
                            and fields["ActiveState"] in ("inactive", "failed")
                            and fields["MainPID"] == "0" and fields["Job"] in gaming.NO_JOB
                            and kodi_process_absent() is True)
                self.idle = (kodi_idle()
                             and tvh.check_tvh_activity(lambda path, **kw: _tvh_api_get_json(path, **dict(kw, timeout_s=1))).allowed is True
                             and kodi_idle())
            except Exception:
                self.idle = False
            self.last = self.clock()
        return self.idle

    def observe(self, device, config):
        cpu, wait = self.cpu.sample()
        try:
            # FUSE waiting includes foreground cache misses. Unknown = busy.
            queue = int((Path("/sys/fs/fuse/connections")/device.split(":")[1]/"waiting").read_text())
            busy = queue != 0
        except (OSError, ValueError, IndexError):
            busy = True
        return dict(media_idle=self.media_idle(), foreground_busy=busy,
                    cpu=cpu, iowait=wait, adaptive=config["adaptive"])


def descriptor(owner, state):
    rid = state["reservation"]
    native.require(not owner.projector.faulted(rid), "SQUASHFS_MOUNT_PROOF")
    row = q.read_state(owner.root, "squashfs-ready-"+rid)
    native.require(row is not None and row["descriptor"] == state["squashfs_digest"]
                   and row["reservation"] == rid, "SQUASHFS_MOUNT_PROOF")
    proof = row["proof"]
    root = str(work(rid)/"mount")
    native.require(proof["root"] == root, "SQUASHFS_MOUNT_PROOF")
    info = (Path("/dev/mapper")/work(rid).name).stat()
    number = f"{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}"
    native.require(stat.S_ISBLK(info.st_mode) and volumes.readonly(number)
                   and (Path("/sys/dev/block")/number/"dm/name").read_text().strip() == work(rid).name,
                   "SQUASHFS_MOUNT_PROOF")
    current = session.mount_descriptor(Path("/proc/self/mountinfo").read_text(), root=root,
                                       number=number, mount_id=proof["mount_id"])
    native.require(proof == current, "SQUASHFS_MOUNT_PROOF")
    volumes.verify_status(work(rid).name, state["squashfs_size"])
    return current


def record_for(owner, state):
    from . import gaming_slot3_runtime as slot
    image = str(Path(slot.plan.GAMING_ROOT)/state["squashfs_image"])
    return adaptive.reservation_record(token(state["reservation"]), state["squashfs_digest"],
                                      state["squashfs_size"], cache_policy.pinned(state)["budget"],
                                      max(cache_policy.pinned(state)["floor"], owner.limits["reserve_bytes"])+
                                      state["squashfs_verity"]["tree_bytes"], image)


def serve(owner, state, ready, document):
    from . import gaming_native_runtime as runtime
    rid = state["reservation"]
    request = request_for(state)
    stopping = False
    telemetry = None
    collector = None
    calibration = None
    outcome = "PREPARATION_FAILED"
    def calibration_guard():
        # A safety stop ends diagnostics, not the live game or its mounts.
        if calibration:
            calibration.tick()
            if collector:
                result = collector.result
                if result["discarded_trace_windows"] > result.get("unverified_tail_windows", 0):
                    calibration.abort = calibration.abort or collector.failure_reason or "OTHER"
                if result["sample_limit_reached"] or result["vfs_range_limit_reached"] or calibration.capture.limited:
                    calibration.abort = calibration.abort or "CAPTURE_LIMIT"
                if calibration.abort:
                    collector.close()
                    collector.trace_disabled = True
    def stop(*_):
        nonlocal stopping
        stopping = True
    previous = {sig: signal.signal(sig, stop) for sig in (signal.SIGTERM, signal.SIGINT)}
    def identity_guard():
        runtime.guard(owner, state)
        row = marker(owner.root, owner.boot)
        native.require(row is not None and row["descriptor_sha256"] == state["squashfs_digest"]
                       and row["generation"] == state["generation"]
                       and row["manifest_digest"] == state["native"]["manifest_digest"],
                       "SQUASHFS_PILOT")
    def guard():
        identity_guard()
        native.require(owner.receipts() == state["receipt"], "MOUNT_CHANGED")
        native.require(owner.online(owner.root)["route"] == "AVAILABLE", "OFFLINE")
    try:
        guard()
        selected = runtime.selection(request, document())
        bound = bind(owner, request, selected)
        native.require(native.sha(bound.descriptor) == state["squashfs_digest"], "SQUASHFS_DESCRIPTOR_PIN")
        cache = owner.profile/CACHE
        _private_dir(cache)
        native.require(bound.target == platform.runtime_target(), "SQUASHFS_TARGET")
        config = platform.profile(native.decode(bound.body), bound.target)
        policy = cache_policy.pinned(state)
        slot_identity = slot_profile(owner, cache, config, policy)
        floor = max(policy["floor"], owner.limits["reserve_bytes"])
        activity = Activity()
        native.require(activity.media_idle(), "SQUASHFS_MEDIA_BUSY")
        def reclaim_guard():
            guard()
            native.require(not stopping, "SQUASHFS_CANCELLED")
            native.require(activity.media_idle(), "SQUASHFS_MEDIA_BUSY")
        from . import gaming_slot3_runtime as slot
        with session.admitted(bound, request, Path(slot.plan.GAMING_ROOT), cache, budget=policy["budget"], floor=floor,
                              guard=guard, token=token(rid), reclaim_seconds=RECLAIM_SECONDS,
                              reclaim_guard=reclaim_guard) as admission:
            native.require(admission.receipt[:2] == (state["receipt"][0]["id"], state["receipt"][0]["device"]),
                           "MOUNT_CHANGED")
            native.require(admission.record == record_for(owner, state), "SQUASHFS_RESERVATION_MISMATCH")
            size = admission.body["image"]["bytes"]
            # Capture authenticated selection's live file mtime before opening.
            # Only a scheduling hint: no benefit on a cold/unknown cache.
            remote_mtime = admission.image.stat().st_mtime
            relative = admission.image.relative_to(admission.root)
            def cached():
                return full_vfs_hint(cache, slot.CRYPT, relative, size, remote_mtime)
            warm = cached()
            telemetry = evidence.start(owner, state, admission.body, selected.port, bound.target, warm)
            if telemetry:
                telemetry.event("phase", phase="PRELOADING")
                reference = observations.marker(owner.root, state)
                if os.path.lexists(owner.root/"squashfs-calibration-enable-v1"):
                    try:
                        from . import gaming_port_calibration as calibration_module
                        calibration = calibration_module.start(owner, state, telemetry, reference)
                    except Exception:
                        calibration = None
                if reference is not None:
                    from . import gaming_native_attach as attachment, gaming_mixed as mixed
                    def trace_proof():
                        identity_guard()
                        current = q.read_state(owner.root, gaming.MIXED_GAME)
                        attached = current["native_attachment"]
                        pid, invocation = attachment.systemd_pid()
                        if (current["state"] != "RUNNING" or current["invocation"] != invocation
                                or attached["pid"] != pid or pid == os.getpid()
                                or not gaming.pid_in_group(pid, mixed.GROUP)
                                or attachment.stamp(Path("/proc")/str(pid)) !=
                                    (attached["start"], attached["namespace"])):
                            raise ValueError("EVIDENCE_GAME_IDENTITY")
                        row = q.read_state(Path(admission.record["work"]), volumes.LOOP_RECEIPT)
                        if (row["token"] != admission.record["token"] or row["image"] != str(admission.image)
                                or volumes.loop_number(row["device"], admission.image) != row["number"]):
                            raise ValueError("EVIDENCE_DEVICE_IDENTITY")
                        return row["number"], pid, attached["start"], invocation
                    collector = observations.Collector(telemetry, reference,
                        lambda: observations.cache_ranges(cache, slot.CRYPT, relative, size, remote_mtime),
                        lambda: observations.tcp_snapshot(*slot_identity), trace_proof,
                        raw_sink=calibration.capture.append if calibration else None,
                        tail_proof=lambda identity: verified_game_exit(owner, state, trace_identity=identity))
                    if not (calibration and calibration.abort):
                        collector.tick(force=True)
            first, _ = dv.plan(size, config)
            required = sum(min(sq.BLOCK, size-i*sq.BLOCK) for i in first)
            report = Progress(owner, state, size, required)
            report.publish(force=True)
            tree_source = owner.profile/DIRECTORY/"hash.verity"
            with volumes.volume(admission.body["verity"], admission.root, admission.image,
                                admission.receipt, cache, admission.record, tree_source,
                                floor=floor, cancelled=lambda: stopping) as leased:
                def preload_guard():
                    guard()
                    native.require(activity.media_idle(), "SQUASHFS_MEDIA_BUSY")
                    calibration_guard()
                done, remaining = volumes.preload(leased, size, config, cancelled=lambda: stopping,
                                                 guard=preload_guard,
                                                 progress=lambda n: report.publish(bytes_verified=n),
                                             batch_blocks=2 if warm else 1,
                                             telemetry=telemetry)
                if collector and not (calibration and calibration.abort):
                    collector.tick(force=True)
                if calibration:
                    calibration.tick(force=True)
                    calibration_guard()
                info = os.fstat(leased.fd)
                number = f"{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}"
                proof = session.mount_descriptor(Path("/proc/self/mountinfo").read_text(),
                                                 root=str(leased.mount), number=number,
                                                 mount_id=leased.mount_id)
                # Prove roots exist without reading content or scanning all files.
                for name in ("gamedata", "embedded"):
                    native.require(stat.S_ISDIR((leased.mount/name).lstat().st_mode),
                                   "SQUASHFS_CONTENT_ROOT")
                q.write_state(owner.root, "squashfs-ready-"+rid,
                              {"reservation": rid, "descriptor": state["squashfs_digest"], "proof": proof})
                report.publish(force=True, phase="READY", bytes_verified=done)
                guard()
                ready()
                if telemetry:
                    telemetry.event("phase", phase="READY")
                outcome = "STOPPED"
                # PREPARED/OFFERED do not permit speculative read; RUNNING only.
                # A warm complete VFS range does not require speculative I/O.
                # Monitor the hint every second; invalidation resumes normally.
                # PAUSED is not COMPLETE: only actual verified reads count.
                def sample_running():
                    if collector and not (calibration and calibration.abort):
                        collector.tick(running=True)
                    calibration_guard()
                def full_guard():
                    # The background pause loop invokes this guard, unlike
                    # pacing_guard. Do not lose observations during pressure.
                    running_checkpoint(guard, leased.guard, sample_running)
                last_full = float("-inf")
                def pacing_guard():
                    nonlocal last_full
                    identity_guard()
                    if time.monotonic()-last_full >= .5:
                        full_guard()
                        last_full = time.monotonic()
                try:
                    while not stopping:
                        guard()
                        leased.guard()
                        current = q.read_state(owner.root, gaming.MIXED_GAME)
                        if telemetry:
                            telemetry.change("session_state", state=current["state"])
                        if collector and not (calibration and calibration.abort):
                            collector.tick(running=current["state"] == "RUNNING")
                        calibration_guard()
                        if current["state"] != "RUNNING":
                            time.sleep(.25)
                            continue
                        if remaining and config["background_bytes_s"]:
                            if warm and cached():
                                if telemetry:
                                    telemetry.change("scheduler_state", reason="FULL_VFS_HINT", logical_rate_bytes_s=0)
                                report.publish(phase="PAUSED", background_rate=0)
                                time.sleep(1)
                                continue
                            if warm and telemetry:
                                telemetry.event("cache_hint", full_vfs=False)
                            warm = False
                            base, count = done, 0
                            def on_progress(n):
                                nonlocal count
                                count += 1
                                report.publish(bytes_verified=base+n)
                            observation = {}
                            def observe():
                                result = activity.observe(admission.receipt[1], config)
                                result["space_ok"] = cache_policy.background_space(cache, floor)
                                if telemetry:
                                    observation.update(result)
                                return result
                            def on_state(rate, reason):
                                if telemetry:
                                    telemetry.change("scheduler_state", reason=reason, logical_rate_bytes_s=rate,
                                                     media_idle=observation.get("media_idle"),
                                                     foreground_busy=observation.get("foreground_busy"),
                                                     cpu_pct=observation.get("cpu"),
                                                     iowait_pct=observation.get("iowait"))
                                report.publish(force=True, phase=reason, background_rate=rate)
                            more, complete = adaptive.background(
                                size, remaining,
                                telemetry.reader(leased.read, "BACKGROUND") if telemetry else leased.read,
                                cap=adaptive.background_cap(config),
                                observe=observe,
                                guard=full_guard, pacing_guard=pacing_guard,
                                cancelled=lambda: stopping, progress=on_progress,
                                on_state=on_state)
                            done += more
                            remaining = remaining[count:]
                            report.publish(force=True, bytes_verified=done, background_rate=0,
                                           phase="COMPLETE" if not remaining else "PAUSED")
                        else:
                            if telemetry:
                                telemetry.change("scheduler_state", reason="COMPLETE" if not remaining else "NO_BACKGROUND",
                                                 logical_rate_bytes_s=0)
                            report.publish(phase="COMPLETE" if not remaining else "READY",
                                           background_rate=0)
                            time.sleep(1)
                except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as error:
                    if isinstance(error, runtime.OrderlyRelease):
                        # No reread or guard bypass. Wait for the owner's stop
                        # signal; only it authorizes actual projection teardown.
                        if collector:
                            collector.close()
                        try:
                            print("SQUASHFS_ORDERLY_RELEASE=PASS", flush=True)
                        except (OSError, ValueError):
                            pass
                        while not stopping:
                            time.sleep(.25)
                    else:
                        outcome = "RUNTIME_FAULT"
                        # Fault blocks handoff/status. Do not tear down underneath
                        # an attached game; existing owner must prove game exit.
                        q.write_state(owner.root, "projection-fault-"+rid,
                                      {"reservation": rid, "reason": "SQUASHFS_RUNTIME_FAULT",
                                       "detail": runtime_fault_detail(error)})
                        # Projection cleanup removes the marker; retain the bounded
                        # code in the service journal, not the persisted wire schema.
                        try:
                            print("SQUASHFS_RUNTIME_DETAIL=" + runtime_fault_detail(error),
                                  flush=True)
                        except (OSError, ValueError):
                            pass
                        if collector:
                            collector.close()
                        while not stopping:
                            time.sleep(.25)
                finally:
                    if collector:
                        collector.close()
    except BaseException:
        if outcome != "PREPARATION_FAILED":
            outcome = "SESSION_OR_CLEANUP_FAILED"
        raise
    finally:
        if collector:
            collector.close()
        if telemetry:
            if calibration:
                calibration.tick(force=True)
            telemetry.finish(owner.root, outcome)
            try:
                from . import gaming_runtime_evidence_export as exporter
                result = exporter.export_if_enabled(owner, state, telemetry.report)
                if calibration and result in ("EXPORTED", "EXISTS", "RECOVERED"):
                    calibration_module.finish(owner, state, calibration)
            except Exception:
                # The optional diagnostic outbox must never affect cleanup.
                pass
        for sig, old in previous.items():
            signal.signal(sig, old)


def absent_state(root, state):
    """Prove no residual deterministic mapper/mount/loops or work path."""
    rid = state["reservation"]
    if os.path.lexists(work(rid)) or any(os.path.lexists(root/name) for name in
             ("squashfs-ready-"+rid, progress_name(rid))):
        return False
    if "squashfs_image" not in state:
        return kernel_identity_absent(rid)
    from . import gaming_remote_direct as direct
    owner = direct.Direct(state["boot"])
    record = record_for(owner, state)
    return volumes.absent(record)


def kernel_identity_absent(rid):
    directory = work(rid)
    if os.path.lexists(directory) or os.path.lexists("/dev/mapper/"+directory.name):
        return False
    if any(a[4] == str(directory) or a[4].startswith(str(directory)+"/")
           for a,b in volumes.mount_rows()):
        return False
    for p in Path("/sys/block").glob("dm-*/dm/name"):
        if p.read_text().strip() == directory.name:
            return False
    # Historical absence proof must never mutate kernel devices.
    for p in Path("/sys/block").glob("loop*/loop/backing_file"):
        if p.read_text().rstrip("\n").removesuffix(" (deleted)") == str(directory/"hash.verity"):
            return False
    return True


def historical_clear(owner, rid, stack):
    """Across boot only absence proof; never operate unknown old devices."""
    native.require(kernel_identity_absent(rid), "SQUASHFS_RECOVERY_REQUIRED")
    cache = owner.profile/CACHE
    ledger = cache/".masqelec-reservation"
    if not os.path.lexists(cache):
        return
    _private_dir(cache)
    if not os.path.lexists(ledger):
        return
    _private_dir(ledger)
    stack.enter_context(q._lock("lock", fcntl.LOCK_EX | fcntl.LOCK_NB, ledger))
    old = q.read_state(ledger, adaptive.RECORD)
    if old is not None:
        adaptive.validate_record(old)
        native.require(old["token"] == token(rid) and volumes.absent(old),
                       "SQUASHFS_RECOVERY_REQUIRED")
        (ledger/adaptive.RECORD).unlink()
        _sync(ledger)


def recover(root, state):
    """Only invoked after existing unit stop/game-exit fence. Fail closed."""
    from . import gaming_remote_direct as direct
    owner = direct.Direct(state["boot"])
    rid = state["reservation"]
    if "squashfs_image" not in state:
        native.require(absent_state(root, state), "SQUASHFS_RECOVERY_REQUIRED")
        return
    record = record_for(owner, state)
    cache = owner.profile/CACHE
    ledger = cache/".masqelec-reservation"
    if os.path.lexists(cache):
        _private_dir(cache)
    if os.path.lexists(ledger):
        _private_dir(ledger)
        with q._lock("lock", fcntl.LOCK_EX | fcntl.LOCK_NB, ledger):
            old = q.read_state(ledger, adaptive.RECORD)
            if old is not None:
                native.require(old == record, "SQUASHFS_RECOVERY_REQUIRED")
                recover_volume(record, state["squashfs_verity"])
                native.require(volumes.absent(record), "SQUASHFS_RECOVERY_REQUIRED")
                (ledger/adaptive.RECORD).unlink()
                _sync(ledger)
            else:
                native.require(volumes.absent(record) and not os.path.lexists(work(rid)),
                               "SQUASHFS_RECOVERY_REQUIRED")
    else:
        native.require(volumes.absent(record) and not os.path.lexists(work(rid)), "SQUASHFS_RECOVERY_REQUIRED")
    for name in ("squashfs-ready-"+rid, progress_name(rid)):
        (root/name).unlink(missing_ok=True)
    native.require(absent_state(root, state), "SQUASHFS_RECOVERY_REQUIRED")


def recover_volume(record, verity):
    """Exact table and path proof; never force close/detach or lazy unmount."""
    adaptive.validate_record(record)
    directory = Path(record["work"])
    tree = directory/"hash.verity"
    mount = directory/"mount"
    mapper = Path("/dev/mapper")/record["mapper"]
    if directory.exists():
        _private_dir(directory)
    if os.path.lexists(mapper):
        info = mapper.stat()
        number = f"{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}"
        native.require(stat.S_ISBLK(info.st_mode) and volumes.readonly(number)
                       and (Path("/sys/dev/block")/number/"dm/name").read_text().strip() == record["mapper"],
                       "SQUASHFS_RECOVERY_REQUIRED")
        dv.table_check(volumes.run("dmsetup", "table", "--showkeys", record["mapper"]),
                       verity, record["image"], tree, volumes.backing, volumes.readonly)
        rows = volumes.mount_rows()
        matches = [a for a,b in rows if a[2] == number or a[4] == str(mount)]
        if matches:
            native.require(len(matches) == 1, "SQUASHFS_RECOVERY_REQUIRED")
            volumes.require_mount(mount, number, rows=rows)
            subprocess.run(["umount", str(mount)], check=True)
        subprocess.run(["dmsetup", "remove", record["mapper"]], check=True)
    native.require(not any(a[4] == str(mount) or a[4].startswith(str(mount)+"/")
                           for a,b in volumes.mount_rows()), "SQUASHFS_RECOVERY_REQUIRED")
    volumes.recover_data_loop(directory, record)
    for p in Path("/sys/block").glob("loop*/loop/backing_file"):
        if p.read_text().rstrip("\n") == str(tree):
            dev = Path("/dev")/p.parent.parent.name
            info = dev.stat()
            number = f"{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}"
            native.require(stat.S_ISBLK(info.st_mode) and volumes.readonly(number)
                           and volumes.backing(number) == str(tree), "SQUASHFS_RECOVERY_REQUIRED")
            volumes.detach_loop(dev, number, tree)
    native.require(volumes.wait_absent(record), "SQUASHFS_RECOVERY_REQUIRED")
    if mount.exists():
        mount.rmdir()
    tree.unlink(missing_ok=True)
    (directory/volumes.LOOP_RECEIPT).unlink(missing_ok=True)
    if directory.exists():
        directory.rmdir()
