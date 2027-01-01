"""Opt-in supervisor protocol for a pinned C12 view and one game at a time."""
from base64 import b64encode
import fcntl
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import time

from . import gaming, gaming_catalog as catalog, gaming_github, gaming_local_pilot as r22, quiesce as q
from . import rclone_runtime_update, storage_observation
from . import gaming_content_set as content, gaming_projection_service as projection
from .gaming_cache import CacheSpaceError, DISC_PLAYLIST, GamingCache
from .gaming_catalog_runtime import Runtime, schema_validator
from .gaming_range_backend import MixedRangeAdapter
from .gaming_ranges import MAX_CHUNK, RangeSessions, open_resource
from .gaming_resources import IDENTIFIER, Resource, SHA256
from .gaming_verifier import LaunchBudget, launch_resource_ids, prepare_catalog_launch
from .rclone_two_mount_journal import _private_dir

VERSION = "gaming-mixed/1"
HISTORICAL_RECOVERY = "historical-recovery/1"
VIEW = gaming.MIXED_VIEW
GAME = gaming.MIXED_GAME
UNIT = "masqelec-retro-game.service"
GROUP = "/system.slice/" + UNIT
VIEW_AGE = 12 * 3600
PREPARED_AGE = 120
BUDGET = 64 * 1024 * 1024
EXCLUSIVE = fcntl.LOCK_EX | fcntl.LOCK_NB

FIELDS = {
    "open": (), "view": (), "image": ("system", "game", "sha256"),
    "prepare": ("library", "generation", "system", "game", "reservation"),
    "status": ("reservation",), "handoff": ("reservation",), "attach": ("reservation",),
    "cancel": ("reservation",), "release": ("reservation",), "reconcile": ("reservation",),
}


class Denied(ValueError):
    pass


def game_unit():
    def read():
        result = subprocess.run(
            ["/usr/bin/systemctl", "show", "--all", "-p", "LoadState", "-p", "ActiveState",
             "-p", "MainPID", "-p", "ControlGroup", "-p", "Job", "-p", "InvocationID", UNIT],
            capture_output=True, text=True, timeout=1)
        fields = dict(row.split("=", 1) for row in result.stdout.splitlines() if "=" in row)
        if result.returncode and not (result.returncode == 1 and fields.get("LoadState") == "not-found"):
            raise Denied("GAME_EXIT_UNVERIFIED")
        return fields

    before = read()
    load, state = before["LoadState"], before["ActiveState"]
    pid, group = int(before["MainPID"]), before["ControlGroup"]
    invocation = before["InvocationID"]
    if load == "loaded" and state == "active" and group == GROUP:
        if (len(invocation) == 32 and invocation != "0" * 32
                and before["Job"] in gaming.NO_JOB and gaming.pid_in_group(pid, GROUP)
                and before == read() and gaming.pid_in_group(pid, GROUP)):
            return ("RUNNING", invocation)
    elif (load in ("loaded", "not-found") and state in ("inactive", "failed")
          and pid == 0 and group in ("", GROUP)):
        # Exit/recovery requires the full negative membership proof.
        members = gaming._processes((GROUP,))[GROUP]
        if not members and before == read() and before["Job"] in gaming.NO_JOB:
            return ("EXITED", invocation if invocation != "0" * 32 else "")

    raise Denied("GAME_EXIT_UNVERIFIED")


def closure(game, resources):
    return game["launch"], {item: resources[item] for item in launch_resource_ids(game["launch"])}


class PinnedSelection:
    def __init__(self, source):
        self.source = source

    def verified_selection(self, system, game_id, *, expected_generation):
        game, resources = self.source.verified_pinned_game(expected_generation, system, game_id, closure)
        return game["launch"], resources


def strategy(game, resources):
    launch, selected = closure(game, resources)
    if set(launch) == {"primary", "bios"} and not launch["bios"]:
        item = selected[launch["primary"]]
        if item["kind"] == "rom" and item.get("strategy") == "LOCAL_PREPARATION" and item["bytes"] <= BUDGET:
            return "LOCAL_PREPARATION", "UNVERIFIED"
    if any(item.get("strategy") == "REMOTE_READ" for item in selected.values()):
        return "REMOTE_READ", "PROJECTION_UNAVAILABLE"
    return None, "PREPARATION_UNSUPPORTED"


