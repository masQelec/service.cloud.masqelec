"""Focused C07-C1 and local administrative inventory checks."""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, Mock, mock_open, patch

from lib.gaming_cache import CacheSpaceError, GamingCache
from lib.gaming_inventory import InventoryJournal, RemoteProof
from lib.gaming_resources import Resource
from tools import gaming_ubuntu_mount


def resource(name, payload):
    return Resource(name, len(payload), hashlib.sha256(payload).hexdigest())


class PersistentCacheTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        self.personal = home / "personal"
        self.personal.mkdir()
        (self.personal / "save.dat").write_bytes(b"permanent")
        self.cache = GamingCache(home, self.personal, max_bytes=8, reserve_bytes=0)
        self.a = resource("roms/gba/one.gba", b"aaa")
        self.b = resource("bios/gba.bin", b"bbb")
        self.c = resource("ports_scripts/port.sh", b"ccc")
        self.payload = {self.a.path: b"aaa", self.b.path: b"bbb", self.c.path: b"ccc"}
        self.fetch = Mock(side_effect=lambda path: iter((self.payload[path],)))

    def test_exact_dependencies_cache_hits_and_saves_outside_views(self):
        view = self.cache.prepare("boot", "game", [self.a, self.b], self.fetch)
        self.assertEqual((view / self.a.path).read_bytes(), b"aaa")
        self.assertEqual((view / self.b.path).read_bytes(), b"bbb")
        self.assertEqual([each.args[0] for each in self.fetch.call_args_list], [self.a.path, self.b.path])
        self.fetch.reset_mock()
        self.cache.prepare("boot", "same-content", [self.a], self.fetch)
        self.fetch.assert_not_called()
        self.assertTrue(self.cache.release("boot", "game"))
        self.assertTrue(self.cache.release("boot", "same-content"))
        self.assertEqual((self.personal / "save.dat").read_bytes(), b"permanent")

    def test_lru_respects_pins_and_ownership(self):
        self.cache.prepare("boot", "game", [self.a, self.b], self.fetch)
        with self.assertRaises(CacheSpaceError):
            self.cache.prepare("boot", "other", [self.c], self.fetch)
        self.assertEqual(self.fetch.call_count, 2)
        with self.assertRaises(ValueError):
            self.cache.release("oldboot", "game")
        self.cache.release("boot", "game")
        view = self.cache.prepare("boot", "port", [self.c], self.fetch)
        self.assertEqual((view / self.c.path).read_bytes(), b"ccc")
        self.assertEqual(len([p for p in self.cache.objects.iterdir()]), 2)
        self.assertEqual((self.personal / "save.dat").read_bytes(), b"permanent")

    def test_failed_or_interrupted_download_does_not_activate(self):
        def interrupted(path):
            yield self.payload[path][:1]
            raise OSError("offline")

        with self.assertRaises(OSError):
            self.cache.prepare("boot", "game", [self.a], interrupted)
        self.assertFalse((self.cache.sessions / "game").exists())
        self.assertEqual(list(self.cache.objects.iterdir()), [])
        with self.assertRaises(ValueError):
            self.cache.prepare("boot", "game", [self.a], lambda _: [b"bad"])
        self.assertFalse((self.cache.sessions / "game").exists())
        view = self.cache.prepare("boot", "game", [self.a], self.fetch)
        self.assertEqual((view / self.a.path).read_bytes(), b"aaa")

    def test_port_workspace_and_interrupted_staging_remain_separate(self):
        chosen_by_consumer = self.personal / "existing-native-location" / "port"
        workspace = self.cache.port_workspace(chosen_by_consumer)
        (workspace / "options.ini").write_bytes(b"persistent")
        (self.cache.objects / ".download-abandoned").write_bytes(b"partial")
        staging = self.cache.sessions / ".stage-abandoned"
        staging.mkdir(mode=0o700)
        self.cache.prepare("boot", "port", [self.c], self.fetch)
        self.assertFalse((self.cache.objects / ".download-abandoned").exists())
        self.assertFalse(staging.exists())
        self.cache.release("boot", "port")
        self.cache.clean()
        self.assertEqual((workspace / "options.ini").read_bytes(), b"persistent")
        with self.assertRaises(ValueError):
            self.cache.port_workspace(self.cache.root / "wrong")

    def test_reserve_and_path_guards(self):
        with patch("lib.gaming_cache.shutil.disk_usage", return_value=type("Disk", (), {"free": 2})()):
            with self.assertRaises(CacheSpaceError):
                self.cache.prepare("boot", "game", [self.a], self.fetch)
        self.fetch.assert_not_called()
        for path in ("roms/../saves", "saves/personal", "ports_scripts/../../outside", "roms/gba/a%2Fb"):
            with self.assertRaises(ValueError):
                resource(path, b"x")
        with self.assertRaises(ValueError):
            GamingCache(self.cache.root.parent, self.cache.root / "personal", max_bytes=8, reserve_bytes=0)


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.journal = InventoryJournal(self.home)
        self.script = resource("ports_scripts/port.sh", b"synthetic script")

    def test_pending_requires_remote_digest_and_confirmed_removal(self):
        intent = self.journal.record("port", "add", self.script.path,
                                     size=self.script.size, sha256=self.script.sha256)
        lookup = Mock(return_value=RemoteProof("present", self.script.size, self.script.sha256))
        self.assertFalse(self.journal.confirm("port", intent, quiet=False, probe=lookup))
        lookup.assert_not_called()
        self.assertFalse(self.journal.confirm("port", intent, quiet=True,
                                              probe=lambda _: RemoteProof("present", self.script.size, "1"*64)))
        self.assertEqual(self.journal.confirmed_since(0)["operations"], [])
        restarted = InventoryJournal(self.home)
        self.assertTrue(restarted.confirm("port", intent, quiet=True, probe=lookup))
        lookup.assert_called_once_with(self.script.path)
        removed = restarted.record("port", "remove", self.script.path)
        self.assertFalse(restarted.confirm("port", removed, quiet=True, probe=lambda _: RemoteProof("offline")))
        self.assertTrue(restarted.confirm("port", removed, quiet=True, probe=lambda _: RemoteProof("absent")))
        self.assertEqual([change["operation"] for change in restarted.confirmed_since(0)["operations"]],
                         ["add", "remove"])

    def test_newer_intent_is_not_acknowledged_by_old_probe(self):
        old = self.journal.record("port", "add", self.script.path, size=self.script.size, sha256=self.script.sha256)

        def lookup(_):
            self.journal.record("port", "remove", self.script.path)
            return RemoteProof("present", self.script.size, self.script.sha256)

        self.assertFalse(self.journal.confirm("port", old, quiet=True, probe=lookup))
        self.assertEqual(self.journal.confirmed_since(0)["operations"], [])


