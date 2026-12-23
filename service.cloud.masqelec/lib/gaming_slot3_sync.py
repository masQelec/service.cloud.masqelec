"""Authenticated enrollment over the existing private ZeroTier fleet."""
import base64
import hashlib
import ipaddress
import json
import os
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request

from .cloud_version_routes import GAMING_ACTIVE_BRANCH
from . import gaming_slot3_delivery as delivery, gaming_storage, quiesce
from . import rclone_token_policy as policy
from . import rclone_two_mount_journal as journal
from .gaming_slot3_runtime import PROFILE, MAX_CONF, READER
from .rclone_runtime_update import ROOT, read_flag, trusted

BRANCH = GAMING_ACTIVE_BRANCH
KIND = "slot3-unified/1"
LIMIT = 2 * delivery.MAX_ENVELOPE
PORT = 47836
RECEIPT = PROFILE / "revision"
PENDING = PROFILE / "apply-pending"
PUBLISHED = PROFILE / "published"
BASE = ("https://raw.githubusercontent.com/masQelec/cloud.masqelec/"
        + BRANCH + "/gaming/config/slot3-enrollment/")
_listener = None


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def overlay():
    from . import device_utils

    rows = json.loads(device_utils._local_command("/opt/bin/zerotier-cli", "-j", "listnetworks") or "[]")
    identity = device_utils.get_zerotier_ids(require_unique=True)
    network = identity.get("nwid", "")
    if not re.fullmatch(r"[a-f0-9]{16}", network) or not identity.get("id"):
        return None
    ready = [row for row in rows if row.get("nwid") == network
             and row.get("type") == "PRIVATE" and row.get("status") == "OK"]
    if len(ready) != 1:
        return None
    row = ready[0]
    interface = row.get("portDeviceName", "")
    addresses = tuple(str(ipaddress.ip_interface(item).ip) for item in row["assignedAddresses"]
                      if isinstance(item, str) and ":" not in item)
    if not re.fullmatch(r"zt[a-zA-Z0-9]{1,13}", interface) or not addresses or row.get("bridge") is True:
        return None
    return network, interface, addresses


def descriptor(network):
    locator = hashlib.sha256(network.encode()).hexdigest()
    request = urllib.request.Request(BASE + locator + ".json", headers={"User-Agent": "masQelec-slot3"})
    try:
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=8) as response:
            raw = response.read(4097)
    except urllib.error.HTTPError as error:
        with error:
            if error.code == 404:
                return None
            raise
    if len(raw) > 4096:
        raise ValueError("Invalid Gaming enrollment descriptor size")
    info = json.loads(raw)
    if (set(info) != {"kind", "network", "address", "cert_sha256", "profile"}
            or info["kind"] != KIND or info["network"] != network
            or not all(isinstance(info[key], str) and re.fullmatch(r"[a-f0-9]{64}", info[key])
                       for key in ("cert_sha256", "profile"))):
        raise ValueError("Invalid Gaming enrollment descriptor")
    address = ipaddress.IPv4Address(info["address"])
    if not address.is_private or address.is_loopback or address.is_link_local or address.is_unspecified:
        raise ValueError("Invalid Gaming enrollment address")
    return info


def socket_on(interface):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, interface.encode() + b"\0")
        sock.settimeout(8)
        return sock
    except BaseException:
        sock.close()
        raise


def verify_grant(raw):
    reader = policy.sections(raw)[READER]
    token_grant = policy.oauth_tokens(raw)[READER].get("scope")
    if (set(reader.get("access_scopes", "").split()) != delivery.READER_SCOPES
            or (token_grant is not None and (not isinstance(token_grant, str)
                or not {"Files.Read"} <= set(token_grant.split()) <= delivery.READER_SCOPES))):
        raise PermissionError("Gaming publication requires an attested read-only grant")


def fetch():
    route = overlay()
    if route is None:
        return None
    network, interface, _ = route
    info = descriptor(network)
    if info is None:
        return None
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE  # Authenticate the exact DER pin before sending anything.
    with socket_on(interface) as sock:
        sock.connect((info["address"], PORT))
        with context.wrap_socket(sock, server_hostname=info["address"]) as secure:
            if hashlib.sha256(secure.getpeercert(binary_form=True)).hexdigest() != info["cert_sha256"]:
                raise ValueError("Gaming enrollment certificate mismatch")
            secure.sendall(b"GET slot3-unified/1\n")
            with secure.makefile("rb") as stream:
                raw = stream.readline(LIMIT + 1)
    if len(raw) > LIMIT or not raw.endswith(b"\n"):
        raise ValueError("Invalid Gaming enrollment response")
    value = json.loads(raw)
    if (set(value) != {"kind", "profile", "revision", "account"}
            or value["kind"] != KIND or value["profile"] != info["profile"]
            or not isinstance(value["account"], str)):
        raise ValueError("Invalid Gaming delivery profile")
    account = value["account"].encode()
    verify_grant(account)
    return delivery._revision(value["revision"]), account, info["profile"]


