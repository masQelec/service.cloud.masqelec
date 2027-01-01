"""Authenticated predictive order; synthetic resources, no privileged I/O."""
import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from lib import gaming_squashfs_adaptive as adaptive
from lib import gaming_squashfs_manifest as sq
from lib import gaming_squashfs_verity as dv
from lib import native_port_manifest as native


def config(**kwargs):
    result = dict(strategy="PRELOAD_PROGRESSIVE", preload_bytes=2*sq.BLOCK,
                  priority_blocks=[], background_bytes_s=4*sq.MIB,
                  read_ahead_mib=16, read_chunk_mib=4, read_streams=2,
                  adaptive=False, validated=False)
    result.update(kwargs)
    return result


class Predictive(unittest.TestCase):
    size = 5*sq.BLOCK+4096

    def test_legacy_and_initial_unchanged(self):
        old = config(priority_blocks=[4])
        first, rest = dv.plan(self.size, old)
        self.assertEqual((first, rest), ((4, 0), (1, 2, 3, 5)))
        new = dict(old, background_priority_blocks=[5, 0, 3, 4])
        self.assertEqual(dv.plan(self.size, new), (first, (5, 3, 1, 2)))
        self.assertEqual(dv.plan(self.size, dict(old, background_priority_blocks=[])),
                         (first, rest))

    def test_validation(self):
        for bad in ([2, 2], [-1], [6], [True], [1.0], "2", None, [0]*4097):
            with self.subTest(bad=str(bad)[:40]), self.assertRaises(ValueError):
                dv.plan(self.size, config(background_priority_blocks=bad))
        for bad in (config(strategy="PRELOAD_FULL", preload_bytes=self.size,
                           background_priority_blocks=[2]),
                    config(background_bytes_s=0, background_priority_blocks=[2]),
                    config(unknown=True)):
            with self.assertRaises(ValueError):
                dv.plan(self.size, bad)
        with self.assertRaises(ValueError):
            sq.profile(config(background_priority_blocks=[2]), self.size)

    def test_reference_cap_is_opt_in(self):
        self.assertEqual(adaptive.REFERENCE_LINK_BPS, 100_000_000)
        self.assertEqual(adaptive.background_cap(config(background_bytes_s=64*sq.MIB)), 64*sq.MIB)
        self.assertEqual(adaptive.background_cap(config(background_bytes_s=64*sq.MIB,
                                                        background_priority_blocks=[2])), 12_500_000)
        self.assertEqual(adaptive.background_cap(config(background_priority_blocks=[2])), 4*sq.MIB)

    def test_verified_reader_order_capture_and_resume(self):
        size = self.size
        first, rest = dv.plan(size, config(background_priority_blocks=[5, 4, 2]))
        self.assertEqual(first, (0, 1))
        self.assertEqual(rest, (5, 4, 2, 3))
        calls, progress = [], []
        now = [0.]
        def clock():
            return now[0]
        def sleep(delay):
            now[0] += delay
        def read(off, length):
            calls.append((off, length))
            return bytes(length)
        def observe():
            return dict(media_idle=True, foreground_busy=False, cpu=0, iowait=0, adaptive=False)
        opts = dict(cap=4*sq.MIB, observe=observe, clock=clock, sleep=sleep)
        done, complete = adaptive.background(size, rest, read, **opts,
                                               cancelled=lambda: len(calls) >= 1,
                                               progress=progress.append)
        self.assertEqual((done, complete), (4096, False))
        self.assertEqual(calls, [(5*sq.BLOCK, 4096)])
        self.assertEqual(progress, [4096])
        self.assertEqual(adaptive.background(size, rest[len(progress):], read, **opts),
                         (3*sq.BLOCK, True))
        self.assertEqual([x//sq.BLOCK for x, _ in calls], [5, 4, 2, 3])

    def test_signature_and_schema_compatibility(self):
        entries = [{"kind": "directory", "path": "embedded"},
                   {"kind": "directory", "path": "gamedata"},
                   {"kind": "file", "path": "gamedata/a", "bytes": 1, "sha256": native.sha(b"a")}]
        rev = native.sha(native.canonical(entries))
        port = dict(schema=native.SCHEMA, port_id="sample-engine-port", title="Synthetic test",
                    platform="ports", variant="v1", revision=rev,
                    remote_root="ports/sample/revisions/"+rev,
                    engine=dict(name="sample.aarch64", abi="aarch64", adapter="sample-1",
                                sha256="a"*64), runtime_targets=["Amlogic-ng.arm"],
                    entries=entries, data_bytes=1)
        size = self.size
        digest = "d"*64
        body = dict(schema=sq.VERITY_SCHEMA, port_digest=native.sha(native.canonical(port)),
                    image=dict(path="ports/sample/"+digest+"/sample.squashfs", bytes=size,
                               sha256=digest, block_bytes=sq.BLOCK, blocks=[digest]*6),
                    profile_revision=1, profiles={"Amlogic-ng.arm": config()},
                    verity=dict(format=1, algorithm="sha256", data_block_bytes=4096,
                                hash_block_bytes=4096, data_blocks=size//4096,
                                hash_offset_bytes=4096, tree_bytes=sq.verity_tree_bytes(size//4096),
                                tree_sha256="b"*64, root_hash="c"*64, salt="e"*64))
        with tempfile.TemporaryDirectory() as tmp:
            key = Path(tmp)/"key"
            native.openssl("genpkey", "-algorithm", "Ed25519", "-out", key)
            key.chmod(0o600)
            public = native.openssl("pkey", "-in", key, "-pubout")
            with patch.object(native, "KEY_SHA", native.sha(public)):
                legacy = sq.sign(body, port, key, public)
                self.assertEqual(sq.authenticate(legacy, port, public), body)
                new = copy.deepcopy(body)
                new["profiles"]["Amlogic-ng.arm"]["background_priority_blocks"] = [5, 4]
                signed = sq.sign(new, port, key, public)
                self.assertEqual(sq.authenticate(signed, port, public), new)
                env = native.decode(signed)
                env["body"]["profiles"]["Amlogic-ng.arm"]["background_priority_blocks"].reverse()
                with self.assertRaises((ValueError, RuntimeError)):
                    sq.authenticate(native.canonical(env), port, public)
                v1 = copy.deepcopy(new)
                v1["schema"] = sq.SCHEMA
                del v1["verity"]
                with self.assertRaises(ValueError):
                    sq.sign(v1, port, key, public)
                v1["profiles"]["Amlogic-ng.arm"].pop("background_priority_blocks")
                self.assertEqual(sq.authenticate(sq.sign(v1, port, key, public), port, public), v1)


if __name__ == "__main__":
    unittest.main()
