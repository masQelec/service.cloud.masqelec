import sys
import types
import shutil
import hashlib
import tempfile
import unittest
import zipfile

from pathlib import Path
from unittest.mock import patch


# Only the real catalog code and ZIP validation are exercised.
# All network operations and Kodi integrations are synthetic.

def stub(name, **values):

    module = types.ModuleType(name)

    module.__dict__.update(values)

    sys.modules[name] = module

    return module


def noop(*args, **kwargs):
    pass


stub("xbmc")

stub(
    "lib.log_utils",
    write_log=noop,
    state=noop,
    exception=noop
)

stub(
    "lib.utils",
    cb_should_run=lambda *_: True,
    cb_should_log_cooldown=lambda *_: False,
    cb_note_failure=noop,
    cb_note_success=noop,
    metrics_note=noop,
    _sha256=lambda path:
        hashlib.sha256(Path(path).read_bytes()).hexdigest()
)

stub(
    "lib.constants",
    CLOUD_RAW_BASE="https://example.invalid"
)

stub("lib.master_catalog_safety")
stub("lib.catalog_workspace")

from lib import core_catalog as catalog
from lib import catalog_safety


class CatalogRecoveryTests(unittest.TestCase):

    def setUp(self):

        temp = tempfile.TemporaryDirectory()

        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name)

        self.movies = self.root / "videos"
        self.series = self.root / "tvshows"

        self.movies.mkdir()
        self.series.mkdir()

        self.version = self.root / "state/catalog.version"
        self.version.parent.mkdir()

        self.tmp = self.root / "tmp"

        self.fixture = self.root / "fixture"

        (self.fixture / "videos").mkdir(parents=True)
        (self.fixture / "tvshows").mkdir()

        self.contents = {
            "videos/film.strm": b"/storage/.mnt/videos/1/test.mkv\n",
            "tvshows/episode.strm": b"/storage/.mnt/tvshows/2/test.mkv\n",
        }

        for name, data in self.contents.items():
            (self.fixture / name).write_bytes(data)

        digest, count = catalog_safety.compute_catalog_hash(
            self.fixture
        )

        self.remote = (
            f"{digest} "
            f"utc=2026-12-13T00:00:00Z "
            f"strm_files={count}"
        )

        self.archive = self.root / "catalog.zip"

        with zipfile.ZipFile(self.archive, "w") as archive:

            for name in self.contents:

                archive.write(
                    self.fixture / name,
                    name
                )

        self.downloads = 0

        self.enterContext(patch.multiple(
            catalog,
            MOVIES_DIR=str(self.movies),
            TV_DIR=str(self.series),
            LOCAL_VER_PATH=str(self.version),
            TMP_DIR=str(self.tmp),
            TMP_ZIP=str(self.tmp / "catalog.zip"),
            STAGING_DIR=str(self.tmp / "staging"),
            LOCK_PATH=str(self.root / "catalog.lock"),
            _http_get_text=lambda *_: self.remote,
            _http_download=self.download,
        ))

    def download(self, url, target):

        self.downloads += 1

        shutil.copyfile(
            self.archive, target
        )

    def sync(self, bootstrap=True, idle=True):

        return catalog.sync_catalog_https(
            bootstrap=bootstrap,
            can_apply=lambda: idle
        )

    def assert_complete(self):

        for name, data in self.contents.items():

            self.assertEqual(
                (self.root / name).read_bytes(),
                data
            )

        self.assertEqual(
            self.version.read_text().strip(),
            self.remote
        )

        self.assertFalse(
            catalog._bootstrap_pending()
        )

    def test_both_empty(self):

        self.assertTrue(self.sync())

        self.assert_complete()

    def test_equal_version_repair(self):

        self.version.write_text(self.remote)

        self.assertTrue(self.sync())

        self.assert_complete()

    def test_both_present_no_network(self):

        self.assertTrue(self.sync())

        downloads = self.downloads

        self.assertFalse(self.sync())

        self.assertEqual(self.downloads, downloads)

    def test_missing_movies_with_old_series(self):

        old = self.series / "old.strm"

        old.write_text("obsolete")

        self.version.write_text(self.remote)

        self.sync()

        self.assertTrue(old.exists())

        self.assertTrue(
            (self.movies / "film.strm").exists()
        )

        self.assertTrue(
            catalog._bootstrap_pending()
        )

        self.sync(bootstrap=False)

        self.assertFalse(old.exists())

        self.assert_complete()

    def test_missing_series_with_old_movies(self):

        old = self.movies / "old.strm"

        old.write_text("obsolete")

        self.version.write_text(self.remote)

        self.sync()

        self.assertTrue(old.exists())

        self.assertTrue(
            (self.series / "episode.strm").exists()
        )

        self.assertTrue(
            catalog._bootstrap_pending()
        )

    def test_older_version_rejected(self):

        self.version.write_text(
            self.remote.replace(
                "2026-12-13", "2026-12-14"
            )
        )

        self.assertFalse(self.sync())

        self.assertEqual(self.downloads, 0)
        self.assertEqual(list(self.movies.iterdir()), [])

    def test_invalid_archive_preserves_existing_files(self):

        old = self.movies / "old.strm"

        old.write_text("existing")

        self.archive.write_bytes(b"not a zip")

        self.assertFalse(self.sync())

        self.assertEqual(old.read_text(), "existing")

        self.assertFalse(self.version.exists())

    def test_activity_before_download(self):

        self.assertFalse(
            self.sync(idle=False)
        )

        self.assertEqual(self.downloads, 0)

    def test_symlink_root_rejected(self):

        self.movies.rmdir()

        outside = self.root / "outside"

        outside.mkdir()

        self.movies.symlink_to(
            outside, target_is_directory=True
        )

        self.assertFalse(self.sync())

        self.assertEqual(self.downloads, 0)
        self.assertEqual(list(outside.iterdir()), [])

    def test_interruption_after_partial_copy(self):

        original_copy = catalog._bootstrap_copy
        calls = 0

        def interrupted(src, dst):

            nonlocal calls

            calls += 1

            if calls == 2:
                raise OSError("synthetic interruption")

            return original_copy(src, dst)

        with patch.object(
            catalog,
            "_bootstrap_copy",
            interrupted
        ):

            self.assertFalse(self.sync())

        self.assertTrue(
            catalog._bootstrap_pending()
        )

        self.assertFalse(self.version.exists())

        self.sync()

        self.assert_complete()

    def test_interruption_before_version_commit(self):

        with patch.object(
            catalog,
            "_write_local_version",
            side_effect=OSError("synthetic interruption")
        ):

            self.assertFalse(self.sync())

        self.assertTrue(
            (self.movies / "film.strm").exists()
        )

        self.assertTrue(
            (self.series / "episode.strm").exists()
        )

        self.assertTrue(
            catalog._bootstrap_pending()
        )

        self.sync()

        self.assert_complete()

    def test_no_guard_no_recovery(self):

        self.assertFalse(
            catalog.sync_catalog_https(bootstrap=True)
        )

        self.assertEqual(self.downloads, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