class Publisher(threading.Thread):
    """Serve the latest reader snapshot on the authorized private overlay only."""

    def __init__(self, address, interface, pin, context):
        super().__init__(name="gaming-slot3-delivery", daemon=True)
        self.sock = socket_on(interface)
        try:
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self.sock.bind((address, PORT))
            self.sock.listen(8)
        except BaseException:
            self.sock.close()
            raise
        self.context = context
        self.endpoint = (address, interface, pin)
        self.snapshot = (0, b"")
        self.stopping = threading.Event()

    def close(self):
        self.snapshot = (0, b"")
        self.stopping.set()
        self.sock.close()

    def run(self):
        while not self.stopping.is_set():
            try:
                peer, _ = self.sock.accept()
                with peer:
                    peer.settimeout(3)
                    with self.context.wrap_socket(peer, server_side=True) as secure:
                        with secure.makefile("rb") as stream:
                            if stream.readline(64) != b"GET slot3-unified/1\n":
                                continue
                        expires, payload = self.snapshot
                        if (payload and time.monotonic() < expires and not self.stopping.is_set() and not quiesce.closed(quiesce.ROOT)
                                and read_flag(PROFILE / "publish", b"NG\n")):
                            secure.sendall(payload)
            except (OSError, ValueError):
                continue


def close():
    global _listener

    if _listener is not None:
        _listener.close()
        _listener = None


def publish(raw, media, profile_of):
    global _listener

    if not read_flag(PROFILE / "publish", b"NG\n"):
        close()
        return
    from . import device_utils

    if not device_utils.is_master_device():
        close()
        raise PermissionError("Gaming publication requires MASTER")
    try:
        verify_grant(raw)
    except (ValueError, PermissionError):
        close()
        raise
    route = overlay()
    if route is None:
        close()
        return
    network, interface, addresses = route
    info = descriptor(network)
    expected = profile_of(raw, media)
    if info is None or info["address"] not in addresses or info["profile"] != expected:
        close()
        raise ValueError("Gaming publisher lacks matching route or reader attestation")

    cert, key = PROFILE / "publisher.crt", PROFILE / "publisher.key"
    pem = gaming_storage.read_private(cert).decode("ascii")
    trusted(key, private=True)
    der = ssl.PEM_cert_to_DER_cert(pem)
    if hashlib.sha256(der).hexdigest() != info["cert_sha256"]:
        close()
        raise ValueError("Gaming publisher certificate mismatch")
    digest = hashlib.sha256(raw).hexdigest()
    previous = json.loads(gaming_storage.read_private(PUBLISHED)) if PUBLISHED.exists() else {}
    revision = previous.get("revision", 0) + (previous.get("sha256") != digest)
    delivery._revision(revision)
    if previous.get("sha256") != digest:
        journal._replace_private(PUBLISHED, json.dumps({"revision": revision, "sha256": digest}).encode())
    payload = (json.dumps({"kind": KIND, "profile": expected, "revision": revision,
                           "account": raw.decode()}) + "\n").encode()
    if len(payload) > LIMIT:
        raise ValueError("Gaming delivery response too large")
    endpoint = (info["address"], interface, info["cert_sha256"])
    if _listener is None or not _listener.is_alive() or _listener.endpoint != endpoint:
        close()
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(str(cert), str(key))
        _listener = Publisher(*endpoint, context)
        _listener.start()
    _listener.snapshot = (time.monotonic() + 600, payload)


def applied_revision():
    try:
        raw = gaming_storage.read_private(RECEIPT)
    except FileNotFoundError:
        return 0
    return delivery._revision(json.loads(raw))


def receive():
    candidate = fetch()
    return candidate if candidate is not None and candidate[0] > applied_revision() else None


def enable_client(profile_of, media):
    if (read_flag(ROOT / "rollback", b"NG\n") or read_flag(PROFILE / "disable", b"NG\n")
            or read_flag(PROFILE / "enable", b"NG\n")):
        return False
    candidate = fetch()
    if candidate is None or profile_of(candidate[1], media) != candidate[2]:
        return False
    for folder in (ROOT, PROFILE):
        folder.mkdir(mode=0o700, exist_ok=True)
        trusted(folder, directory=True, private=True)
        journal._sync(folder.parent)
    journal._replace_private(ROOT / "enable", b"NG\n")
    journal._replace_private(PROFILE / "enable", b"NG\n")
    return True


def account_digest(account):
    try:
        return hashlib.sha256(gaming_storage.read_private(account)).hexdigest()
    except FileNotFoundError:
        return None


def finish_pending(account):
    if not os.path.lexists(PENDING):
        return
    value = json.loads(gaming_storage.read_private(PENDING))
    revision = delivery._revision(value["revision"])
    raw = base64.b64decode(value["account"], validate=True)
    current = applied_revision()
    if not 0 < len(raw) <= MAX_CONF or revision < current:
        raise ValueError("Invalid Gaming recovery receipt")
    if revision > current:
        actual = account_digest(account)
        if actual == value["before"]:
            journal._replace_private(account, raw)
        elif actual != hashlib.sha256(raw).hexdigest():
            raise ValueError("Gaming profile changed during recovery")
        journal._replace_private(RECEIPT, json.dumps(revision).encode())
    PENDING.unlink()
    journal._sync(PENDING.parent)


def apply(revision, raw, account):
    if os.path.lexists(PENDING) or delivery._revision(revision) <= applied_revision():
        raise ValueError("Gaming recovery transaction unavailable")
    journal._replace_private(PENDING, json.dumps({"revision": revision,
        "account": base64.b64encode(raw).decode(), "before": account_digest(account)}).encode())
    finish_pending(account)