class UbuntuStopTests(unittest.TestCase):
    @patch.object(gaming_ubuntu_mount.subprocess, "run")
    @patch.object(gaming_ubuntu_mount, "pending")
    def test_stop_refuses_queued_writes(self, pending, run):
        pending.return_value = {"uploadsQueued": 1, "uploadsInProgress": 0, "erroredFiles": 0, "outOfSpace": False}
        with self.assertRaises(ValueError):
            gaming_ubuntu_mount.safe_stop()
        run.assert_not_called()

    @patch.object(gaming_ubuntu_mount, "mount_present", return_value=False)
    @patch.object(gaming_ubuntu_mount.subprocess, "run")
    @patch.object(gaming_ubuntu_mount, "pending")
    def test_safe_stop_has_no_force_or_lazy_unmount(self, pending, run, _):
        pending.return_value = {"uploadsQueued": 0, "uploadsInProgress": 0, "erroredFiles": 0, "outOfSpace": False}
        gaming_ubuntu_mount.safe_stop()
        commands = [call.args[0] for call in run.call_args_list]
        self.assertEqual(commands[0], ["/usr/bin/fusermount3", "-u", str(gaming_ubuntu_mount.MOUNT)])
        self.assertEqual(commands[1], ["systemctl", "--user", "stop", "gaming-cloud.service"])


