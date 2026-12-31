"""Optional, generation-bound signed native catalog. No execution authorization."""
from base64 import b64decode, b64encode
from pathlib import Path
import os
import stat
import tempfile
import subprocess

from . import gaming_navigation as nav, gaming_catalog as c
from . import gaming_github as github, quiesce as q, persistent_scheduler
from . import native_port_manifest as native
from .firmware_signature import verify_signature
from .rclone_two_mount_journal import _replace_private, _private_dir
from .gaming_storage import read_private

VERSION = "gaming-native-catalog/1"
DOMAIN = b"masqelec-native-catalog-v1\0"
CACHE = "native-catalog-v1.json"
LIMIT = native.LIMIT
PORT_ID = native.PORT

def object_path(manifest):
    manifest = nav.manifest(c.encode(manifest))
    return "gaming/native/v1/smg-%d-%s.json" % (manifest["revision"], manifest["generation"])

def body(manifest, port):
    return {"schema": VERSION, "navigation": nav.manifest(c.encode(manifest)),
            "port": native.validate(port)}

def authenticate(raw, manifest, public):
    native.public_check(public)
    value = native.decode(raw)
    native.require(isinstance(value, dict) and set(value) == {"body", "signature"}
                   and raw == native.canonical(value), "NATIVE_CATALOG_ENVELOPE")
    actual = value["body"]
    native.require(isinstance(actual, dict) and set(actual) == {"schema", "navigation", "port"}
                   and actual == body(manifest, actual["port"]), "NATIVE_CATALOG_GENERATION")
    signature = b64decode(value["signature"], validate=True)
    native.require(len(signature) == 64 and b64encode(signature).decode() == value["signature"],
                   "NATIVE_CATALOG_SIGNATURE")
    verify_signature(DOMAIN + native.sha(native.canonical(actual)).encode("ascii"), signature, public)
    return actual

def sign(manifest, port, private, public):
    native.public_check(public)
    actual = body(manifest, port)
    # The caller validates key placement; no persistent secondary key.
    with tempfile.TemporaryDirectory(prefix="native-catalog-sign-") as tmp:
        tmp = Path(tmp)
        fd = os.open(tmp/"key", os.O_WRONLY|os.O_CREAT|os.O_EXCL, 0o600)
        with os.fdopen(fd,"wb") as stream:
            stream.write(read_private(private))
        (tmp/"message").write_bytes(DOMAIN + native.sha(native.canonical(actual)).encode("ascii"))
        signature = subprocess.run(["/usr/bin/openssl","pkeyutl","-sign","-rawin",
                             "-inkey",str(tmp/"key"),"-in",str(tmp/"message")],
                             capture_output=True,check=True,timeout=15).stdout
    raw = native.canonical({"body":actual,"signature":b64encode(signature).decode()})
    authenticate(raw, manifest, public)
    return raw

def signed_view(store):
    view = store.read()
    native.require(view and "binding" in view and "resolver" in view, "NATIVE_NAVIGATION_UNAVAILABLE")
    return view


def snapshot(store):
    return signed_view(store)["manifest"]


def embedded(view, public):
    """Use the generation-atomic native envelope, not the legacy side cache."""
    if "native" not in view:
        return None
    from . import gaming_native_navigation as nn
    raw = native.canonical(view["native"])
    nn.verify_parts(view["manifest"], view["index"], view["resolver"], view["binding"], raw,
                    public=public)
    return raw


def authenticated_embedded(view):
    """Reuse only an object originating from the live authenticated cache."""
    from . import gaming_snapshot_cache
    cache = gaming_snapshot_cache.active()
    if cache is not None and cache.contains(view):
        return native.canonical(view["native"]) if "native" in view else None
    return embedded(view, nav.navigation_key())


