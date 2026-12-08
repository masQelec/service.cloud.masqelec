import http.client
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from lib import pvr_playlist as playlist, tvheadend_version as version
from test_pvr_playlist import BASE, TEMPLATE


def reported(value):
    return "4.3-g3au-a4a1ce5e ~ LibreELEC Tvh-addon v" + value


class VersionSelection(unittest.TestCase):
    def test_numeric_version_boundaries(self):
        for item, expected in {
            "21.2.13": "traditional", "21.3.9": "traditional",
            "21.3.13": "traditional", "21.3.14": "traditional", "21.3.15": "traditional",
            "21.3.19": "traditional", "21.3.20": "hls",
            "21.10.0": "hls", "21.3.19.2": "traditional", "22.0.0": "traditional",
        }.items():
            with self.subTest(item=item):
                self.assertEqual(version.playlist_variant("21", item, reported(item)), expected)

    def test_explicit_major_and_unrecognized_versions(self):
        for branch in ("19", "20", "22"):
            self.assertEqual(version.playlist_variant(branch, "21.3.14", "21.3.14"), "traditional")
        for installed, running in [
            ("21.3.14", reported("21.3.13")), ("21.3.14", "unknown"),
            ("21.3.14", None), ("21.03.14", "21.3.14"),
            ("21.3.14-rc1", reported("21.3.14-rc1")),
            ("21.3.14", reported("21.3.14+vendor")),
        ]:
            with self.subTest(installed=installed,running=running):
                with self.assertRaises(version.VersionError):
                    version.playlist_variant("21", installed, running)


class PlaylistTransition(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"playlist.m3u"
        self.credentials = self.path.with_name("user")
        self.credentials.write_text('USER_CODE="user"\nPASS_CODE="pass"\n')
        self.hls = TEMPLATE.replace(".ts", ".m3u8")
        self.fetch = Mock(side_effect=lambda base,variant="traditional": TEMPLATE if variant=="traditional" else self.hls)

    def update(self, variant, guard=None):
        return playlist.update(BASE, playlist=self.path, credentials=self.credentials, fetch=self.fetch, variant=variant, before_install=guard)

    def test_transitions_keep_same_path_and_metadata(self):
        self.update("traditional")
        reference = self.path.read_bytes()
        self.assertEqual(self.update("hls")["status"], "UPDATED")
        self.assertEqual(playlist.metadata(self.path.read_bytes()), playlist.metadata(reference))
        self.assertTrue(playlist.has_hls(self.path.read_bytes()))
        inode = self.path.stat().st_ino
        guard = Mock()
        self.assertEqual(self.update("hls", guard)["status"], "UNCHANGED")
        self.assertEqual(self.path.stat().st_ino, inode)
        guard.assert_not_called()
        self.assertEqual(self.update("traditional")["status"], "UPDATED")
        self.assertEqual(self.path.read_bytes(), reference)

    def test_rejects_replaced_cuid_changed_metadata_and_incomplete_hls(self):
        self.update("traditional")
        reference = self.path.read_bytes()
        for candidate in (
            self.hls.replace('CUID="242"', 'CUID="241"'),
            self.hls.replace('tvg-chno="2"', 'tvg-chno="3"'),
            self.hls.replace('Channel B', 'Other channel'),
            "\n".join(self.hls.splitlines()[:3]),
            "#EXTM3U\n",
            self.hls.replace("/2.m3u8", "/1.m3u8"),
            self.hls.replace('CUID="243"', 'CUID="242"'),
        ):
            with self.subTest(candidate=candidate.splitlines()[0]):
                with patch.object(self,"hls",candidate):
                    with self.assertRaises(playlist.PlaylistError):
                        self.update("hls")
                self.assertEqual(self.path.read_bytes(), reference)

    def test_url_refresh_uses_installed_hls_identity_after_native_transition(self):
        self.hls = self.hls.replace('CUID="242"', 'CUID="910"')
        installed, _ = playlist.render_playlist(self.hls, playlist.read_credentials(self.credentials))
        self.path.write_bytes(installed)
        self.hls = self.hls.replace("/1.m3u8", "/101.m3u8")
        self.assertEqual(self.update("hls")["status"], "UPDATED")
        self.assertEqual(playlist.metadata(self.path.read_bytes()), playlist.metadata(installed))
        self.assertEqual(self.update("hls")["status"], "UNCHANGED")

    def test_installed_hls_does_not_authorize_another_identity_change(self):
        self.hls = self.hls.replace('CUID="242"', 'CUID="910"')
        installed, _ = playlist.render_playlist(self.hls, playlist.read_credentials(self.credentials))
        self.path.write_bytes(installed)
        self.hls = self.hls.replace('CUID="910"', 'CUID="920"')
        with self.assertRaisesRegex(playlist.PlaylistError, "HLS_PLAYLIST_METADATA_MISMATCH"):
            self.update("hls")
        self.assertEqual(self.path.read_bytes(), installed)

    def test_downgrade_refuses_to_change_incompatible_metadata(self):
        self.update("hls")
        previous = self.path.read_bytes().replace(b'Channel B', b'Other')
        self.path.write_bytes(previous)
        with self.assertRaisesRegex(playlist.PlaylistError,"UNSAFE_PLAYLIST_DOWNGRADE"):
            self.update("traditional")
        self.assertEqual(self.path.read_bytes(),previous)

    def test_http_and_write_failures_preserve_last_known_good(self):
        self.update("traditional")
        old = self.path.read_bytes()
        for error in (HTTPError(None,404,"",None,None), HTTPError(None,503,"",None,None),
                      TimeoutError(), http.client.IncompleteRead(b'')):
            with self.subTest(error=type(error).__name__):
                self.fetch.side_effect = [TEMPLATE,error]
                with self.assertRaises(type(error)):
                    self.update("hls")
                self.assertEqual(self.path.read_bytes(),old)
        self.fetch.side_effect = [TEMPLATE,self.hls]
        with patch.object(playlist.os,"replace",side_effect=OSError):
            with self.assertRaises(OSError):
                self.update("hls")
        self.assertEqual(self.path.read_bytes(),old)

    def test_fresh_install_bootstraps_traditional_when_hls_not_available(self):
        self.fetch.side_effect = [TEMPLATE, TimeoutError()]
        self.assertEqual(self.update("hls")["fallback"],"HLS_UNAVAILABLE")
        self.assertFalse(playlist.has_hls(self.path.read_bytes()))

    def test_version_change_during_download_blocks_atomic_replace(self):
        self.update("traditional")
        old = self.path.read_bytes()
        with self.assertRaises(version.VersionError):
            self.update("hls", Mock(side_effect=version.VersionError("changed")))
        self.assertEqual(self.path.read_bytes(),old)

    def test_response_declared_length_catches_structurally_complete_prefix(self):
        response = Mock()
        response.getcode.return_value = 200
        response.geturl.return_value = BASE + "/pvr/playlist_HLS.m3u"
        response.read.return_value = self.hls.encode()
        response.headers = {"Content-Length": str(len(self.hls)+20)}
        from contextlib import nullcontext
        with self.assertRaisesRegex(playlist.PlaylistError, "INCOMPLETE_PLAYLIST_DOWNLOAD"):
            playlist.download_template(BASE, opener=lambda *a, **k: nullcontext(response), variant="hls")