class UbuntuRecoveryTests(unittest.TestCase):
    def test_recognizes_native_and_hashed_crypt_fuse_sources(self):
        def mounted(kind, source):
            line = f"42 11 0:44 / {gaming_ubuntu_mount.MOUNT} rw - {kind} {source} rw\n"
            with patch.object(Path, "open", mock_open(read_data=line)):
                return gaming_ubuntu_mount.mount_present(require_rclone=True)

        self.assertTrue(mounted("fuse.rclone", "gaming_crypt:"))
        self.assertTrue(mounted("fuse.rclone", "gaming_crypt{CRxLd}:"))
        self.assertFalse(mounted("fuse.rclone", "other{CRxLd}:"))
        self.assertFalse(mounted("fuse.example", "gaming_crypt:"))

    def test_metadata_distinguishes_pending_clean_and_unknown(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory)
            self.assertEqual(0, gaming_ubuntu_mount.cached_writes(cache))
            root = cache / "vfsMeta"
            root.mkdir()
            record = root / "fixture"
            record.write_text('{"Dirty": false}')
            self.assertEqual(0, gaming_ubuntu_mount.cached_writes(cache))
            record.write_text('{"Dirty": true}')
            self.assertEqual(1, gaming_ubuntu_mount.cached_writes(cache))
            record.write_text('{"Dirty":')
            self.assertIsNone(gaming_ubuntu_mount.cached_writes(cache))

    def supervise(self, *, dirty, mounted, returncode):
        child = MagicMock(returncode=returncode)
        child.__enter__.return_value = child
        child.poll.side_effect = [None] * len(mounted) + [returncode]
        with (patch.object(gaming_ubuntu_mount.subprocess, "Popen", return_value=child) as popen,
              patch.object(gaming_ubuntu_mount.signal, "signal"),
              patch.object(gaming_ubuntu_mount, "cached_writes", side_effect=dirty),
              patch.object(gaming_ubuntu_mount, "mount_present", side_effect=mounted),
              patch.object(gaming_ubuntu_mount.subprocess, "run") as unmount,
              patch.object(gaming_ubuntu_mount, "notify_systemd") as notify):
            result = gaming_ubuntu_mount.supervise(["fixture"], {}, 7, "socket")
        popen.assert_called_once_with(["fixture"], env={}, pass_fds=(7,))
        return result, [call.args[1] for call in notify.call_args_list], unmount

    def test_extends_dirty_start_and_reports_ready_only_after_fuse(self):
        code, messages, unmount = self.supervise(dirty=[2, 1, 0], mounted=[False, False, True], returncode=0)
        self.assertEqual(0, code)
        unmount.assert_not_called()
        self.assertTrue(messages[0].startswith("EXTEND_TIMEOUT_USEC="))
        self.assertEqual("STATUS=Starting (waiting for FUSE)", messages[1])
        self.assertEqual("READY=1\nSTATUS=Mounted (FUSE)", messages[2])

    def test_reports_early_exit_as_failure_with_no_ready_or_extension(self):
        code, messages, unmount = self.supervise(dirty=[0, 0], mounted=[False], returncode=0)
        self.assertEqual(1, code)
        unmount.assert_not_called()
        self.assertEqual(["STATUS=Starting (waiting for FUSE)",
                          "STATUS=rclone exited before FUSE readiness"], messages)

    def test_removes_only_the_orphaned_fuse_after_a_child_failure(self):
        code, messages, unmount = self.supervise(dirty=[0], mounted=[True, True], returncode=-9)
        self.assertEqual(-9, code)
        self.assertEqual(["READY=1\nSTATUS=Mounted (FUSE)"], messages)
        unmount.assert_called_once_with(["/usr/bin/fusermount3", "-u", str(gaming_ubuntu_mount.MOUNT)], check=False)