class Mixed:
    def __init__(self, root, profile, boot, source, *, personal=r22.PERSONAL, mount=Path(r22.view.VIEW),
                 receipts=r22.Pilot.mount_receipts, probe=game_unit, recovery=gaming.recovery_safe,
                 online=storage_observation.read, clock=time.monotonic,
                 projector=None, limits=None, can_project=None):
        self.root, self.profile, self.boot, self.source = root, profile, boot, source
        self.personal, self.mount, self.receipts = personal, mount, receipts
        self.probe, self.recovery, self.online, self.clock = probe, recovery, online, clock
        self.projector = projector or projection.SystemProjection(root)
        self.limits = content.limits(limits)
        self.can_project = projection.available if can_project is None else can_project

    def cache(self, extended=False):
        size = self.limits["local_bytes"] if extended else BUDGET
        reserve = self.limits["reserve_bytes"] if extended else 32 * 1024 * 1024
        return GamingCache(self.profile, self.personal, max_bytes=size, reserve_bytes=reserve)

    def interface(self, session, *, recovery=False):
        current = q.read_state(self.root, gaming.SESSION)
        if (not current or current["boot_id"] != self.boot or current["id"] != session
                or current["mode"] != "GAMING" or current["source"] not in gaming.SOURCES
                or q.read_state(self.root, "retired-" + session) is not None
                or q._token(self.root) is not None):
            raise Denied("INTERFACE_UNVERIFIED")
        if not recovery and not current.get("kodi_invocation"):
            raise Denied("INTERFACE_UNVERIFIED")
        return current

    def pin(self, session, *, expired=False):
        pin = q.read_state(self.root, VIEW)
        if not pin or pin["session"] != session or pin["boot"] != self.boot:
            raise Denied("CATALOG_NOT_PINNED")
        if not expired and self.clock() >= pin["expires_at"]:
            raise Denied("CATALOG_EXPIRED")
        return pin

    def index(self, generation):
        try:
            return self.source.verified_index(generation)
        except (OSError, ValueError, RuntimeError) as error:
            raise Denied("CATALOG_UNAVAILABLE") from error

    def view(self, session, *, create=False, extended=False):
        with q._lock("admission", EXCLUSIVE, self.root):
            self.interface(session)
            old = q.read_state(self.root, VIEW)
            pinned = self.pin(session) if old and old.get("session") == session else None
            if pinned and pinned.get("extended", False) != extended:
                raise Denied("CATALOG_PIN_CHANGED")
            if pinned is None and not create:
                raise Denied("CATALOG_NOT_PINNED")
        generation, library, platforms, _ = self.index(pinned["generation"] if pinned else None)
        groups = {}
        for system, platform in platforms.items():
            if system == "ports":
                continue
            groups[system] = {}
            for gid, game in platform["games"].items():
                extra = {}
                if extended:
                    launch, signed = closure(game, platform["resources"])
                    primary = launch.get("primary") or (launch.get("discs") or [None])[0]
                    extra = ({"format": "m3u", "extension": "m3u"} if "discs" in launch
                             else content.format_fields(signed[primary]))
                    try:
                        plan = content.resolve(game, platform["resources"], self.limits)
                        mode = plan.strategy
                        availability = ("PROJECTION_UNAVAILABLE" if mode == "REMOTE_READ"
                                        and not self.can_project() else "UNVERIFIED")
                    except ValueError as error:
                        mode, availability = None, str(error)
                else:
                    mode, availability = strategy(game, platform["resources"])
                groups[system][gid] = {
                    "metadata": {k: v for k, v in game.items()
                                 if k not in ("launch", "producer", "media")},
                    "images": game["media"], "strategy": mode, "availability": availability, **extra,
                }
        view = {"library": library, "generation": generation, "platforms": groups}
        with q._lock("admission", EXCLUSIVE, self.root):
            self.interface(session)
            current = q.read_state(self.root, VIEW)
            if current and current.get("session") == session:
                pin = self.pin(session)
                if pin["generation"] != generation or pin.get("extended", False) != extended:
                    raise Denied("CATALOG_PIN_CHANGED")
            else:
                if not create:
                    raise Denied("CATALOG_NOT_PINNED")
                pin = {"boot": self.boot, "session": session, "generation": generation,
                       "expires_at": self.clock() + VIEW_AGE, "extended": extended}
                q.write_state(self.root, VIEW, pin)
        return {**view, "digest": catalog.digest(catalog.encode(view)),
                "expires_at": pin["expires_at"], "storage": self.storage()}

    def storage(self):
        observed = self.online(self.root)
        if observed["route"] == "UNAVAILABLE":
            return "OFFLINE"
        try:
            self.receipts()
        except (ValueError, OSError):
            return "MOUNT_UNAVAILABLE"
        return "UNVERIFIED"

    def image(self, session, system, game_id, sha):
        with q._lock("admission", EXCLUSIVE, self.root):
            self.interface(session)
            pin = self.pin(session)
        if system != "ports":
            game, _ = self.selection({"generation": pin["generation"], "system": system, "game": game_id})
            for item in game["media"].values():
                if item["sha256"] == sha:
                    return {"sha256": sha, "type": item["type"],
                            "data": b64encode(self.source.verified_image(item)).decode("ascii")}
        raise Denied("IMAGE_UNAVAILABLE")

    def selection(self, request):
        try:
            return self.source.verified_pinned_game(request["generation"], request["system"], request["game"], closure)
        except (OSError, ValueError, KeyError) as error:
            raise Denied("CLOUD_RESOURCE_UNVERIFIED") from error

    def prepare(self, session, request):
        with q._lock("mixed-work", EXCLUSIVE, self.root):
            return self._prepare(session, request)

    def _prepare(self, session, request):
        rid = request["reservation"]
        with q._lock("admission", EXCLUSIVE, self.root):
            self.interface(session)
            if not q.download_launch_ready(self.root, self.boot, session):
                raise Denied("DOWNLOAD_PAUSE_REQUIRED")
            pin = self.pin(session)
            if (pin["generation"] != request["generation"] or request["system"] == "ports"
                    or request["library"] != self.source.contract.library_id):
                raise Denied("CLOUD_RESOURCE_UNVERIFIED")
            if q.read_state(self.root, "mixed-retired-" + rid):
                raise Denied("RESERVATION_RETIRED")
            old = q.read_state(self.root, GAME)
            if old and old["state"] == "PREPARED" and self.clock() >= old["expires_at"]:
                if (old["session"], old["boot"]) != (session, self.boot):
                    raise Denied("RESERVATION_ACTIVE")
                self.release_content(old)
                self.retire(old, "CANCELLED")
                old = None
            if old:
                if (old["session"] == session and old["state"] == "PREPARED"
                        and all(old[key] == request[key] for key in FIELDS["prepare"])):
                    return self.result(old)
                raise Denied("RESERVATION_ACTIVE")
            state = {key: request[key] for key in FIELDS["prepare"]}
            state.update(boot=self.boot, session=session, state="PREPARING",
                         extended=pin.get("extended", False))
            q.write_state(self.root, GAME, state)
        cache = None
        try:
            game, resources = self.selection(request)
            if state["extended"]:
                return self.prepare_content(state, game, resources)
            mode, reason = strategy(game, resources)
            if mode != "LOCAL_PREPARATION":
                raise Denied(reason)
            resource = resources[game["launch"]["primary"]]
            cache = self.cache()
            origin = None

            def fetch(path):
                nonlocal origin
                if path != resource["path"]:
                    raise Denied("CLOUD_RESOURCE_UNVERIFIED")
                self.check_cancel(rid)
                if self.online(self.root)["route"] == "UNAVAILABLE":
                    raise Denied("OFFLINE")
                try:
                    origin = self.receipts()
                except (OSError, ValueError) as error:
                    raise Denied("MOUNT_UNAVAILABLE") from error
                item = Resource(path, resource["bytes"], resource["sha256"])
                with os.fdopen(open_resource(self.mount, item), "rb") as stream:
                    for chunk in iter(lambda: stream.read(256 * 1024), b""):
                        self.check_cancel(rid)
                        yield chunk

            try:
                prepare_catalog_launch(
                    PinnedSelection(self.source), cache, fetch,
                    budget=LaunchBudget(max_files=1, max_bytes=BUDGET, max_concurrent=1),
                    boot=self.boot, session=rid, generation=request["generation"],
                    system=request["system"], game_id=request["game"],
                    resource_ids=[game["launch"]["primary"]], local_preparation=True)
            except Denied:
                raise
            except CacheSpaceError as error:
                raise Denied("CACHE_BUDGET") from error
            except (OSError, ValueError) as error:
                raise Denied("CLOUD_RESOURCE_UNVERIFIED") from error
            if origin is not None and origin != self.receipts():
                raise Denied("MOUNT_CHANGED")
            source = cache.objects / resource["sha256"]
            with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
                info = os.fstat(stream.fileno())
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                        or stat.S_IMODE(info.st_mode) not in (0o400, 0o444)):
                    raise Denied("CLOUD_RESOURCE_UNVERIFIED")
                os.fchmod(stream.fileno(), 0o444)
                os.fsync(stream.fileno())
            if closure(game, resources) != closure(*self.selection(request)):
                raise Denied("CLOUD_RESOURCE_UNVERIFIED")
            with q._lock("admission", EXCLUSIVE, self.root):
                self.interface(session)
                self.pin(session)
                self.check_cancel(rid)
                state.update(state="PREPARED", expires_at=self.clock() + PREPARED_AGE,
                             strategy=mode, source=str(source), sha256=resource["sha256"],
                             bytes=resource["bytes"], identity=self.identity(source))
                q.write_state(self.root, GAME, state)
            return self.result(state)
        except BaseException:
            if state["extended"]:
                self.release_content(state)
            if cache is not None:
                cache.release(self.boot, rid)
            with q._lock("admission", EXCLUSIVE, self.root):
                self.retire(state, "CANCELLED")
            raise

    def prepare_content(self, state, game, resources):
        try:
            plan = content.resolve(game, resources, self.limits)
        except ValueError as error:
            raise Denied(str(error)) from error
        if plan.strategy == "REMOTE_READ" and not self.can_project():
            raise Denied("PROJECTION_UNAVAILABLE")
        rid, session = state["reservation"], state["session"]
        cache = self.cache(True)
        local = {item["path"]: Resource(item["path"], item["bytes"], item["sha256"])
                 for item in plan.resources.values() if item["strategy"] != "REMOTE_READ"}
        origin = None

        def fetch(path):
            nonlocal origin
            self.check_cancel(rid)
            if self.online(self.root)["route"] == "UNAVAILABLE":
                raise Denied("OFFLINE")
            origin = self.receipts()
            with os.fdopen(open_resource(self.mount, local[path]), "rb") as stream:
                for chunk in iter(lambda: stream.read(256 * 1024), b""):
                    self.check_cancel(rid)
                    yield chunk

        if plan.strategy == "REMOTE_READ":
            if self.online(self.root)["route"] == "UNAVAILABLE":
                raise Denied("OFFLINE")
            if local:
                cache.prepare(self.boot, rid, local.values(), fetch, generation=state["generation"])
        else:
            prepare_catalog_launch(PinnedSelection(self.source), cache, fetch,
                                   budget=LaunchBudget(max_files=self.limits["resources"],
                                                       max_bytes=self.limits["local_bytes"], max_concurrent=1),
                                   boot=self.boot, session=rid, generation=state["generation"],
                                   system=state["system"], game_id=state["game"],
                                   resource_ids=list(plan.resources))
        if origin is not None and origin != self.receipts():
            raise Denied("MOUNT_CHANGED")
        self.check_cancel(rid)
        self.selection(state)
        state.update(strategy=plan.strategy, entrypoint=plan.entrypoint)
        if plan.strategy == "REMOTE_READ":
            state["projected"] = True
            with q._lock("admission", EXCLUSIVE, self.root):
                self.interface(session)
                self.check_cancel(rid)
                q.write_state(self.root, GAME, state)
            self.projector.start(rid)
        else:
            state["content_digest"] = self.local_offer(state, plan, writable=True)[1]
        with q._lock("admission", EXCLUSIVE, self.root):
            self.interface(session)
            self.pin(session)
            self.check_cancel(rid)
            if state.get("projected") and self.projector.faulted(rid):
                raise Denied("PROJECTION_IO_FAILED")
            state.update(state="PREPARED", expires_at=self.clock() + PREPARED_AGE)
            q.write_state(self.root, GAME, state)
        return self.result(state)

    def local_offer(self, state, plan, *, writable=False):
        cache = self.cache(True)
        files = []
        identities = []
        paths = {item["path"]: item for item in plan.resources.values()}
        if plan.entrypoint == DISC_PLAYLIST:
            playlist = cache.sessions / state["reservation"] / "tree" / DISC_PLAYLIST
            raw = playlist.read_bytes()
            paths[DISC_PLAYLIST] = {"kind": "playlist", "strategy": "LOCAL_PREPARATION",
                                    "bytes": len(raw), "sha256": catalog.digest(raw), "path": DISC_PLAYLIST}
        for path, item in sorted(paths.items()):
            source = playlist if path == DISC_PLAYLIST else cache.objects / item["sha256"]
            if writable:
                with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
                    info = os.fstat(stream.fileno())
                    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                            or stat.S_IMODE(info.st_mode) not in (0o400, 0o444) or info.st_size != item["bytes"]):
                        raise Denied("CLOUD_RESOURCE_UNVERIFIED")
                    os.fchmod(stream.fileno(), 0o444)
                    os.fsync(stream.fileno())
            identity = self.identity(source)
            if identity[2] != item["bytes"]:
                raise Denied("CLOUD_RESOURCE_UNVERIFIED")
            row = {key: item[key] for key in ("bytes", "sha256", "kind", "strategy")}
            files.append({**row, **content.format_fields(item), "path": path, "source": str(source)})
            identities.append(identity)
        return files, catalog.digest(catalog.encode([files, identities]))

    def release_content(self, state):
        if state.get("projected"):
            self.projector.stop(state["reservation"])
        self.cache(state.get("extended", False)).release(self.boot, state["reservation"])

    def serve_projection(self, rid, ready):
        from .gaming_projection import Projection, hold_projected
        import trio

        state = q.read_state(self.root, GAME)
        if not state or state["reservation"] != rid or not state.get("projected"):
            raise Denied("RESERVATION_UNKNOWN")
        session, generation = state["session"], state["generation"]
        witness = ("boot", "session", "reservation", "generation", "library", "system", "game")

        def permit():
            try:
                self.interface(session)
                pin = self.pin(session, expired=True)
                current = q.read_state(self.root, GAME)
                return (pin["generation"] == generation and current is not None
                        and all(current.get(key) == state[key] for key in witness)
                        and current["state"] in ("PREPARING", "PREPARED", "OFFERED", "RUNNING")
                        and not current.get("cancel_requested"))
            except (OSError, ValueError, KeyError):
                return False

        if not permit():
            raise Denied("CLOUD_RESOURCE_UNVERIFIED")
        game, resources = self.selection(state)
        plan = content.resolve(game, resources, self.limits)
        if plan.strategy != "REMOTE_READ":
            raise Denied("CLOUD_RESOURCE_UNVERIFIED")
        cache = self.cache(True)
        receipt = self.receipts()

        def reserved():
            return self.receipts() == receipt

        def has_space():
            space = os.statvfs(cache.root)
            return space.f_bavail * space.f_frsize >= self.limits["reserve_bytes"] + MAX_CHUNK

        readers = RangeSessions(self.mount, read_only_mount=lambda _: reserved(),
                                has_reserve=has_space, max_resources=self.limits["resources"])
        identity = {"boot": self.boot, "session": rid, "generation": generation}
        objects = {key: cache.objects / item["sha256"] for key, item in plan.resources.items()
                   if item["strategy"] != "REMOTE_READ"}
        readers.admit(PinnedSelection(self.source), **identity, system=state["system"], game_id=state["game"],
                      resource_ids=list(plan.resources), local_objects=objects)
        if not permit() or not reserved():
            raise Denied("CLOUD_RESOURCE_UNVERIFIED")
        adapter = MixedRangeAdapter(readers, identity, permit)

        def fault(reason):
            q.write_state(self.root, "projection-fault-" + rid, {"reservation": rid, "reason": reason})

        async def run():
            view = Projection(adapter, identity, scoped_bind=True)
            await hold_projected(view, self.projector.path(rid), source=self.projector.identity(rid),
                                 ready=ready, fault=fault)

        trio.run(run)

    def check_cancel(self, rid):
        state = q.read_state(self.root, GAME)
        if not state or state["reservation"] != rid or state.get("cancel_requested"):
            raise Denied("PREPARATION_CANCELLED")

    @staticmethod
    def identity(source):
        info = source.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o444):
            raise Denied("CLOUD_RESOURCE_UNVERIFIED")
        return [info.st_dev, info.st_ino, info.st_size, info.st_ctime_ns, info.st_mtime_ns]

    def result(self, state):
        result = state["state"]
        if result in ("PREPARING", "OFFERED") and state.get("cancel_requested"):
            result = "CANCELLING"
        if result == "PREPARED" and self.clock() >= state["expires_at"]:
            result = "EXPIRED"
        if result in ("PREPARED", "OFFERED", "RUNNING") and state.get("projected") and self.projector.faulted(
                state["reservation"]):
            result = "IO_FAILED"
        fields = ("boot", "session", "library", "generation", "system", "game", "reservation",
                  "strategy", "expires_at", "sha256", "bytes", "entrypoint")
        return {"result": result, **{key: state[key] for key in fields if key in state}}

    def retire(self, state, result):
        q.write_state(self.root, "mixed-retired-" + state["reservation"], {
            "boot": self.boot, "session": state["session"], "result": result})
        (self.root / GAME).unlink()

    def control(self, op, session, rid):
        if op == "status":
            with q._lock("admission", EXCLUSIVE, self.root):
                self.interface(session)
                return self._control(op, session, rid)
        if op == "cancel":
            # Only the preparer may retire a running preparation. Cancellation
            # is durable and never releases a pin while that worker owns it.
            with q._lock("admission", EXCLUSIVE, self.root):
                self.interface(session)
                state = q.read_state(self.root, GAME)
                if state and state.get("native"):
                    raise Denied("EXTENSION_UNSUPPORTED")
                if state and (state["session"], state["boot"], state["reservation"], state["state"]) == (
                        session, self.boot, rid, "PREPARING"):
                    state["cancel_requested"] = True
                    q.write_state(self.root, GAME, state)
            try:
                with q._lock("mixed-work", EXCLUSIVE, self.root):
                    # Only an unconsumed offer needs a fresh game-unit exit
                    # proof; in-flight PREPARING keeps its existing fence.
                    pending = q.read_state(self.root, GAME)
                    observed = None
                    if pending and pending.get("projected") and not pending.get("native") and (
                            pending["session"], pending["boot"], pending["reservation"], pending["state"]) == (
                            session, self.boot, rid, "OFFERED"):
                        observed = self.probe()
                    with q._lock("admission", EXCLUSIVE, self.root):
                        self.interface(session)
                        return self._control(op, session, rid, observed)
            except BlockingIOError:
                if state and state.get("cancel_requested") and state["reservation"] == rid:
                    return self.result(state)
                raise
        with q._lock("mixed-work", EXCLUSIVE, self.root):
            offer = None
            if op == "handoff":
                state = q.read_state(self.root, GAME)
                if (not state or (state["session"], state["boot"], state["reservation"])
                        != (session, self.boot, rid)):
                    raise Denied("RESERVATION_UNKNOWN")
                game, resources = self.selection(state)
                if state.get("extended"):
                    plan = content.resolve(game, resources, self.limits)
                    if plan.strategy != state.get("strategy") or plan.entrypoint != state.get("entrypoint"):
                        raise Denied("CLOUD_RESOURCE_UNVERIFIED")
                    if plan.strategy == "REMOTE_READ":
                        if self.projector.faulted(rid):
                            raise Denied("PROJECTION_IO_FAILED")
                        unsigned_sources = [{**content.format_fields(item), **{
                            key: item[key] for key in ("path", "bytes", "sha256", "kind", "strategy")
                        }} for item in plan.resources.values()]
                        offer = {"mode": "PROJECTION", "source": str(self.projector.path(rid)),
                                 "files": unsigned_sources, "unit": self.projector.identity(rid) + ".service"}
                    else:
                        files, digest = self.local_offer(state, plan)
                        if digest != state.get("content_digest"):
                            raise Denied("CLOUD_RESOURCE_UNVERIFIED")
                        offer = {"mode": "FILES", "files": files}
                elif (strategy(game, resources)[0] != state.get("strategy")
                        or resources[game["launch"]["primary"]]["sha256"] != state.get("sha256")):
                    raise Denied("CLOUD_RESOURCE_UNVERIFIED")
            # Bounded systemd and proc observations take place outside admission.
            observed = self.probe() if op in ("attach", "release", "reconcile", "handoff") else None
            restored = self.recovery() if op == "reconcile" else None
            with q._lock("admission", EXCLUSIVE, self.root):
                self.interface(session, recovery=op == "reconcile")
                return self._control(op, session, rid, observed, restored, offer)

    def _control(self, op, session, rid, observed=None, restored=None, offer=None):
        state = q.read_state(self.root, GAME)
        retired = q.read_state(self.root, "mixed-retired-" + rid)
        if retired and (not state or state["reservation"] != rid):
            if (retired["session"], retired["boot"]) != (session, self.boot):
                raise Denied("RESERVATION_UNKNOWN")
            return {"result": retired["result"]}
        if not state or (state["session"], state["boot"], state["reservation"]) != (session, self.boot, rid):
            raise Denied("RESERVATION_UNKNOWN")
        phase = state["state"]
        if op == "status":
            return self.result(state)
        if op == "handoff":
            if phase != "PREPARED" or self.result(state)["result"] != "PREPARED":
                raise Denied("PREPARATION_EXPIRED" if phase == "PREPARED" else "RESERVATION_NOT_PREPARED")
            self.pin(session)
            if observed[0] != "EXITED" or (offer is None and
                    self.identity(Path(state["source"])) != state["identity"]):
                raise Denied("CLOUD_RESOURCE_UNVERIFIED")
            state.update(state="OFFERED", previous_invocation=observed[1])
            q.write_state(self.root, GAME, state)
            return {**self.result(state), **(offer if offer is not None else {"source": state["source"]})}
        if op == "attach":
            if state.get("projected") and (state.get("cancel_requested") or self.projector.faulted(rid)):
                raise Denied("PROJECTION_IO_FAILED")
            if (phase not in ("OFFERED", "RUNNING") or observed[0] != "RUNNING"
                    or observed[1] == state["previous_invocation"]
                    or (phase == "RUNNING" and observed[1] != state["invocation"])):
                raise Denied("GAME_INSTANCE_UNVERIFIED")
            state.update(state="RUNNING", invocation=observed[1])
            q.write_state(self.root, GAME, state)
            return self.result(state)
        if op == "release":
            if (phase != "RUNNING" or observed[0] != "EXITED"
                    or observed[1] not in ("", state["invocation"])):
                raise Denied("GAME_EXIT_UNVERIFIED")
        elif op == "reconcile":
            current = self.interface(session, recovery=True)
            if not restored or restored == current["kodi_invocation"] or observed[0] != "EXITED":
                raise Denied("GAME_EXIT_UNVERIFIED")
        elif op == "cancel":
            if phase not in ("PREPARING", "PREPARED") and not (
                    phase == "OFFERED" and state.get("projected") and observed and observed[0] == "EXITED"
                    and not state.get("invocation")):
                raise Denied("GAME_EXIT_UNVERIFIED")
        else:
            raise Denied("GAME_EXIT_UNVERIFIED")
        cancel_offer = op == "cancel" and phase == "OFFERED"
        if cancel_offer:
            # Fence reads before stopping the worker. If cleanup is uncertain,
            # keep the journal and reject attach instead of losing ownership.
            state["cancel_requested"] = True
            q.write_state(self.root, GAME, state)
        self.release_content(state)
        if cancel_offer and not self.projector.absent(rid):
            raise Denied("PROJECTION_IO_FAILED")
        result = "RELEASED" if op != "cancel" and phase in ("OFFERED", "RUNNING") else "CANCELLED"
        self.retire(state, result)
        return {"result": result}


