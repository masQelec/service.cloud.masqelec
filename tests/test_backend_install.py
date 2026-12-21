from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from lib import backend_install as b, backend_owner, cloud_daemon


class InstallerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / "system.d"
        self.addon = self.root / "addon"
        (self.addon / "lib").mkdir(parents=True)
        (self.addon / "lib" / "cloud_daemon.py").touch()
        self.python = self.root / "python"
        self.python.touch()
        self.unit = self.folder / b.UNIT_NAME
        self.commands = []
        self.ready = False
        self.dropin = ""
        self.root_patch = patch.object(b, "_is_root", return_value=True)
        self.root_patch.start()
        self.addCleanup(self.root_patch.stop)

    def run_systemctl(self, *args):
        self.commands.append(args)
        if args == ("daemon-reload",):
            self.ready = True
            return ""
        if args[0] == "show":
            return ("LoadState=loaded\nFragmentPath=" + str(self.unit) +
                    "\nDropInPaths=" + self.dropin + "\n") if self.ready else "LoadState=not-found\n"
        self.fail("Unexpected systemctl mutation")

    def install(self):
        return b.ensure_installed(folder=self.folder, addon=self.addon,
                                  python=self.python, run=self.run_systemctl)

    def test_registration_is_idempotent_and_does_not_activate(self):
        self.assertEqual(self.install(), "BACKEND_UNIT_READY")
        self.assertEqual(self.unit.read_bytes(), b.UNIT)
        self.assertEqual(self.unit.stat().st_mode & 0o777, 0o644)
        self.assertEqual(self.install(), "BACKEND_UNIT_READY")
        self.assertEqual(self.commands.count(("daemon-reload",)), 1)
        self.assertTrue(all(c[0] in ("show", "daemon-reload") for c in self.commands))
        self.assertIn(b"--gaming-ipc --start-if-selected", b.UNIT)
        self.assertNotIn(b"PartOf=kodi.service", b.UNIT)
        self.assertNotIn(b"BindsTo=kodi.service", b.UNIT)

    def test_operator_unit_is_not_overwritten(self):
        self.folder.mkdir(mode=0o755)
        self.unit.write_bytes(b"custom")
        self.unit.chmod(0o644)
        self.assertEqual(self.install(), "BLOCKED_BACKEND_UNIT_CONFLICT")
        self.assertEqual(self.unit.read_bytes(), b"custom")
        self.assertEqual(self.commands, [])

    def test_symlink_refused(self):
        self.folder.mkdir(mode=0o755)
        target = self.root / "target"
        target.write_bytes(b.UNIT)
        self.unit.symlink_to(target)
        self.assertTrue(self.install().startswith("BLOCKED_"))
        self.assertEqual(self.commands, [])
        self.assertEqual(target.read_bytes(), b.UNIT)

    def test_missing_source_no_writes(self):
        (self.addon / "lib" / "cloud_daemon.py").unlink()
        self.assertEqual(self.install(), "BLOCKED_BACKEND_SOURCE")
        self.assertFalse(self.folder.exists())

    def test_unknown_dropin_blocks_verification(self):
        self.assertEqual(self.install(), "BACKEND_UNIT_READY")
        self.dropin = "/custom/override.conf"
        self.assertEqual(self.install(), "BLOCKED_BACKEND_UNIT_UNVERIFIED")
        self.assertEqual(self.unit.read_bytes(), b.UNIT)

    def test_unit_elsewhere_refused(self):
        def existing(*args):
            return "LoadState=loaded\nFragmentPath=/etc/systemd/system/custom.service\nDropInPaths=\n"
        self.assertEqual(b.ensure_installed(folder=self.folder, addon=self.addon,
                         python=self.python, run=existing), "BLOCKED_BACKEND_UNIT_CONFLICT")
        self.assertFalse(self.unit.exists())

    def test_unselected_start_does_not_create_daemon(self):
        profile = self.root / "profile"
        with patch("sys.argv", ["cloud_daemon", "--profile", str(profile), "--start-if-selected"]), \
                patch.object(cloud_daemon, "Daemon") as daemon, \
                patch("builtins.print"):
            cloud_daemon.main()
            daemon.assert_not_called()
        self.assertEqual(backend_owner.selected(profile / "scheduler-v1"), backend_owner.ADDON)

    def test_unprivileged_no_writes(self):
        with patch.object(b, "_is_root", return_value=False):
            self.assertEqual(self.install(), "BLOCKED_BACKEND_PRIVILEGE")
        self.assertFalse(self.folder.exists())


if __name__ == "__main__":
    unittest.main()
