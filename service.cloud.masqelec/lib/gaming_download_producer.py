"""Explicit MASTER-only manifest preparation. No transfers or remote publication."""
import argparse
from pathlib import Path
import sys

from . import gaming, gaming_download_manifest as m, gaming_editorial, gaming_navigation as nav
from . import gaming_remote_direct as direct, gaming_direct_policy as policy
from . import quiesce as q
from .gaming_storage import read_private
from .rclone_two_mount_journal import _private_dir

DIRECTORY = "gaming-download-v1"


def selection(gid):
    doc = direct.document()  # Existing authenticated view and floor.
    directory = nav.PROFILE / nav.DIRECTORY
    rules = policy.load(directory)
    if rules is None and any((directory / name).exists() or (directory / name).is_symlink()
                             for name in (policy.LOCAL, policy.FLOOR)):
        raise ValueError("DEPENDENCIES_UNVERIFIED")
    return m.closure(doc, gid, rules)


def prepare(gid):
    if gaming_editorial.role() != "MASTER":
        raise ValueError("MASTER_REQUIRED")
    m.require(nav.fullmatch(m.GAME_ID, gid), "GAME_UNKNOWN")
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    with q.operation(worker="gaming_download_manifest"):
        session = q.read_state(q.ROOT, gaming.SESSION)
        if session is not None and session["mode"] != "NORMAL":
            raise ValueError("GAMING_ACTIVE")
        if q.read_state(q.ROOT, gaming.MIXED_GAME) is not None:
            raise ValueError("GAMING_ACTIVE")
        root = nav.PROFILE / DIRECTORY
        root.mkdir(mode=0o700, exist_ok=True)
        _private_dir(root)
        directory = root / "manifests"
        directory.mkdir(mode=0o700, exist_ok=True)
        store = m.Store(directory, selection, nav.navigation_key)
        current = selection(gid)
        # Reuse an already signed manifest only if exact live closure matches.
        # Read-time hashes will still be independently verified by the provider.
        try:
            return store.get(gid), True
        except FileNotFoundError:
            pass
        except ValueError as exc:
            if str(exc) != "CONTENT_CHANGED":
                raise
        # The existing signing key must be locally available and root/private.
        private = read_private(nav.PROFILE / nav.DIRECTORY / "navigation-signing.pem")
        public = nav.navigation_key()
        worker = direct.Direct(boot)
        source = m.ProducerSource(worker)
        body = m.build(gid, current, source)
        source.check()
        m.matches(body, selection(gid))
        verified = m.sign(body, private, public)
        store.put(verified)
        return verified, False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game", required=True, help="Single authenticated gc- identifier")
    parser.add_argument("--prepare", action="store_true", required=True,
                        help="Explicit approval for reading/hash preparation of this game")
    args = parser.parse_args()
    try:
        verified, reused = prepare(args.game)
    except Exception as exc:
        # Never output paths, keys, remote credentials or subprocess diagnostics.
        print("MANIFEST_PREPARATION_BLOCKED=" + type(exc).__name__, file=sys.stderr)
        return 1
    print(m.c.encode({"game_id": verified.body["game_id"], "manifest_digest": verified.digest,
                      "total_bytes": verified.body["total_bytes"],
                      "resources": len(verified.body["resources"]), "reused": reused,
                      "published": False}).decode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
