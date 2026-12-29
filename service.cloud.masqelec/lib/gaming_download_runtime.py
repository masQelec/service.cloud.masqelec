"""Explicit NG MASTER pilot. No production authorization or implicit activation."""
import argparse
import os
from pathlib import Path
import sys

from . import gaming, gaming_download as d, gaming_download_manifest as m
from . import gaming_download_producer as producer, gaming_download_transport as t
from . import gaming_editorial, gaming_navigation as nav, quiesce as q
from . import gaming_slot3_runtime as slot, rclone_runtime_update as runtime
from . import gaming_remote_direct as direct
from .gaming_download_navigation import Navigation
from .rclone_two_mount_journal import _private_dir

MARKER = "pilot-enable"
AUTHORIZATION = b"R30-C-MASTER\n"


def directory(profile):
    root = profile / producer.DIRECTORY
    _private_dir(root)
    return root


def authorized(root):
    try:
        _private_dir(root)
        fd = os.open(root / MARKER, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            d.Ledger._private(os.fstat(stream.fileno()))
            return stream.read(len(AUTHORIZATION) + 1) == AUTHORIZATION
    except FileNotFoundError:
        return False


def normal(root):
    return not q.closed(root) and q.read_state(root, gaming.MIXED_GAME) is None


def source(ledger, root, *, browse=None, enabled=lambda: True):
    # Reuse the attested installed runtime, not an arbitrary executable/path.
    if not runtime.slot3_ready() or not runtime.qualified_ng():
        raise ValueError("RUNTIME_UNVERIFIED")
    binary = runtime.ROOT / runtime.GENERATION / "rclone"
    identity = slot.fingerprint(slot.read_account(), slot.media_configs())
    def credentials():
        if (gaming_editorial.role() != "MASTER" or not enabled()
                or not (browse.permitted() if browse else normal(root))):
            raise BlockingIOError("SOURCE_ADMISSION_BLOCKED")
        direct.receipts()
        if not runtime.slot3_ready():
            raise ValueError("RUNTIME_UNVERIFIED")
        raw, media = slot.read_account(), slot.media_configs()
        if slot.fingerprint(raw, media) != identity:
            raise ValueError("GAMING_ACCOUNT_CHANGED")
        return t.restricted_environment(raw, media)
    return t.Transport(binary, credentials, ledger.lock_fd,
                       admission=lambda: q.operation(root, worker="gaming_download", fresh=True,
                                                     download=browse.ticket() if browse else None))


def store(root):
    manifests = root / "manifests"
    manifests.mkdir(mode=0o700, exist_ok=True)
    return m.Store(manifests, producer.selection, nav.navigation_key)


def configured(root, profile=None):
    """Only explicit authorization; callers retain the default absent capability."""
    profile = nav.PROFILE if profile is None else Path(profile)
    path = profile / producer.DIRECTORY
    if not authorized(path):
        return None
    if gaming_editorial.role() != "MASTER":
        raise ValueError("MASTER_REQUIRED")
    ledger = d.Ledger(path / "ledger")
    try:
        enabled = lambda: gaming_editorial.role() == "MASTER" and authorized(path)
        browse = Navigation(root, enabled=enabled)
        return d.Controller(ledger, store(path), source(ledger, root, browse=browse, enabled=enabled),
                            lambda: enabled() and browse.permitted(), browse=browse)
    except BaseException:
        ledger.close()
        raise


def receive(gid, *, github=False):
    """Administrative delivery from the fixed private remote, not arbitrary URLs.

    Run before pilot activation. The ledger lock prevents concurrent provider
    access; signature and live closure are verified before atomic replacement.
    """
    if gaming_editorial.role() != "MASTER":
        raise ValueError("MASTER_REQUIRED")
    m.require(nav.fullmatch(m.GAME_ID, gid), "GAME_UNKNOWN")
    root = nav.PROFILE / producer.DIRECTORY
    root.mkdir(mode=0o700, exist_ok=True)
    _private_dir(root)
    if authorized(root):
        raise ValueError("PILOT_MUST_BE_DISABLED")
    ledger = d.Ledger(root / "ledger")
    try:
        if ledger.active() is not None:
            raise ValueError("TRANSFER_ACTIVE")
        if github:
            from . import gaming_github
            # Explicit administrative staging only. No new capability or pilot
            # activation, and no unauthenticated device-side fallback.
            raw = m.c.fetch(gaming_github.consumer_transport(),
                            "gaming/download/v1/" + gid + ".json", m.MAX_MANIFEST)
        else:
            raw = source(ledger, q.ROOT).manifest(gid)
        verified = m.authenticate(raw, nav.navigation_key())
        m.require(verified.body["game_id"] == gid, "GAME_UNKNOWN")
        store(root).put(verified)
        return verified
    finally:
        ledger.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--receive", required=True, metavar="GAME_ID")
    parser.add_argument("--github", action="store_true", help="Receive a signed Ubuntu manifest from Gaming GitHub")
    args = parser.parse_args()
    try:
        verified = receive(args.receive, github=args.github)
    except Exception as exc:
        print("MANIFEST_RECEIVE_BLOCKED=" + type(exc).__name__, file=sys.stderr)
        return 1
    print(m.c.encode({"game_id": verified.body["game_id"], "manifest_digest": verified.digest,
                      "total_bytes": verified.body["total_bytes"], "published": False}).decode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
