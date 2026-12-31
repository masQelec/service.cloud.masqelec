"""Framed local transport for the existing Gaming controllers.

The daemon owns the listener. No subprocess, network or implicit retry is
performed by this transport. Domain locks and durable reservation state remain
owned by the original controllers.
"""
from collections import defaultdict, deque
from contextlib import contextmanager, nullcontext
import json
import os
from pathlib import Path
import socket
import stat
import struct
import threading
import time

NAME = "gaming-ipc-v1.sock"
VERSION = "cloud-gaming-ipc/1"
MAX_REQUEST = 16 * 1024
MAX_LEGACY = 8192
MAX_BULK = 32 * 1024 * 1024
MAX_CONTROL = 64 * 1024
MAX_CONNECTIONS = 4
IDLE_TIMEOUT = 60
FRAME_TIMEOUT = 2
WRITE_TIMEOUT = 30

OPS = {
    "transport/1": ("capabilities", "role"),
    "gaming/1": ("capabilities", "status", "prepare_gaming", "confirm_gaming",
                 "cancel", "release", "reconcile"),
    "gaming-mixed/1": ("capabilities", "open", "view", "image", "prepare",
                       "status", "handoff", "attach", "cancel", "release", "reconcile"),
    "gaming-navigation/1": ("editorial-capabilities", "view", "image", "resolve", "status", "changes"),
    "gaming-media-ro/1": ("pin", "release"),
    "gaming-native-catalog/1": ("capabilities", "manifest"),
    "gaming-download/1": ("capabilities", "manifest", "start", "read", "status",
                          "pause", "resume", "cancel", "reconcile", "complete",
                          "navigation-enter", "navigation-status", "launch-pause", "navigation-return"),
}
BULK = {("gaming-mixed/1", op) for op in ("open", "view", "image")} | {
    ("gaming-navigation/1", op) for op in ("view", "image", "changes")} | {
    ("gaming-media-ro/1", "pin"), ("gaming-download/1", "read"), ("gaming-native-catalog/1", "manifest")}
LIGHT = {"capabilities", "status", "cancel", "editorial-capabilities", "role"}

class FrameError(ValueError):
    pass


def _pairs(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise FrameError("Duplicate JSON fields")
    return fields


def _nonfinite(_):
    raise FrameError("Nonfinite JSON")


def encode(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def decode(raw):
    return json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs,
                      parse_constant=_nonfinite)


def _read_exact(sock, size, deadline):
    out = bytearray()
    while len(out) < size:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        sock.settimeout(remaining)
        part = sock.recv(size - len(out))
        if not part:
            raise EOFError
        out.extend(part)
    return bytes(out)


def receive(sock):
    # Idle connection budget is separate from the deadline for a started frame.
    first = _read_exact(sock, 1, time.monotonic() + IDLE_TIMEOUT)
    deadline = time.monotonic() + FRAME_TIMEOUT
    size, = struct.unpack("!I", first + _read_exact(sock, 3, deadline))
    if not 0 < size <= MAX_REQUEST:
        raise FrameError("Invalid frame length")
    return _read_exact(sock, size, deadline)


def send(sock, raw):
    deadline = time.monotonic() + WRITE_TIMEOUT
    sock.settimeout(WRITE_TIMEOUT)
    sock.sendall(struct.pack("!I", len(raw)))
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    sock.settimeout(remaining)
    sock.sendall(raw)


def peer_credentials(sock):
    return struct.unpack(
        "iII",
        sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12),
    )


def authorized(sock):
    _, uid, _ = peer_credentials(sock)
    return uid == 0


def error(rid, code):
    return {"transport": VERSION, "id": rid, "error": {"code": code}}


def validate(obj):
    if (not isinstance(obj, dict) or set(obj) != {"transport", "id", "protocol", "request"}
            or obj["transport"] != VERSION or not isinstance(obj["id"], str)
            or not 1 <= len(obj["id"]) <= 64
            or not isinstance(obj["protocol"], str) or obj["protocol"] not in OPS
            or not isinstance(obj["request"], dict)):
        raise FrameError("Invalid envelope")
    protocol, req = obj["protocol"], obj["request"]
    if not isinstance(req.get("operation"), str) or req["operation"] not in OPS[protocol]:
        raise FrameError("Unknown operation")
    if len(encode(req)) > MAX_LEGACY:
        raise FrameError("Legacy request limit")
    if protocol == "transport/1" and set(req) != {"operation"}:
        raise FrameError("Invalid capability request")
    return obj["id"], protocol, req