def validate(request):
    if not isinstance(request, dict) or request.get("version") != VERSION:
        raise ValueError("Invalid protocol")
    op = request.get("operation")
    if request.get("extensions") == [HISTORICAL_RECOVERY]:
        if op == "capabilities" and set(request) == {"version", "operation", "extensions"}:
            return
        if op != "reconcile" or set(request) != {
                "version", "operation", "extensions", "boot", "historical_boot", "session", "reservation"}:
            raise ValueError("Invalid historical recovery operation")
        try:
            if not gaming.uuid_text(request["historical_boot"]):
                raise ValueError("Invalid historical boot")
        except ValueError as error:
            raise Denied("HISTORICAL_BOOT_INVALID") from error
        for key in ("boot", "session", "reservation"):
            if not gaming.uuid_text(request[key]):
                raise ValueError("Invalid historical recovery identity")
        return
    extended = "extensions" in request
    if extended and (op not in ("capabilities", "open", "view") or request["extensions"] not in ([content.CAPABILITY], ["direct-content/1"], ["direct-content/1", "arcade-cache/1"])):
        raise ValueError("Invalid Gaming extensions")
    keys = request.keys() - {"extensions"}
    if op == "capabilities" and keys == {"version", "operation"}:
        return
    if op not in FIELDS or keys != {"version", "operation", "boot", "session", *FIELDS[op]}:
        raise ValueError("Invalid operation")
    for key in ("boot", "session", "reservation", "library"):
        if key in request and not gaming.uuid_text(request[key]):
            raise ValueError("Invalid identity")
    for key, pattern in (("sha256", SHA256), ("generation", SHA256), ("system", IDENTIFIER), ("game", IDENTIFIER)):
        if key in request and not (isinstance(request[key], str) and pattern.fullmatch(request[key])):
            raise ValueError("Invalid selection")


