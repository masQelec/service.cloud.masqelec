"""Offline activation-only probe of the accredited G6 real candidate.

Does not run Store.sync's media fetch, contact OneDrive, open ROMs, publish,
install or activate any real device. Uses the real public key only.
"""
import argparse
from pathlib import Path
import tempfile

from lib import gaming_catalog as c, gaming_navigation as nav
from lib import gaming_native_navigation as nn, gaming_native_catalog as nc
from lib import native_port_manifest as native, gaming_inventory_export as inventory
from lib import gaming_download_manifest as downloads
from lib.rclone_two_mount_journal import _replace_private
from gaming_ubuntu_stage import GitBaseline, validate_baseline

PARENT = "c26a08fcf1329f52375310d9553d97ad077ce2af"
CANDIDATE = "2ffc6bdac44635ff136fa0f0cb7115329371d84c"
GENERATION = "235b7db14b291f3e43e9214faf177cffd5a8e091c1e9693a81c4c8e44b4816c8"
ORDINARY_COUNT = 3489


def probe(repo, public):
    native.public_check(public)
    base = GitBaseline(repo, PARENT)
    target = GitBaseline(repo, CANDIDATE)
    p, before, previous = validate_baseline(base, public)
    m, index, resolver, port, raw = nn.verify(target, public)
    gid = nn.game_id(m["library"], port["port_id"], port["variant"])
    native.require(m["generation"] == GENERATION and m["revision"] == 17
                   and len(before["games"]) == ORDINARY_COUNT and len(index["games"]) == ORDINARY_COUNT + 1
                   and all(index["games"][g] == row for g,row in before["games"].items())
                   and previous["paths"] == resolver["paths"], "G7_REAL_CANDIDATE_MISMATCH")
    with tempfile.TemporaryDirectory(prefix="g7-activation-") as tmp:
        profile = Path(tmp)
        # navigation_key only reads from this temporary profile.
        old_profile = nav.PROFILE
        try:
            nav.PROFILE = profile
            store = nav.Store(profile)
            _replace_private(store.directory/"navigation-public.pem", public)
            store.activate(p, before, previous, c.decode(c.fetch(base,nav.binding_path(p),4096)))
            store.activate(m, index, resolver, c.decode(c.fetch(target,nav.binding_path(m),4096)),
                           native=native.decode(raw))
            view = store.read()
            native.require(view["manifest"] == m and view["index"] == index
                           and store.revision_floor() == m and nc.read_cached(store) == raw,
                           "G7_ACTIVATION_MISMATCH")
            mapping = inventory.build_mapping(view)
            native.require(gid not in {v["gc_id"] for v in mapping["games"].values()},
                           "G7_NATIVE_IN_ROM_MAPPING")
            try:
                downloads.closure(view, gid, None)
            except ValueError as exc:
                native.require(str(exc) == "GAME_UNKNOWN", "G7_WRONG_DOWNLOAD_DENIAL")
            else:
                raise ValueError("G7_LEGACY_DOWNLOAD_GRANTED")
        finally:
            nav.PROFILE = old_profile
    return {"revision":17, "generation":GENERATION, "games":ORDINARY_COUNT+1, "rom_games_preserved":ORDINARY_COUNT,
            "game":gid, "manifest_digest":native.sha(raw), "signed_activation":"PASS",
            "legacy_download":"BLOCKED", "media_sync":"NOT_RUN", "runtime":"HOLD",
            "publication":False, "device_modified":False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, required=True)
    parser.add_argument("--public-key", type=Path, required=True)
    args = parser.parse_args()
    print(c.encode(probe(args.dist, args.public_key.read_bytes())).decode())
    print("G7_REAL_SIGNED_ACTIVATION=PASS; MEDIA_SYNC=NOT_RUN; RUNTIME=HOLD")


if __name__ == "__main__":
    main()