class Metrics:
    def __init__(self):
        self.lock = threading.Lock()
        self.samples = defaultdict(lambda: deque(maxlen=256))
        self.counts = defaultdict(int)

    def record(self, protocol, op, duration_ns):
        with self.lock:
            self.samples[(protocol, op)].append(duration_ns)
            self.counts[(protocol, op)] += 1

    def snapshot(self):
        with self.lock:
            out = {}
            for (protocol, op), window in self.samples.items():
                values = sorted(window)
                out[protocol + ":" + op] = {
                    "count": self.counts[(protocol, op)],
                    "samples": len(values),
                    "p50_ms": values[(len(values)-1)*50//100] / 1e6,
                    "p95_ms": values[(len(values)-1)*95//100] / 1e6,
                }
            return out


class Dispatcher:
    def __init__(self, handlers, version, *, role_reader=None, download=None):
        self.handlers = dict(handlers)
        if "gaming-download/1" in self.handlers:
            raise ValueError("Download requires a delivery-aware controller")
        self.download = download
        if download is not None:
            self.handlers["gaming-download/1"] = download.handle_request
        self.version = version
        self.metrics = Metrics()
        self.cache = None
        self.arcade_worker = None
        self.role_reader = role_reader
        # Independently bounded lanes: image/view work must not hold launch control.
        self.heavy = threading.BoundedSemaphore(1)
        self.bulk = threading.BoundedSemaphore(1)
        self.download_lane = threading.BoundedSemaphore(1)

        self.reload_lock = threading.Lock()
        self.reload_closed = False
        self.active_requests = 0

    def begin_reload(self):
        """Close admission only after all admitted frames finish."""
        with self.reload_lock:
            if (self.reload_closed or self.active_requests
                    or (self.arcade_worker is not None and self.arcade_worker.busy())
                    or (self.download is not None and not self.download.can_reload())):
                return False
            self.reload_closed = True
            return True

    def cancel_reload(self):
        with self.reload_lock:
            self.reload_closed = False

    def enter_request(self):
        with self.reload_lock:
            if self.reload_closed:
                return False
            self.active_requests += 1
            return True

    def leave_request(self):
        with self.reload_lock:
            self.active_requests -= 1

    def snapshot(self):
        result = {"operations": self.metrics.snapshot()}
        if self.cache is not None:
            result["navigation_cache"] = self.cache.snapshot()
        return result

    def capabilities(self):
        return {"result": "OK", "cloud_version": self.version,
                "protocols": {"transport/1": list(OPS["transport/1"]),
                              **{p: ([op for op in OPS[p] if op not in ("navigation-enter", "navigation-status", "launch-pause", "navigation-return")]
                                     if p == "gaming-download/1" and getattr(self.download, "browse", None) is None else list(OPS[p]))
                                 for p in self.handlers}},
                "limits": {"request_bytes": MAX_REQUEST, "legacy_request_bytes": MAX_LEGACY,
                           "control_response_bytes": MAX_CONTROL, "bulk_response_bytes": MAX_BULK,
                           "idle_seconds": IDLE_TIMEOUT, "max_connections": MAX_CONNECTIONS,
                           "frame_seconds": FRAME_TIMEOUT, "write_seconds": WRITE_TIMEOUT,
                           "control_workers": 1, "bulk_workers": 1},
                "features": ["independent-bulk-control"] + (
                    ["authenticated-navigation-cache", "prepare-resolves-direct"]
                    if self.cache is not None else [])}

    def dispatch(self, protocol, req, *, peer=None):
        if protocol == "transport/1":
            if req["operation"] == "capabilities":
                return self.capabilities()
            role = self.role_reader() if self.role_reader is not None else "UNKNOWN"
            if role in ("MASTER", "CLIENT"):
                return {"result": "OK", "role": role}
            return {"result": "BLOCKED", "role": "UNKNOWN", "reason": "ROLE_UNVERIFIED"}
        if self.cache is None:
            if protocol == "gaming-media-ro/1":
                return self.handlers[protocol](req, peer=peer)
            return self.handlers[protocol](req)
        from .gaming_snapshot_cache import using
        from .gaming_arcade_runtime import using as arcade_using
        with using(self.cache), arcade_using(self.arcade_worker):
            if protocol == "gaming-media-ro/1":
                return self.handlers[protocol](req, peer=peer)
            return self.handlers[protocol](req)

    def delivery(self, protocol, op):
        if self.download is not None and (protocol, op) == ("gaming-download/1", "read"):
            return self.download.delivery()
        return nullcontext()

    def handle(self, obj, negotiated, *, peer=None):
        rid, protocol, req = validate(obj)

        if not self.enter_request():
            return error(rid, "BUSY_NOT_DISPATCHED"), negotiated

        try:
            with self.delivery(protocol, req["operation"]):
                return self._handle(obj, negotiated, peer=peer)
        finally:
            self.leave_request()

    def _handle(self, obj, negotiated, *, peer=None):
        rid, protocol, req = validate(obj)
        op = req["operation"]
        if not negotiated and (protocol, op) != ("transport/1", "capabilities"):
            return error(rid, "NEGOTIATION_REQUIRED"), False
        if protocol != "transport/1" and protocol not in self.handlers:
            return error(rid, "PROTOCOL_UNAVAILABLE"), negotiated
        if protocol == "gaming-download/1":
            lane = self.download_lane if op in ("read", "manifest") else None
        else:
            lane = (self.bulk if (protocol, op) in BULK else
                    self.heavy if op not in LIGHT else None)
        if lane is not None and not lane.acquire(blocking=False):
            return error(rid, "BUSY_NOT_DISPATCHED"), negotiated
        start = time.monotonic_ns()
        try:
            from . import gaming_timing
            stage_protocol = "prepare-stage" if (protocol, op) == ("gaming-mixed/1", "prepare") else protocol + "/" + op + "-stage"
            with gaming_timing.using(lambda name, elapsed:
                    self.metrics.record(stage_protocol, name, elapsed)):
                if self.download is not None and (protocol, op) == ("gaming/1", "prepare_gaming"):
                    with gaming_timing.stage("download-barrier"):
                        with self.download.gaming_admission() as ready:
                            if not ready:
                                return error(rid, "BUSY_NOT_DISPATCHED"), negotiated
                            response = self.dispatch(protocol, req)
                elif protocol == "gaming-media-ro/1":
                    response = self.dispatch(protocol, req, peer=peer)
                else:
                    response = self.dispatch(protocol, req)
            return {"transport": VERSION, "id": rid, "response": response}, True
        except Exception:
            # Unknown outcome: an unexpected handler error may follow mutation.
            return error(rid, "DISPATCH_UNCERTAIN"), negotiated
        finally:
            self.metrics.record(protocol, op, time.monotonic_ns() - start)
            if lane is not None:
                lane.release()


def connection(sock, dispatcher, stopping, *, authenticate=authorized):
    try:
        if not authenticate(sock):
            return
    except OSError:
        return
    negotiated = False
    while not stopping():
        try:
            raw = receive(sock)
        except (EOFError, OSError, FrameError):
            return
        try:
            obj = decode(raw)
            rid, protocol, req = validate(obj)

            if not dispatcher.enter_request():
                send(sock, encode(error(rid, "BUSY_NOT_DISPATCHED")))
                return

            try:
                peer = (
                    peer_credentials(sock)
                    if protocol == "gaming-media-ro/1"
                    else None
                )
                # A download read remains in flight until the entire frame has
                # been sent (or the socket fails), not merely until pread returns.
                with dispatcher.delivery(protocol, req["operation"]):
                    response, negotiated = dispatcher._handle(
                        obj, negotiated, peer=peer,
                    )
                    limit = (
                        MAX_BULK
                        if (protocol, req["operation"]) in BULK
                        else MAX_CONTROL
                    )
                    wire_start = time.monotonic_ns()
                    encoded = encode(response)
                    dispatcher.metrics.record(protocol + "/wire-encode", req["operation"], time.monotonic_ns() - wire_start)
                    if len(encoded) > limit:
                        encoded = encode(error(rid, "RESPONSE_LIMIT"))
                    wire_start = time.monotonic_ns()
                    send(sock, encoded)
                    dispatcher.metrics.record(protocol + "/wire-send", req["operation"], time.monotonic_ns() - wire_start)
            finally:
                dispatcher.leave_request()
        except (ValueError, KeyError, TypeError, RecursionError):
            try:
                send(sock, encode(error(None, "INVALID_FRAME")))
            except OSError:
                pass
            return
        except OSError:
            return


def native_dispatcher(version, *, download=None):
    # Native provider is opt-in and boot-bound; production grants remain disabled.
    from . import gaming, gaming_mixed, gaming_navigation, gaming_editorial
    from . import gaming_media_pins, gaming_native_catalog
    from . import gaming_native_provider
    from .gaming_snapshot_cache import SnapshotCache
    dispatcher = Dispatcher({
        "gaming/1": gaming.handle_request,
        "gaming-mixed/1": gaming_native_provider.handle,
        "gaming-navigation/1": gaming_navigation.handle_request,
        "gaming-media-ro/1": gaming_media_pins.handle_request,
        "gaming-native-catalog/1": gaming_native_catalog.handle_request,
    }, version, role_reader=gaming_editorial.role, download=download)
    dispatcher.cache = SnapshotCache()
    from .gaming_arcade_runtime import Worker
    dispatcher.arcade_worker = Worker()
    return dispatcher


@contextmanager
def serve(root, version, log=print):
    """Serve under the daemon's existing exclusive backend lease."""
    if os.geteuid() != 0:
        raise PermissionError("Gaming IPC requires root")
    root = Path(root)
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or stat.S_IMODE(info.st_mode) != 0o700:
        raise PermissionError("Unsafe Gaming IPC directory")
    path = root / NAME
    try:
        info = path.lstat()
    except FileNotFoundError:
        pass
    else:
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != 0:
            raise PermissionError("Unsafe Gaming IPC socket")
        path.unlink()

    from . import gaming_download_runtime
    try:
        download = gaming_download_runtime.configured(root)
    except Exception as exc:
        # A failed optional pilot must not take down normal Cloud.
        log("Cloud: Download pilot unavailable: " + type(exc).__name__)
        download = None
    dispatcher = native_dispatcher(version, download=download)
    stop = threading.Event()
    lock = threading.Lock()
    clients = {}
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)

    def worker(client):
        try:
            with client:
                connection(client, dispatcher, stop.is_set)
        finally:
            with lock:
                clients.pop(client, None)

    def accept():
        while not stop.is_set():
            try:
                client, _ = server.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            with lock:
                if stop.is_set() or len(clients) >= MAX_CONNECTIONS:
                    client.close()
                    continue
                thread = threading.Thread(target=worker, args=(client,), name="gaming-ipc-client")
                clients[client] = thread
                thread.start()

    bound = False
    thread = None
    try:
        server.bind(str(path))
        bound = True
        path.chmod(0o600)
        server.listen(MAX_CONNECTIONS)
        server.settimeout(0.25)
        thread = threading.Thread(target=accept, name="gaming-ipc-listener")
        thread.start()
        yield dispatcher
    finally:
        stop.set()
        if download is not None:
            try:
                download.shutdown()
            except Exception as exc:
                log("Cloud: Download shutdown uncertain: " + type(exc).__name__)
        server.close()
        if thread is not None:
            thread.join()
        with lock:
            pending = list(clients.items())
        for client, _ in pending:
            try:
                client.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        # Do not release the daemon ownership lock during an in-flight mutation.
        for _, worker_thread in pending:
            worker_thread.join()
        if dispatcher.arcade_worker is not None:
            dispatcher.arcade_worker.close()
        if download is not None:
            if not download.idle():
                raise RuntimeError("Download source not quiescent")
            download.ledger.close()
        if bound:
            path.unlink(missing_ok=True)
        log("Cloud: Gaming IPC metrics " + json.dumps(dispatcher.snapshot(), sort_keys=True))
