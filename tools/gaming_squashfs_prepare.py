#!/usr/bin/env python3
"""Build a signed experimental descriptor from an existing verified image."""
import argparse
import os
import subprocess
from pathlib import Path
from lib import native_port_manifest as native
from lib import gaming_squashfs_manifest as sq
from lib import gaming_squashfs_verity as dv

def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("image", "native-manifest", "public", "private", "profile", "remote", "expected-sha256", "output"):
        p.add_argument("--"+name, required=True)
    p.add_argument("--profile-revision", type=int, default=1)
    for name in ("verity-tree", "verity-root", "verity-salt", "verity-tree-sha256"):
        p.add_argument("--"+name)
    args = p.parse_args()
    verity_args = (args.verity_tree, args.verity_root, args.verity_salt, args.verity_tree_sha256)
    if any(verity_args) and not all(verity_args):
        p.error("all four verity parameters required")
    os.umask(0o077)
    private = Path(args.private).resolve(strict=True)
    for root in (Path.home()/"GamingCloud", Path.home()/"GitHub", Path(args.output).absolute().parent):
        if private.is_relative_to(root.resolve()):
            p.error("private key must remain outside outputs, repository and cloud")
    with Path(args.image).open("rb") as stream:
        native.require(stream.read(4) == b"hsqs", "SQUASHFS_MAGIC")
    public = Path(args.public).read_bytes()
    port = native.authenticate(Path(args.native_manifest).read_bytes(), public)
    size, digest, blocks = sq.image_index(args.image)
    native.require(digest == args.expected_sha256, "SQUASHFS_IMAGE_CHANGED")
    body = {"schema": sq.SCHEMA, "port_digest": native.sha(native.canonical(port)),
            "image": {"path": args.remote, "bytes": size, "sha256": digest,
                      "block_bytes": sq.BLOCK, "blocks": blocks},
            "profile_revision": args.profile_revision,
            "profiles": native.decode(Path(args.profile).read_bytes())}
    if all(verity_args):
        body["schema"] = sq.VERITY_SCHEMA
        v = body["verity"] = {
            "format": 1, "algorithm": "sha256", "data_block_bytes": 4096,
            "hash_block_bytes": 4096, "data_blocks": size//4096,
            "hash_offset_bytes": 4096, "tree_bytes": sq.verity_tree_bytes(size//4096),
            "tree_sha256": args.verity_tree_sha256, "root_hash": args.verity_root,
            "salt": args.verity_salt}
        sq.validate(body, port)
        dv.tree_check(args.verity_tree, v)
        subprocess.run(["veritysetup", *dv.options(v), "verify", args.image,
                        args.verity_tree, v["root_hash"]], check=True)
        dv.tree_check(args.verity_tree, v)
        native.require(sq.image_index(args.image) == (size, digest, blocks), "SQUASHFS_IMAGE_CHANGED")
        print("VERITY_PRODUCER=PASS")
    raw = sq.sign(body, port, args.private, public)
    with Path(args.output).open("xb") as stream:
        stream.write(raw)
    print("SQUASHFS_DESCRIPTOR_SHA256=" + native.sha(raw))

if __name__ == "__main__":
    main()
