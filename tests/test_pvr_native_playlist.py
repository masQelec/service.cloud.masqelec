import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from lib import pvr_native_playlist as native
from lib import pvr_playlist as playlist

from test_pvr_playlist import BASE, TEMPLATE


NETWORK = "1" * 32
TARGET = TEMPLATE.replace(".ts", ".m3u8").replace('CUID="242"', 'CUID="260"')


class NativePlaylistTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.playlist = self.root / "playlist.m3u"
        self.credentials = self.root / "credentials"
        self.credentials.write_text('USER_CODE="test-user"\nPASS_CODE="test-pass"\n')
        credentials = playlist.read_credentials(self.credentials)
        self.original = playlist.render_playlist(TEMPLATE, credentials)[0]
        self.target = playlist.render_playlist(TARGET, credentials)[0]
        self.playlist.write_bytes(self.original)
        self.approval = self.root / "approval"
        self.receipt = self.root / "receipt"
        self.marker = self.root / "input/iptv/networks" / NETWORK / ".playlist-transition"
        self.marker.parent.mkdir(parents=True)
        self.plan = {
            "schema": 1, "network": NETWORK,
            "old_sha256": native.digest(self.original),
            "hls_template_sha256": native.digest(TARGET.encode()),
            "transport_origin": "http://example.org", "restart_until": 100,
            "identity_changes": {"add": [], "remove": [], "add_channels": [], "retire_channels": []},
            "kodi": {"present": ["Channel A"], "absent": ["Retired"], "groups": ["Managed"]},
        }
        native.write_receipt(self.approval, self.plan)
        self.preview = dict(revision="a" * 64, matched=2, ambiguous=0, unresolved_cuid=0,
                            active_removals=0, pending_dvr_removals=0, unmatched_new=0, unmatched_old=0)
        self.fetch = Mock(return_value=TARGET)
        self.idle = Mock(return_value=True)
        self.restart = Mock()
        self.post = Mock(side_effect=self.native_post)
        self.recheck = Mock()
        self.rpc = Mock(side_effect=self.kodi_rpc)

    def kodi_rpc(self, method, **kwargs):

        if method == "PVR.GetProperties":
            return True, {"available": True}, None

        if method == "PVR.GetChannels":
            field = "channels"
            rows = [{"label": "Channel A"}]

        elif method == "PVR.GetChannelGroups":
            field = "channelgroups"
            rows = [{"label": "Managed"}]

        else:
            raise AssertionError(method)

        return True, {
            field: rows,
            "limits": {
                "start": 0,
                "end": len(rows),
                "total": len(rows),
            },
        }, None

    def api_get(self, endpoint, **kwargs):
        self.assertEqual(endpoint, "mpegts/network/grid")
        return True, 200, {"total": 1, "entries": [
            {"uuid": NETWORK, "url": "file://" + str(self.playlist)}
        ]}, ""

    def native_post(self, endpoint, form):
        self.assertEqual(form["uuid"], NETWORK)
        self.assertEqual(form["playlist"].encode(), self.target)
        if endpoint.endswith("/preview_playlist"):
            return True, 200, json.dumps(self.preview)
        self.assertEqual(form["revision"], self.preview["revision"])
        self.assertEqual(json.loads(form["identity_changes"]), self.plan["identity_changes"])
        self.assertTrue(self.receipt.exists())
        self.marker.touch()
        return True, 200, '{"status":"restart_required"}'

    def run_step(self, version="21.3.20", now=10, branch="21"):
        return native.coordinate(
            branch, ("hls", {"version": version, "binary_sha256": "b" * 64}, 123), BASE,
            api_get=self.api_get, post=self.post, idle=self.idle,
            restart=self.restart, rpc=self.rpc, recheck=self.recheck,
            approval=self.approval, receipt=self.receipt, config=self.root,
            playlist=self.playlist, credentials=self.credentials, fetch=self.fetch, now=lambda: now,
        )

    def test_version_gate_and_ordinary_maintenance(self):
        for version in ("21.2.13", "21.3.14", "22.3.15"):
            self.assertIsNone(self.run_step(version))
        self.assertIsNone(self.run_step(branch="20"))
        self.approval.unlink()
        self.assertIsNone(self.run_step("21.3.19"))
        self.fetch.assert_not_called()
        self.restart.assert_not_called()

    def test_activity_before_stage_and_after_stage(self):
        self.idle.return_value = False
        self.assertEqual(self.run_step()["status"], "DEFERRED_NATIVE_PLAYLIST_ACTIVITY")
        self.post.assert_not_called()
        self.idle.side_effect = [True, True, False]
        self.assertEqual(self.run_step()["status"], "DEFERRED_NATIVE_PLAYLIST_ACTIVITY")
        self.assertTrue(self.marker.exists())
        self.restart.assert_not_called()
        self.idle.side_effect = None
        self.idle.return_value = True
        self.assertEqual(self.run_step()["status"], "DEFERRED_NATIVE_PLAYLIST_RECOVERY")
        self.restart.assert_called_once()
        self.assertEqual(self.playlist.read_bytes(), self.original)

    def test_restart_once_and_convergence_after_recovery(self):
        self.assertEqual(self.run_step()["status"], "DEFERRED_NATIVE_PLAYLIST_RECOVERY")
        self.assertEqual(native.read_private(self.receipt)["phase"], "restart_attempted")
        self.assertEqual(self.run_step()["status"], "DEFERRED_NATIVE_PLAYLIST_RECOVERY")
        self.restart.assert_called_once()
        self.marker.unlink()
        self.playlist.write_bytes(self.target)  # Simulate the native journal replay.
        with patch.object(native.pvr_playlist_convergence, "check", side_effect=["PENDING", "CONVERGED", "CONVERGED"]):
            self.assertEqual(self.run_step()["status"], "DEFERRED_NATIVE_PLAYLIST_CONVERGENCE")
            with patch.object(native, "kodi_converged", return_value=False):
                self.assertEqual(self.run_step()["status"], "DEFERRED_KODI_CONVERGENCE")
            self.assertEqual(self.run_step()["status"], "UPDATED")
        self.assertFalse(self.receipt.exists())
        self.assertEqual(self.run_step()["status"], "UNCHANGED")
        self.assertEqual(self.post.call_count, 2)
        self.restart.assert_called_once()

    def test_preview_conflict_keeps_existing_guard(self):
        self.preview["reason"] = "conflicting_transport_evidence"
        with self.assertRaisesRegex(playlist.PlaylistError, "HLS_PLAYLIST_METADATA_MISMATCH"):
            self.run_step()
        self.assertEqual(self.playlist.read_bytes(), self.original)
        self.assertFalse(self.receipt.exists())
        self.restart.assert_not_called()

    def test_lost_stage_reply_waits_for_native_recovery(self):
        def lose_reply(endpoint, form):
            result = self.native_post(endpoint, form)
            return result if endpoint.endswith("/preview_playlist") else (False, 0, "")

        self.post.side_effect = lose_reply
        self.assertEqual(self.run_step()["status"], "DEFERRED_NATIVE_PLAYLIST_REVIEW")
        self.assertTrue(self.marker.exists())
        self.restart.assert_not_called()
        self.assertEqual(self.run_step()["status"], "DEFERRED_NATIVE_PLAYLIST_REVIEW")
        self.restart.assert_not_called()
        self.marker.unlink()
        self.playlist.write_bytes(self.target)
        with patch.object(native.pvr_playlist_convergence, "check", return_value="CONVERGED"):
            self.assertEqual(self.run_step()["status"], "UPDATED")

    def test_rejections_bind_both_exact_playlists_and_are_sent_unchanged(self):
        self.plan["reject_matches"] = {"260": ["242", "243"]}
        native.write_receipt(self.approval, self.plan)
        self.run_step()
        preview, stage = [call.args[1] for call in self.post.call_args_list]
        self.assertEqual(preview["reject_matches"], stage["reject_matches"])
        self.assertEqual(json.loads(stage["reject_matches"]), {
            "old_sha256": native.digest(self.original), "new_sha256": native.digest(self.target),
            "pairs": self.plan["reject_matches"],
        })
        self.assertEqual(stage["revision"], self.preview["revision"])

    def test_invalid_rejection_authorization_is_not_sent(self):
        self.plan["reject_matches"] = {"260": ["242", "242"]}
        native.write_receipt(self.approval, self.plan)
        with self.assertRaisesRegex(ValueError, "INVALID_PLAYLIST_TRANSITION_APPROVAL"):
            self.run_step()
        self.post.assert_not_called()
        self.restart.assert_not_called()

    def test_external_marker_and_expired_window_do_not_restart(self):
        self.marker.touch()
        self.assertEqual(self.run_step()["status"], "DEFERRED_NATIVE_PLAYLIST")
        self.marker.unlink()
        self.assertEqual(self.run_step(now=100)["status"], "DEFERRED_NATIVE_PLAYLIST_ACTIVITY")
        self.post.assert_not_called()
        self.restart.assert_not_called()

    def test_changed_source_or_target_does_not_stage(self):
        self.playlist.write_bytes(self.original + b"\n")
        self.assertEqual(self.run_step()["status"], "DEFERRED_NATIVE_PLAYLIST_REVIEW")
        self.playlist.write_bytes(self.original)
        self.fetch.return_value = TARGET + "\n"
        self.assertEqual(self.run_step()["status"], "DEFERRED_NATIVE_PLAYLIST_REVIEW")
        self.post.assert_not_called()

    def test_automatic_profile_approval_and_recovery(self):
        retire_mux = "2" * 32
        retire_service = "3" * 32
        retire_channel = "4" * 32
        policy = {
            "ts_template_sha256": native.digest(TEMPLATE.encode()),
            "hls_template_sha256": native.digest(TARGET.encode()),
            "retire": ["242"], "add": ["260"], "reject_matches": {"260": ["242"]},
            "kodi": self.plan["kodi"],
        }
        rows = {
            "mpegts/network/grid": [{"uuid": NETWORK, "url": "file://" + str(self.playlist)}],
            "mpegts/mux/grid": [{"uuid": retire_mux, "network_uuid": NETWORK, "iptv_cuid": 242}],
            "mpegts/service/grid": [{"uuid": retire_service, "multiplex_uuid": retire_mux}],
            "channel/grid": [{"uuid": retire_channel, "services": [retire_service]}],
        }
        self.api_get = lambda route, **kw: (
            True, 200, {"total": len(rows[route]), "entries": rows[route]}, ""
        )
        self.plan["identity_changes"] = {
            "remove": [retire_mux], "retire_channels": [retire_channel],
            "add": ["260"], "add_channels": ["260"],
        }
        self.preview.update(matched=1, unmatched_old=1, unmatched_new=1)
        self.fetch.side_effect = lambda base, variant="traditional": (
            TEMPLATE if variant == "traditional" else TARGET
        )
        self.approval.unlink()
        policy_path = self.playlist.parent / "transition-policy.json"
        policy_path.write_text(json.dumps(policy))
        with patch.object(native, "TRANSITION_POLICY", policy_path), patch.object(
            native.pvr_playlist_convergence, "check", return_value="CONVERGED"
        ):
            self.idle.return_value = False
            self.assertEqual(self.run_step()["status"], "DEFERRED_NATIVE_PLAYLIST_ACTIVITY")
            self.assertFalse(self.approval.exists())
            self.idle.return_value = True
            rows["channel/grid"][0]["services"].append("5" * 32)
            self.assertIsNone(self.run_step())
            rows["channel/grid"][0]["services"].pop()
            self.playlist.write_bytes(self.original + b"\n")
            self.assertIsNone(self.run_step())
            self.playlist.write_bytes(self.original)
            self.post.assert_not_called()
            self.assertEqual(self.run_step()["status"], "DEFERRED_NATIVE_PLAYLIST_RECOVERY")
            effective = native.read_private(self.approval)
            self.assertEqual(effective["identity_changes"], self.plan["identity_changes"])
            self.assertEqual(effective["binary_sha256"], "b" * 64)
            self.assertEqual(effective["network"], NETWORK)
            self.assertEqual(self.approval.stat().st_mode & 0o777, 0o600)
            self.restart.assert_called_once()
            self.marker.unlink()
            self.playlist.write_bytes(self.target)
            self.assertEqual(self.run_step()["status"], "UPDATED")
            self.assertEqual(self.run_step()["status"], "UNCHANGED")
            self.restart.assert_called_once()

    def test_automatic_policy_rejects_unreviewed_template(self):
        self.approval.unlink()
        self.assertIsNone(self.run_step())
        self.post.assert_not_called()
        self.restart.assert_not_called()
