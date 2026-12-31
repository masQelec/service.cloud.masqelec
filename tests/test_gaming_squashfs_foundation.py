"""Real ephemeral Ed25519 signatures and persistent cache, no privileged mount."""
import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

from lib import native_port_manifest as native
from lib import gaming_squashfs_manifest as sq
from lib import gaming_squashfs_cache as provider
from lib.gaming_cache import GamingCache
from test_r26_native_generic import draft


class Foundation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.port, _ = draft()
        self.key = self.root/"key.pem"
        native.openssl("genpkey", "-algorithm", "Ed25519", "-out", self.key)
        self.key.chmod(0o600)
        self.public = native.openssl("pkey", "-in", self.key, "-pubout")
        patcher = patch.object(native, "KEY_SHA", native.sha(self.public))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.payload = b"fixture".ljust(4096, b"0")
        digest = native.sha(self.payload)
        self.body = {"schema": sq.SCHEMA, "port_digest": native.sha(native.canonical(self.port)),
                     "image": {"path": "ports/sample/" + digest + "/sample.squashfs",
                               "bytes": len(self.payload), "sha256": digest,
                               "block_bytes": sq.BLOCK, "blocks": [digest]},
                     "profile_revision": 1,
                     "profiles": {"Amlogic-ng.arm": {
                         "strategy": "PRELOAD_FULL", "preload_bytes": len(self.payload),
                         "priority_blocks": [0], "background_bytes_s": 0,
                         "read_ahead_mib": 16, "read_chunk_mib": 4,
                         "read_streams": 2, "adaptive": True, "validated": False}}}
        self.personal = self.root/"personal"
        self.personal.mkdir()
        (self.personal/"save").write_bytes(b"save")

    def signed(self, body=None):
        return sq.sign(self.body if body is None else body, self.port, self.key, self.public)

    def test_signed_binding_and_tamper(self):
        raw = self.signed()
        self.assertEqual(sq.authenticate(raw, self.port, self.public), self.body)
        env = native.decode(raw)
        env["body"]["profile_revision"] = 2
        with self.assertRaises((ValueError, RuntimeError)):
            sq.authenticate(native.canonical(env), self.port, self.public)
        with self.assertRaises(ValueError):
            sq.authenticate(raw, dict(self.port, title="Other"), self.public)

    def test_invalid_profiles_and_paths(self):
        for key, value in (("read_streams", 99), ("preload_bytes", -1),
                           ("priority_blocks", [1]), ("adaptive", 1)):
            body = copy.deepcopy(self.body)
            body["profiles"]["Amlogic-ng.arm"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                sq.validate(body, self.port)
        body = copy.deepcopy(self.body)
        body["image"]["path"] = "ports/../bad.squashfs"
        with self.assertRaises(ValueError):
            sq.validate(body, self.port)

    def prepare(self, cache, raw, fetch, session="game"):
        return provider.prepare(cache, raw, self.port, self.public, "Amlogic-ng.arm",
                                "boot", session, "a"*64, fetch)

    def test_full_cache_reuse_and_space(self):
        cache = GamingCache(self.root, self.personal, max_bytes=4096, reserve_bytes=0)
        fetch = Mock(return_value=iter([self.payload]))
        raw = self.signed()
        result = self.prepare(cache, raw, fetch)
        self.assertEqual(result["result"], "VERIFIED_IMAGE")
        self.assertEqual(result["image"].read_bytes(), self.payload)
        self.assertTrue(cache.release("boot", "game"))
        cache = GamingCache(self.root, self.personal, max_bytes=4096, reserve_bytes=0)
        self.prepare(cache, raw, fetch, "next")
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual((self.personal/"save").read_bytes(), b"save")
        with tempfile.TemporaryDirectory() as tmp:
            small = GamingCache(tmp, self.personal, max_bytes=2048, reserve_bytes=0)
            self.assertEqual(self.prepare(small, raw, fetch)["result"], "USB_REQUIRED")

    def test_bad_content_and_progressive_hold(self):
        cache = GamingCache(self.root, self.personal, max_bytes=8192, reserve_bytes=0)
        with self.assertRaises(ValueError):
            self.prepare(cache, self.signed(), lambda _: [b"bad"])
        self.assertEqual(list(cache.sessions.iterdir()), [])
        body = copy.deepcopy(self.body)
        body["profiles"]["Amlogic-ng.arm"]["strategy"] = "PRELOAD_PROGRESSIVE"
        body["profiles"]["Amlogic-ng.arm"]["preload_bytes"] = 1
        fetch = Mock()
        with self.assertRaisesRegex(ValueError, "PROGRESSIVE_HOLD"):
            self.prepare(cache, self.signed(body), fetch)
        fetch.assert_not_called()

    def test_index(self):
        path = self.root/"image"
        path.write_bytes(self.payload)
        self.assertEqual(sq.image_index(path), (4096, native.sha(self.payload), [native.sha(self.payload)]))

class MountProof(unittest.TestCase):
    def test_exact_backing_flags_and_mount_boundary(self):
        from lib import gaming_squashfs_mount as m
        from lib import gaming_mixed
        raw = "54 23 7:8 / /run/sq ro,nosuid,nodev,noexec,relatime - squashfs /dev/loop1 ro\n"
        args = ("/run/sq", "/storage/cache/image", lambda _: "/storage/cache/image", lambda _: "7:8")
        self.assertEqual(m.descriptor(raw, *args)["mount_id"], 54)
        for bad in (raw.replace("noexec,", ""), raw.replace("squashfs", "ext4"),
                    raw.replace("/dev/loop1", "/dev/sda"), raw + raw,
                    raw + raw.replace("/run/sq", "/run/sq/gamedata")):
            with self.subTest(bad=bad), self.assertRaises((ValueError, gaming_mixed.Denied)):
                m.descriptor(bad, *args)
        with self.assertRaises(ValueError):
            m.descriptor(raw, args[0], args[1], lambda _: "/wrong", args[3])