def legacy_configured(boot):
    try:
        _private_dir(r22.PROFILE)
    except FileNotFoundError:
        return None
    if q.read_state(r22.PROFILE, "mixed-enable.json") != {"boot": boot, "version": VERSION}:
        return None
    if not rclone_runtime_update.qualified_ng():
        return None
    pilot = r22.Pilot(r22.PROFILE, boot)
    contract = catalog.Contract("11111111-2222-4333-8444-555555555555",
                                {"r47-master-ng-lab": pilot.trusted_key()}, schema_validator())
    return Mixed(q.ROOT, r22.PROFILE, boot, catalog.LocalCatalog(r22.PROFILE, contract),
                 limits=q.read_state(r22.PROFILE, "mixed-policy.json"))


def configured(boot):
    from . import gaming_remote_direct, gaming_slot3_runtime
    if not rclone_runtime_update.qualified_ng():
        return None
    if not rclone_runtime_update.read_flag(gaming_slot3_runtime.PROFILE / "enable", b"NG\n"):
        return None
    return gaming_remote_direct.Direct(boot)


def refresh(schedule, *, stopping, link_available, role="MASTER", request_factory=gaming_github.https_contents_request):
    """Run the existing C12 sync through the Kodi scheduler for this opt-in."""
    mixed = legacy_configured(schedule.boot)
    if mixed is None:
        return
    settings = mixed.profile / "gaming-runtime-v1" / "config.json"
    if settings.exists() or settings.is_symlink():
        from .gaming_catalog_runtime import configured as catalog_runtime, read_handoff

        obj = catalog.decode(read_handoff(settings.parent, "config.json", 16384))
        if obj["role"] != role or obj["branch"] != gaming_github.LAB_BRANCH:
            raise Denied("CATALOG_ROLE_UNVERIFIED")
        runtime = catalog_runtime(mixed.root, mixed.profile, settings, stopping)
        if (runtime.local.contract.library_id != mixed.source.contract.library_id
                or runtime.local.contract.keys != mixed.source.contract.keys):
            raise Denied("CATALOG_KEY_UNVERIFIED")
        runtime.tick(schedule, offline=not link_available())
        return
    request = request_factory()

    def read(*args):
        runtime.guard()
        return request(*args)

    transport = gaming_github.GamingGitHub(branch=gaming_github.LAB_BRANCH, request=read)
    runtime = Runtime(mixed.root, mixed.profile, mixed.source, transport,
                      stopping=stopping, transport_ports=False)
    runtime.tick(schedule, offline=not link_available())