def sync(store, transport, guard=lambda: None, *, public=None):
    """No mutation of existing navigation. Absent sidecar is normal."""
    view = signed_view(store)
    manifest = view["manifest"]
    if "native" in view:
        guard()
        if public is not None:
            embedded(view, public)
        # Store.read authenticated the embedded envelope as part of the view.
        guard()
        native.require(snapshot(store) == manifest, "NATIVE_NAVIGATION_CHANGED")
        return "VERIFIED"
    public = nav.navigation_key() if public is None else public
    path = store.directory / CACHE
    _private_dir(store.directory)
    guard()
    raw = transport.read(object_path(manifest), LIMIT)
    if raw is not None:
        authenticate(raw, manifest, public)
    guard()
    native.require(snapshot(store) == manifest, "NATIVE_NAVIGATION_CHANGED")
    if raw is None:
        path.unlink(missing_ok=True)
        return "ABSENT"
    _replace_private(path, raw)
    return "VERIFIED"

def read_cached(store, *, public=None):
    view = signed_view(store)
    manifest = view["manifest"]
    if "native" in view:
        raw = native.canonical(view["native"]) if public is None else embedded(view, public)
        native.require(signed_view(store) == view, "NATIVE_NAVIGATION_CHANGED")
        return raw
    public = nav.navigation_key() if public is None else public
    _private_dir(store.directory)
    path = store.directory / CACHE
    try:
        fd = os.open(path, os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd,"rb") as stream:
        info = os.fstat(stream.fileno())
        native.require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                       and stat.S_IMODE(info.st_mode) == 0o600 and info.st_nlink == 1
                       and 0 < info.st_size <= LIMIT, "NATIVE_CACHE_UNSAFE")
        raw = stream.read(LIMIT+1)
        native.require(len(raw) == info.st_size, "NATIVE_CACHE_CHANGED")
    authenticate(raw, manifest, public)
    native.require(snapshot(store) == manifest, "NATIVE_NAVIGATION_CHANGED")
    return raw

def handle_request(request):
    if request == {"operation":"capabilities"}:
        return {"result":"OK","version":VERSION,"launch":False,"download":False}
    if set(request) != {"operation","generation"} or request["operation"] != "manifest" or not nav.fullmatch(c.SHA, request["generation"]):
        return {"result":"BLOCKED","reason":"INVALID_SELECTION"}
    try:
        store = nav.Store(nav.PROFILE)
        from . import gaming_timing as timing
        with timing.stage("native-snapshot"):
            view = signed_view(store)
        manifest = view["manifest"]
        if manifest["generation"] != request["generation"]:
            return {"result":"BLOCKED","reason":"NAVIGATION_CHANGED"}
        with timing.stage("native-envelope"):
            if "native" in view:
                # The signed atomic snapshot is the authority; avoid another
                # index/resolver verification and encode/decode of the envelope.
                envelope = view["native"]
            else:
                raw = read_cached(store)
                if raw is None:
                    return {"result":"UNAVAILABLE"}
                envelope = native.decode(raw)
        if envelope["body"]["navigation"] != manifest:
            return {"result":"BLOCKED","reason":"NAVIGATION_CHANGED"}
        return {"result":"OK","catalog":envelope,"launch":False,"download":False}
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,subprocess.SubprocessError):
        return {"result":"BLOCKED","reason":"NATIVE_CATALOG_UNVERIFIED"}

def tick(schedule, profile, stopping, online):
    if not online or stopping() or q.closed(q.ROOT):
        return
    def guard():
        if stopping() or q.closed(q.ROOT):
            raise BlockingIOError("NATIVE_CATALOG_DEFERRED")
    def action():
        try:
            with q.operation(q.ROOT, worker="gaming_navigation"):
                guard()
                store = nav.Store(Path(profile))
                settings = q.read_state(store.directory,"transport.json") or {}
                native.require(not set(settings)-{"read_token","publish_token"}, "NATIVE_TRANSPORT")
                transport = github.consumer_transport(read_token=settings.get("read_token"),guard=guard)
                return sync(store,transport,guard) in {"ABSENT","VERIFIED"}
        except (OSError,ValueError,TypeError,KeyError,RuntimeError,subprocess.SubprocessError):
            return persistent_scheduler.Deferred("gaming_native_catalog_unverified")
    schedule.run("gaming_native_catalog_sync",300,(VERSION,github.LAB_BRANCH),
                 action,cooldown=0,independent=True)
