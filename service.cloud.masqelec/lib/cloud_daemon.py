"""C05-B headless worker. The v1 controller owns gaming and recovery."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext, ExitStack
import os
from pathlib import Path
import signal
import socket
import stat
import struct
import time
import json
import xml.etree.ElementTree as ET

from . import backend_owner, gaming, persistent_scheduler, quiesce, storage_observation

SOCKET = "backend-v1.sock"
INTERVAL = 5
MAX_REQUEST = 48
# Status includes accumulated gaming IPC metrics; keep a finite wire budget.
MAX_STATUS_RESPONSE = 256 * 1024
CAPABILITIES = {"version": 1, "operations": ["capabilities", "status"]}


def operating_mode(root, boot):
    try:
        session = quiesce.read_state(root, gaming.SESSION)
        if session and session.get("mode") != "NORMAL":
            if session.get("boot_id") == boot and session.get("mode") == "GAMING":
                return "GAMING"
            return "DRAINING"
        return "DRAINING" if quiesce.closed(root) else "NORMAL"
    except (OSError, ValueError, KeyError):
        return "DRAINING"


def record_gaming_return(schedule, root):
    try:
        session = quiesce.read_state(root, gaming.SESSION)
        if (session and session.get("mode") == "NORMAL" and session.get("confirmed_at") is not None
                and session.get("boot_id") == schedule.boot and gaming.uuid_text(session.get("id"))):
            schedule.checkpoint("last_gaming_return", persistent_scheduler.fingerprint(session["id"]))
    except (OSError, ValueError):
        # Advisory only. Invalid state still keeps the v1 admission gate closed.
        return


def proc_metrics(proc=Path("/proc/self"), *, pss_fallback=True):
    with (proc / "stat").open() as stream:
        fields = stream.read().rsplit(")", 1)[1].split()
    with (proc / "status").open() as stream:
        status = dict(line.split(":", 1) for line in stream if ":" in line)
    for name in (("smaps_rollup", "smaps") if pss_fallback else ("smaps_rollup",)):
        try:
            with (proc / name).open() as stream:
                pss = sum(int(line.split()[1]) for line in stream if line.startswith("Pss:"))
            break
        except FileNotFoundError:
            pss = None
    with (proc / "io").open() as stream:
        io = dict(line.split(":") for line in stream)
    children = sum(len(file.read_text().split()) for file in (proc / "task").glob("*/children"))
    return {"cpu_seconds": (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK"),
            "pss_kib": pss, "rss_kib": int(status["VmRSS"].split()[0]),
            "read_bytes": int(io["read_bytes"]), "write_bytes": int(io["write_bytes"]),
            "voluntary_wakeups": int(status["voluntary_ctxt_switches"]),
            "processes": 1 + children}


def peer_credentials(connection):
    return struct.unpack("iII", connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))


def peer_uid(connection):
    return peer_credentials(connection)[1]


def receive_line(connection, limit, timeout=0.25):
    """Read one frame with a total deadline even if the peer drips bytes."""
    deadline = time.monotonic() + timeout
    chunks = bytearray()
    while b"\n" not in chunks and len(chunks) < limit:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        connection.settimeout(remaining)
        chunk = connection.recv(limit - len(chunks))
        if not chunk:
            break
        chunks.extend(chunk)
    return bytes(chunks)


@contextmanager
def listener(root):
    path = root / SOCKET
    try:
        before = path.lstat()
    except FileNotFoundError:
        pass
    else:
        if not stat.S_ISSOCK(before.st_mode) or before.st_uid != os.geteuid():
            raise ValueError("Unsafe Cloud backend socket")
        path.unlink()
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(path))
        try:
            path.chmod(0o600)
            server.listen(4)
            yield server
        finally:
            path.unlink(missing_ok=True)


class Daemon:
    def __init__(self, path, root, boot, version, *, observe=storage_observation.read,
                 log=lambda message: print(message, flush=True), recovery_factory=None, catalog_factory=None, ipc_factory=None, slot_factory=None):
        self.root = root
        self.boot = boot
        self.observe = observe
        self.log = log
        self.path = path
        self.version = version
        self.stopping = False
        self.schedule = None
        self.observation = {}
        self.last = None
        self.ticks = 0
        self.recovery_factory = recovery_factory
        self.recovery = None
        self.catalog_factory = catalog_factory
        self.catalog = None
        self.catalog_pool = None
        self.catalog_job = None
        self.catalog_due = 0
        self.ipc_factory = ipc_factory
        self.ipc = None
        self.slot_factory = slot_factory
        self.slot = None
        self.slot_pool = None
        self.slot_job = None
        self.slot_due = 0
        self.metrics_due = 0
        self.metrics_previous = None
        self.clock_verified = False

        self.revision_detector = None
        self.reload_due = 0
        self.reload_requested = False

    def check_backend_revision(self, shutdown_guard=None):
        if self.revision_detector is None or self.stopping:
            return False

        if operating_mode(self.root, self.boot) != "NORMAL":
            return False

        now = time.monotonic()

        if now < self.reload_due:
            return False

        self.reload_due = now + 60

        if not self.revision_detector.changed():
            return False

        from . import backend_reload

        with ExitStack() as pending:
            ready = pending.enter_context(
                backend_reload.admission(self)
            )
            if not ready:
                return False

            if shutdown_guard is not None:
                shutdown_guard.enter_context(pending.pop_all())

            self.reload_requested = True
            return True


    def snapshot(self):
        offline = None
        if self.observation.get("route") == "UNAVAILABLE":
            offline = True
        elif self.observation.get("internet") == "REACHABLE_TO_CONFIG_ORIGIN":
            offline = False
        result = {"version": 1, "mode": operating_mode(self.root, self.boot),
                  "offline": offline, "storage": self.observation, "ticks": self.ticks}
        if self.ipc is not None:
            result["gaming_ipc_metrics"] = self.ipc.snapshot()
        return result

    def tick(self):
        self.observation = self.observe(self.root)
        status = self.snapshot()
        self.ticks += 1
        self.schedule.checkpoint("storage_observation", self.observation)
        record_gaming_return(self.schedule, self.root)
        normal = status["mode"] == "NORMAL" and not backend_owner.activating(self.root)
        if normal:
            # Only re-evaluate whether lightweight prerequisites recovered.
            # This observation remains independent of the catalogue jobs.
            def ready():
                if self.observation["route"] == "UNAVAILABLE":
                    return persistent_scheduler.Deferred("no_route")
                if self.observation["presence"] != "PRESENT":
                    return persistent_scheduler.Deferred("mount_not_observed")
                return True

            # A route change makes the new observation immediately eligible.
            readiness = (self.observation["route"], self.observation["presence"])
            self.schedule.run("offline_readiness", 300, readiness, ready, cooldown=0)
            if self.recovery is not None:
                self.recovery.tick(route=self.observation["route"] == "AVAILABLE")
        if self.slot_job is not None and self.slot_job.done():
            if self.slot_job.exception() is not None:
                self.log("Cloud: mantenimiento GamingCloud aplazado.")
            self.slot_job = None
        if status["mode"] != "NORMAL" or self.observation.get("route") != "AVAILABLE":
            self.slot_due = 0
        if (self.slot is not None and self.slot_job is None
                and normal and self.observation.get("route") == "AVAILABLE"
                and time.monotonic() >= self.slot_due):
            self.slot_due = time.monotonic() + 60
            if self.slot_pool is None:
                self.slot.tick(self.schedule, offline=False)
            else:
                self.slot_job = self.slot_pool.submit(self.slot.tick, self.schedule, offline=False)
        if self.catalog_job is not None and self.catalog_job.done():
            error = self.catalog_job.exception()
            if error is not None:
                self.log(
                    "Cloud: no se pudo completar la comprobación del catálogo: "
                    + type(error).__name__
                )
            self.catalog_job = None
        if status["mode"] != "NORMAL" or self.observation.get("route") != "AVAILABLE":
            self.catalog_due = 0
        if (normal and self.observation.get("route") == "AVAILABLE"
                and self.catalog is not None and self.catalog_job is None
                and time.monotonic() >= self.catalog_due):
            self.catalog_due = time.monotonic() + 15
            action = self.catalog_tick
            if self.catalog_pool is None:
                action(self.schedule, offline=status["offline"] is True)
            else:
                self.catalog_job = self.catalog_pool.submit(
                    action, self.schedule, offline=status["offline"] is True)
        summary = (status["mode"], status["offline"], self.observation["presence"])
        if summary != self.last:
            from lib import status_messages
            mode = status_messages.describe(summary[0])
            mounts = status_messages.describe(summary[2])
            network = "sin conexión" if summary[1] else "con conexión"
            self.log(f"Cloud: {mode}; {network}; montajes {mounts}.")
            self.last = summary

    def catalog_tick(self, schedule, *, offline):
        """Reuse the IPC authenticated snapshot in the catalog worker."""
        cache = getattr(self.ipc, "cache", None)
        if cache is None:
            return self.catalog.tick(schedule, offline=offline)

        from .gaming_snapshot_cache import using
        with using(cache):
            return self.catalog.tick(schedule, offline=offline)

    def report_runtime_metrics(self):
        now = time.monotonic()
        if now < self.metrics_due:
            return
        self.metrics_due = now + 300
        try:
            current = proc_metrics(pss_fallback=False)
            previous = self.metrics_previous
            self.metrics_previous = (now, current["cpu_seconds"])
            cpu = (100 * (current["cpu_seconds"] - previous[1]) / (now - previous[0])
                   if previous and now > previous[0] else None)
            usage = "sin muestra previa" if cpu is None else f"{cpu:.2f} % de un núcleo"
            self.log(f"Recursos Cloud: CPU {usage}; RSS {current['rss_kib']} KiB; "
                     f"PSS {current['pss_kib']} KiB; procesos {current['processes']}.")
            if not self.clock_verified and Path("/run/systemd/timesync/synchronized").is_file():
                self.clock_verified = True
                self.log("Sincronización horaria de systemd registrada.")
        except (OSError, ValueError, KeyError, IndexError):
            # Metrics are advisory and cannot interrupt maintenance or IPC.
            pass

    def respond(self, connection):
        if peer_uid(connection) != os.geteuid():
            return
        request = receive_line(connection, MAX_REQUEST)
        connection.settimeout(0.25)
        if request == b"capabilities\n":
            response = CAPABILITIES
        elif request == b"status\n":
            response = self.snapshot()
        else:
            response = {"error": "INVALID_REQUEST"}
        connection.sendall(json.dumps(response, separators=(",", ":")).encode() + b"\n")

    def serve(self):
        with backend_owner.daemon(self.path, self.root) as owner:
            process = f"{os.getpid()}:{quiesce.process_identity(os.getpid())}"
            self.schedule = persistent_scheduler.Schedule(self.path, self.boot, process, self.version, owner="daemon")
            if self.recovery_factory is not None:
                self.recovery = self.recovery_factory(self.schedule, owner)
            if self.catalog_factory is not None:
                self.catalog = self.catalog_factory(lambda: self.stopping)
            if self.slot_factory is not None:
                self.slot = self.slot_factory(
                    lambda: not self.stopping and operating_mode(self.root, self.boot) == "NORMAL")
            pool = ThreadPoolExecutor(max_workers=1) if self.catalog is not None else nullcontext()
            slot_pool = ThreadPoolExecutor(max_workers=1) if self.slot is not None else nullcontext()
            ipc = self.ipc_factory() if self.ipc_factory is not None else nullcontext()
            # All worker pools drain before the daemon ownership lock is released.
            # Close credential delivery only after slot work has completed.
            @contextmanager
            def slot_lifecycle():
                try:
                    with slot_pool as executor:
                        yield executor
                finally:
                    if self.slot is not None:
                        self.slot.close()
            with ExitStack() as shutdown_guard, pool as self.catalog_pool, slot_lifecycle() as self.slot_pool, ipc as self.ipc, listener(self.root) as server:
                self.log("Cloud: servicio de mantenimiento iniciado.")
                due = 0
                while not self.stopping:
                    now = time.monotonic()
                    if now >= due:
                        if self.check_backend_revision(shutdown_guard):
                            self.stopping = True
                            self.log(
                                "Cloud: actualización estable; "
                                "recarga controlada del backend."
                            )
                            break
                        self.tick()
                        if operating_mode(self.root, self.boot) == "NORMAL" and not backend_owner.activating(self.root):
                            self.report_runtime_metrics()
                        due = time.monotonic() + INTERVAL
                    try:
                        server.settimeout(max(0.001, due - time.monotonic()))
                        connection, _ = server.accept()
                    except TimeoutError:
                        continue
                    with connection:
                        try:
                            self.respond(connection)
                        except (ConnectionError, TimeoutError):
                            pass
                self.log(f"Cloud: servicio de mantenimiento detenido tras {self.ticks} ciclos.")


def status(root=quiesce.ROOT, *, expected_pid=None):
    """Authenticated, bounded status frame; unknown or malformed is None."""
    try:
        if expected_pid is not None and (type(expected_pid) is not int or expected_pid <= 0):
            return None
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(0.25)
            client.connect(str(root / SOCKET))
            pid, uid, _ = peer_credentials(client)
            if uid != os.geteuid() or (expected_pid is not None and pid != expected_pid):
                return None
            client.sendall(b"status\n")
            response = receive_line(client, MAX_STATUS_RESPONSE)
            if not response.endswith(b"\n") or response.count(b"\n") != 1:
                return None
            result = json.loads(response.decode("utf-8"), object_pairs_hook=gaming._unique_fields)
        if (isinstance(result, dict) and type(result.get("version")) is int
                and result["version"] == 1 and isinstance(result.get("storage"), dict)
                and result.get("mode") in ("NORMAL", "DRAINING", "GAMING")):
            return result
    except (OSError, ValueError, RecursionError):
        pass
    return None


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", required=True, type=Path)
    parser.add_argument("--runtime", default=quiesce.ROOT, type=Path)
    parser.add_argument("--gaming-catalog-config", type=Path)
    parser.add_argument("--gaming-ipc", action="store_true")
    parser.add_argument("--start-if-selected", action="store_true")
    parser.add_argument("--select", choices=(backend_owner.ADDON, backend_owner.DAEMON))
    args = parser.parse_args()
    path = backend_owner.schedule_path(args.profile)
    if args.select:
        backend_owner.select(path, args.select, args.runtime)
        return
    if args.start_if_selected and backend_owner.selected(path) != backend_owner.DAEMON:
        print("Cloud: backend autónomo no seleccionado.", flush=True)
        return
    version = ET.parse(Path(__file__).resolve().parents[1] / "addon.xml").getroot().attrib["version"]
    from . import shared_log, status_messages
    backend_log = shared_log.BackendLog(args.profile)

    def catalog_factory(stopping):
        if args.gaming_catalog_config:
            from .gaming_catalog_runtime import configured
            return configured(args.runtime, args.profile, args.gaming_catalog_config, stopping)
        from .backend_catalog import CatalogMaintenance
        return CatalogMaintenance(args.profile, stopping, log=backend_log)

    if args.gaming_ipc and (args.runtime != quiesce.ROOT or args.profile != Path(
            "/storage/.kodi/userdata/addon_data/service.cloud.masqelec")):
        parser.error("Gaming IPC requires the canonical Cloud runtime and profile")

    def ipc_factory():
        from . import gaming_ipc
        return gaming_ipc.serve(args.runtime, version)

    def slot_factory(normal):
        from . import backend_media, backend_oauth, backend_slot3, gaming_editorial, storage_retry
        slot = backend_slot3.SlotMaintenance(normal, gaming_editorial.role,
                                             storage_retry.link_available,
                                             report=lambda status: backend_log.state(
                                                 "slot3", "GamingCloud. " + status_messages.describe(status),
                                                 "WARNING" if status.startswith("BLOCKED") else "INFO",
                                                 module="RCLONE"))
        media = backend_media.MediaMaintenance(normal, storage_retry.link_available)
        return backend_media.Maintenance(slot, media,
                                         backend_oauth.OAuthMaintenance(media, gaming_editorial.role))

    worker = Daemon(path, args.runtime, gaming.BOOT.read_text().strip(), version,
                    catalog_factory=catalog_factory if (args.gaming_catalog_config or args.gaming_ipc) else None,
                    ipc_factory=ipc_factory if args.gaming_ipc else None,
                    slot_factory=slot_factory if args.gaming_ipc else None, log=backend_log)
    if args.gaming_ipc and args.start_if_selected:
        from . import backend_revision
        worker.revision_detector = backend_revision.Revision()

    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: setattr(worker, "stopping", True))
    worker.serve()
    return 75 if worker.reload_requested else 0


if __name__ == "__main__":
    raise SystemExit(main())