def command(request, mixed):
    validate(request)
    op = request["operation"]
    if request.get("extensions") == [HISTORICAL_RECOVERY]:
        from .gaming_remote_direct import Direct
        if not isinstance(mixed, Direct):
            raise Denied("EXTENSION_UNSUPPORTED")
        if op == "capabilities":
            return {"result": "OK", "gaming": 1, "capabilities": [VERSION],
                    "preparation": ["REMOTE_READ"], "extensions": [HISTORICAL_RECOVERY]}
        if request["boot"] != mixed.boot:
            raise Denied("BOOT_MISMATCH")
        from .gaming_historical_recovery import reconcile
        return reconcile(mixed, request)
    from . import gaming_arcade_cache as arcade, gaming_arcade_runtime as runtime
    if request.get("extensions") == arcade.EXTENSIONS:
        from .gaming_remote_direct import Direct
        if not isinstance(mixed, Direct) or runtime.active() is None:
            raise Denied("EXTENSION_UNSUPPORTED")
        if op == "capabilities":
            from . import gaming_direct_policy as policy
            return {"result": "OK", "gaming": 1, "capabilities": [VERSION],
                    "preparation": ["REMOTE_READ"], "extensions": list(arcade.EXTENSIONS),
                    "limits": {"resources": policy.MAX_FILES, "technical_bytes": policy.MAX_TECHNICAL,
                               "descriptor_bytes": policy.MAX_DESCRIPTOR,
                               "prepare_timeout_seconds": arcade.PREPARE_TIMEOUT,
                               "prepare_stall_seconds": arcade.STALL_TIMEOUT,
                               "status_poll_ms": arcade.POLL_MS, "prepared_seconds": arcade.PREPARED_SECONDS},
                    "cache_root": str(mixed.profile / arcade.DIRECTORY / "objects")}
        if request["boot"] != mixed.boot:
            raise Denied("BOOT_MISMATCH")
        return {"result": "OK", **mixed.view(request["session"], create=op == "open",
                                            extended=arcade.PIN_MODE),
                "extensions": list(arcade.EXTENSIONS)}
    if op == "capabilities" and mixed is not None and mixed.source is None:
        response = {"result": "OK", "gaming": 1, "capabilities": [VERSION], "preparation": ["REMOTE_READ"]}
        if request.get("extensions") == ["direct-content/1"]:
            from . import gaming_direct_policy as policy
            response.update(extensions=[policy.CAPABILITY], limits={
                "resources": policy.MAX_FILES, "technical_bytes": policy.MAX_TECHNICAL,
                "descriptor_bytes": policy.MAX_DESCRIPTOR})
        return response
    if op == "capabilities":
        response = {"result": "OK", "gaming": 1, "capabilities": [VERSION] if mixed else [],
                    "preparation": ["LOCAL_PREPARATION"] if mixed else []}
        if mixed and request.get("extensions"):
            response.update(extensions=[content.CAPABILITY], limits=mixed.limits)
            response["preparation"] += ["LOCAL_TECHNICAL", "FULL_LOCAL_FALLBACK"]
            if mixed.can_project():
                response["preparation"].append("REMOTE_READ")
        return response
    if mixed is None:
        raise Denied("MIXED_DISABLED")
    if request["boot"] != mixed.boot:
        raise Denied("BOOT_MISMATCH")
    session = request["session"]
    if op in ("open", "view"):
        extended = request.get("extensions", [])
        if extended == ["direct-content/1"]:
            if mixed.source is not None:
                raise Denied("EXTENSION_UNSUPPORTED")
            extended = "direct-content/1"
        else:
            extended = bool(extended)
        return {"result": "OK", **mixed.view(session, create=op == "open", extended=extended)}
    if op == "image":
        return {"result": "OK", **mixed.image(session, request["system"], request["game"], request["sha256"])}
    if op == "prepare":
        return mixed.prepare(session, request)
    return mixed.control(op, session, request["reservation"])


def handle_request(request):
    from .gaming_arcade_cache import CacheError
    try:
        from . import gaming_native_protocol as native_protocol
        if native_protocol.recognized(request):
            return {"version": VERSION, **native_protocol.blocked(request)}
        validate(request)
        boot = gaming.BOOT.read_text().strip()
        result = command(request, configured(boot))
    except (Denied, CacheError) as error:
        result = {"result": "BLOCKED", "reason": str(error)}
    except BlockingIOError:
        result = {"result": "BLOCKED", "reason": "BUSY"}
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError):
        result = {"result": "BLOCKED", "reason": "CONTROLLER_UNVERIFIED"}
    return {"version": VERSION, **result}


def main():
    try:
        if os.geteuid() != 0:
            raise Denied("UNAUTHORIZED")
        raw = sys.stdin.buffer.read(8193)
        if len(raw) > 8192:
            raise ValueError("Invalid request size")
        result = handle_request(catalog.decode(raw))
    except Denied as error:
        result = {"version": VERSION, "result": "BLOCKED", "reason": str(error)}
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError):
        result = {"version": VERSION, "result": "BLOCKED", "reason": "CONTROLLER_UNVERIFIED"}
    print(json.dumps(result))


if __name__ == "__main__":
    main()

