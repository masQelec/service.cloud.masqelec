# -*- coding: utf-8 -*-

import importlib.util
import os
import sys
import tempfile
import threading
import types
import unittest

from pathlib import Path
from unittest.mock import Mock, patch

import lib

ROOT = Path(__file__).resolve().parents[1] / "service.cloud.masqelec"


class CloudLogRuntimeTests(unittest.TestCase):

    def setUp(self):

        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)

        self.root = Path(self.temporary.name)

        xbmc = types.ModuleType("xbmc")
        xbmc.LOGDEBUG = 0
        xbmc.LOGINFO = 1
        xbmc.LOGWARNING = 2
        xbmc.LOGERROR = 4
        xbmc.log = Mock()

        gui = types.ModuleType("xbmcgui")
        gui.NOTIFICATION_INFO = "info"

        vfs = types.ModuleType("xbmcvfs")
        vfs.translatePath = lambda value: value
        vfs.exists = os.path.exists
        vfs.mkdirs = os.makedirs

        utils = types.ModuleType("lib.utils")
        utils.ADDON_ID = "service.cloud.masqelec"
        utils.ADDON_NAME = "Cloud masQelec"

        utils.addon = Mock()
        utils.addon.getAddonInfo.return_value = str(self.root)
        utils.addon.getSettingBool.return_value = True

        mocks = patch.dict(sys.modules, {
            "xbmc": xbmc,
            "xbmcgui": gui,
            "xbmcvfs": vfs,
            "lib.utils": utils,
        })

        mocks.start()
        self.addCleanup(mocks.stop)

        parent = patch.object(
            lib, "utils", utils, create=True
        )

        parent.start()
        self.addCleanup(parent.stop)

        spec = importlib.util.spec_from_file_location(
            "cloud_log_runtime_test",
            ROOT / "lib/log_utils.py",
        )

        self.logs = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.logs)

        self.active = Path(self.logs.LOG_FILE)
        self.xbmc = xbmc
        self.utils = utils

    def test_debug_excluded_from_cloud_log(self):

        self.logs.write_log("DEBUG_MESSAGE", "DEBUG")

        self.assertFalse(self.active.exists())

        self.logs.write_log("INFO_MESSAGE")

        self.assertNotIn(
            "DEBUG_MESSAGE", self.active.read_text()
        )

        self.assertIn(
            "INFO_MESSAGE", self.active.read_text()
        )

    def test_kodi_log_levels(self):

        for level, expected in (
            ("DEBUG", 0),
            ("INFO", 1),
            ("WARNING", 2),
            ("ERROR", 4),
        ):

            self.assertEqual(
                self.logs.kodi_loglevel(level),
                expected,
            )

    def test_concurrent_writes(self):

        self.active.write_text("OLD_SESSION\n")

        def writer(index):

            for number in range(100):

                self.logs.write_log(
                    f"THREAD={index} MESSAGE={number}"
                )

        threads = [
            threading.Thread(
                target=writer, args=(i,)
            )
            for i in range(8)
        ]

        for thread in threads:
            thread.start()

        for thread in threads:
            thread.join()

        lines = self.active.read_text().splitlines()

        self.assertEqual(len(lines), 800)

        self.assertEqual(
            len({
                line.split("THREAD=", 1)[1]
                for line in lines
            }),
            800,
        )

        self.assertNotIn(
            "OLD_SESSION", self.active.read_text()
        )

    def test_snapshot_is_stable(self):

        self.logs.write_log("BEFORE")

        snapshot = Path(
            self.logs.create_log_snapshot()
        )

        self.addCleanup(snapshot.unlink)

        before = snapshot.read_bytes()

        self.logs.write_log("AFTER")

        self.assertEqual(
            snapshot.read_bytes(), before
        )

        self.assertIn(
            b"AFTER", self.active.read_bytes()
        )

        self.assertEqual(
            snapshot.stat().st_mode & 0o777,
            0o600,
        )

    def test_missing_log_returns_none(self):

        self.assertIsNone(
            self.logs.create_log_snapshot()
        )

    def test_disabled_file_logging(self):

        self.utils.addon.getSettingBool.return_value = False

        self.logs.write_log("NOT_PERSISTED")

        self.assertFalse(self.active.exists())

        self.xbmc.log.assert_called_once()


if __name__ == "__main__":
    unittest.main()
