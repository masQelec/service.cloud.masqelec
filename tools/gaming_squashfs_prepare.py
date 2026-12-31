#!/usr/bin/env python3
"""Build a signed experimental descriptor from an existing verified image."""
import argparse
import os
from pathlib import Path
from lib import native_port_manifest as native
from lib import gaming_squashfs_manifest as sq

def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("image", "native-manifest", "public", "private", "profile", "remote", "expected-sha256", "output"):
        p.add_argument("--"+name, required=True)
    p.add_argument("--profile-revision", type=int, default=1)
    args = p.parse_args()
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
    raw = sq.sign(body, port, args.private, public)
    with Path(args.output).open("xb") as stream:
        stream.write(raw)
    print("SQUASHFS_DESCRIPTOR_SHA256=" + native.sha(raw))

if __name__ == "__main__":
    main()
