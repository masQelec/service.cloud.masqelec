from unittest import TestCase
from unittest.mock import patch, Mock
from uuid import uuid4

from lib import gaming_squashfs_session as session
from lib import gaming_squashfs_volume as volumes
from lib import gaming_squashfs_manifest as sq
from lib import gaming_native_catalog as nc, gaming_native_tree as nt
from lib import gaming_native_protocol as protocol, gaming_native_navigation as nn
from lib import gaming_navigation as nav, native_port_manifest as native
from lib import gaming_mixed as mixed
from test_gaming_squashfs_verity import Verity


class Session(TestCase):
    def setUp(self):
        f = self.fixture = Verity()
        f.setUp()
        self.addCleanup(f.doCleanups)
        registry = patch.object(native, "validate", native.validate_structure)
        registry.start()
        self.addCleanup(registry.stop)
        self.raw = sq.sign(f.body, f.port, f.key, f.public)
        manifest = dict(schema=nav.VERSION, library=nav.LIBRARY, revision=17,
                        bytes=100, generation="a"*64)
        self.selected = nt.Selection(nc.sign(manifest, f.port, f.key, f.public),
                                     manifest, f.public)
        native_id = self.selected.identity
        self.request = dict(version=protocol.VERSION, operation="prepare",
                            extensions=[protocol.EXTENSION], system="ports",
                            boot=str(uuid4()), session=str(uuid4()), reservation=str(uuid4()),
                            library=nav.LIBRARY, generation=manifest["generation"],
                            native=dict(native_id),
                            game=nn.game_id(nav.LIBRARY, native_id["port_id"], native_id["variant"]))
        self.pin = dict(generation=manifest["generation"], manifest_digest=self.selected.digest,
                        descriptor_sha256=native.sha(self.raw))

    def bind(self, request=None, raw=None, pin=None, target="Amlogic-ng.arm"):
        return session.bind(self.request if request is None else request,
                            self.selected, self.raw if raw is None else raw,
                            self.fixture.public, target=target,
                            pin=self.pin if pin is None else pin)

    def test_signed_generation_and_session(self):
        bound = self.bind()
        bound.check(dict(self.request, operation="status"))
        with self.assertRaisesRegex(ValueError, "SESSION_CHANGED"):
            bound.check(dict(self.request, extensions=protocol.SQUASH_EXTENSIONS))
        for key in ("boot", "session", "reservation"):
            with self.assertRaisesRegex(ValueError, "SESSION_CHANGED"):
                bound.check(dict(self.request, **{key: str(uuid4())}))
        with self.assertRaises(ValueError):
            self.bind(dict(self.request, generation="b"*64))
        self.request["native"]["manifest_digest"] = "b"*64
        with self.assertRaises(ValueError):
            bound.check(self.request)

    def test_old_signed_profile_and_wrong_target(self):
        f = self.fixture
        other = sq.sign(dict(f.body, profile_revision=2), f.port, f.key, f.public)
        with self.assertRaisesRegex(ValueError, "DESCRIPTOR_PIN"):
            self.bind(raw=other)
        with self.assertRaisesRegex(ValueError, "TARGET"):
            self.bind(target="Amlogic-ne.aarch64")

    def test_signature_even_if_digest_matches(self):
        altered = native.decode(self.raw)
        altered["body"]["profile_revision"] = 2
        raw = native.canonical(altered)
        with self.assertRaises((ValueError, RuntimeError)):
            self.bind(raw=raw, pin=dict(self.pin, descriptor_sha256=native.sha(raw)))

    def test_bound_admission_uses_existing_lease(self):
        f = self.fixture
        remote, cache = f.root/"remote", f.root/"cache"
        remote.mkdir()
        cache.mkdir()
        image = remote/f.body["image"]["path"]
        image.parent.mkdir(parents=True)
        image.write_bytes(f.payload)
        guard = Mock()
        bound = self.bind()
        with patch.object(volumes, "remote_check", return_value=("20","0:42","remote:")), \
                patch.object(volumes, "absent", return_value=True):
            with session.admitted(bound, self.request, remote, cache,
                                  budget=8192, floor=0, guard=guard) as lease:
                self.assertEqual(lease.image, image)
                self.assertEqual(lease.record["descriptor"], self.pin["descriptor_sha256"])
                self.assertEqual(guard.call_count, 2)
            self.assertFalse((cache/".masqelec-reservation"/"lease-v1").exists())

    def test_preload_session_guard_and_cancel(self):
        f = self.fixture
        read = Mock(return_value=f.payload)
        leased = Mock(read=read)
        config = f.body["profiles"]["Amlogic-ng.arm"]
        progress = Mock()
        guard = Mock()
        self.assertEqual(volumes.preload(leased, len(f.payload), config,
                                        guard=guard, progress=progress), (4096, ()))
        progress.assert_called_once_with(4096)
        self.assertEqual(guard.call_count, 4)
        with self.assertRaisesRegex(ValueError, "CANCELLED"):
            volumes.preload(leased, len(f.payload), config, cancelled=lambda: True)
        with self.assertRaises(RuntimeError):
            volumes.preload(leased, len(f.payload), config,
                            guard=Mock(side_effect=RuntimeError))


class Bindings(TestCase):
    def setUp(self):
        self.root = "/run/masqelec-j4-" + "a"*32 + "/mount"
        self.host = "10 1 253:0 / "+self.root+" ro,nosuid,nodev,noexec - squashfs /dev/dm-0 ro"
        self.lane = "/run/masqelec-native-"+"0"*16
        self.game = "\n".join(f"{i} 1 253:0 /{name} {self.lane}/{name} ro,nosuid,nodev,noexec - squashfs /dev/dm-0 ro"
                              for i,name in ((20,"gamedata"), (21,"embedded")))
        self.descriptor = session.mount_descriptor(self.host, root=self.root, number="253:0", mount_id=10)

    def test_exact(self):
        self.assertEqual(session.bindings(self.host, self.game, self.descriptor), self.lane)

    def test_reject_alias_wrong_ro_device_nested_lane(self):
        for bad in (self.game.replace("253:0", "253:1"), self.game.replace("dm-0 ro", "dm-0 rw"),
                    self.game.replace("noexec", "exec"), self.game.replace("/embedded ", "/gamedata "),
                    self.game+"\n22 20 0:99 / "+self.lane+"/embedded/sub ro - tmpfs tmpfs ro",
                    self.game+"\n22 20 253:0 / /alias ro,nosuid,nodev,noexec - squashfs /dev/dm-0 ro"):
            with self.subTest(bad=bad), self.assertRaises(mixed.Denied):
                session.bindings(self.host, bad, self.descriptor)
        with self.assertRaises(ValueError):
            session.bindings(self.host+"\n"+self.host.replace("10 1", "11 1").replace(self.root, "/alias"),
                             self.game, self.descriptor)
