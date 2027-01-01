"""Slot3 pilot options are generation-bound and absent from ordinary starts."""
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
from types import SimpleNamespace
from lib import gaming_squashfs_runtime as sr, gaming_slot3_runtime as slot
from lib import gaming_navigation as nav, gaming_native_catalog as nc
from lib import gaming_native_tree as tree, gaming_remote_direct as direct
from lib import gaming_native_fuse as fuse

CONFIG = dict(read_chunk_mib=4, read_streams=4, read_ahead_mib=16)
ROW = dict(boot="boot", generation="a"*64, manifest_digest="b"*64,
           descriptor_sha256="c"*64)


class PilotProfile(unittest.TestCase):
    def test_normal_and_stale_disabled_have_no_payload_options(self):
        with patch.object(sr, "marker", return_value=None), \
                patch.object(sr, "configured_profile") as profile:
            self.assertEqual(sr.pilot_mount_options("boot"), [])
            profile.assert_not_called()
        self.assertNotIn("--vfs-cache-mode", slot.mount_args())
        with patch.object(sr, "marker", return_value=ROW), \
                patch.object(sr, "enabled", return_value=False), \
                patch.object(sr, "configured_profile") as profile:
            self.assertEqual(sr.pilot_mount_options("boot"), [])
            profile.assert_not_called()

    def test_pilot_args_exactly_match_live_proof(self):
        with patch.object(sr, "marker", return_value=ROW), \
                patch.object(sr, "enabled", return_value=True), \
                patch.object(sr, "configured_profile", return_value=CONFIG):
            args = slot.mount_args() + sr.pilot_mount_options("boot")
            sr.check_profile(args, nav.PROFILE/sr.CACHE, CONFIG)
            self.assertIn("--read-only", args)
            self.assertNotIn("--rc", args)
        with patch.object(sr, "marker", return_value=ROW), \
                patch.object(sr, "enabled", return_value=True), \
                patch.object(sr, "configured_profile", side_effect=ValueError("bad pin")):
            self.assertEqual(sr.pilot_mount_options("boot"), [])

    def test_config_uses_authenticated_generation_bound_descriptor(self):
        body = {"schema": sr.sq.VERITY_SCHEMA, "profiles": {sr.TARGET: CONFIG},
                "image": {"bytes": 4096}}
        selected = SimpleNamespace(navigation={"generation": ROW["generation"]},
                                   digest=ROW["manifest_digest"], port={"fixture": True})
        with patch.object(sr, "_private_dir"), patch.object(fuse, "checked", return_value=b"signed") as checked, \
                patch.object(direct, "document", return_value={"manifest": {}}), \
                patch.object(nc, "authenticated_embedded", return_value=b"native"), \
                patch.object(nav, "navigation_key", return_value=b"public"), \
                patch.object(tree, "Selection", return_value=selected), \
                patch.object(sr.sq, "authenticate", return_value=body) as auth:
            self.assertEqual(sr.configured_profile("boot", ROW, Path("/profile")), CONFIG)
            self.assertEqual(checked.call_args.args[1], ROW["descriptor_sha256"])
            auth.assert_called_once_with(b"signed", selected.port, b"public")
            with self.assertRaisesRegex(ValueError, "DESCRIPTOR_PIN"):
                sr.configured_profile("boot", dict(ROW, generation="e"*64), Path("/profile"))
            body["image"]["bytes"] = sr.BUDGET+1
            with self.assertRaisesRegex(ValueError, "USB_REQUIRED"):
                sr.configured_profile("boot", ROW, Path("/profile"))


class PersistentPilot(unittest.TestCase):
    def test_reboot_reauth_and_failed_generation(self):
        import tempfile
        from lib import quiesce as q
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp)/"profile"
            base = profile/sr.DIRECTORY
            base.mkdir(parents=True, mode=0o700)
            root = Path(tmp)/"run"
            auth = {k: ROW[k] for k in sr.AUTH_FIELDS}
            q.write_state(base, sr.AUTHORIZATION, auth)
            with patch.object(nav, "PROFILE", profile), patch.object(q, "ROOT", root), \
                 patch.object(sr, "platform_ready", return_value=True), \
                 patch.object(sr, "configured_profile", return_value=CONFIG) as verify:
                args = sr.pilot_mount_options("new-boot")
                sr.check_profile(args, profile/sr.CACHE, CONFIG)
                self.assertEqual(q.read_state(root, sr.PILOT), dict(auth, boot="new-boot"))
                verify.assert_called_once_with("new-boot", dict(auth, boot="new-boot"), profile)
                (root/sr.PILOT).unlink()
                verify.side_effect = ValueError("SQUASHFS_DESCRIPTOR_PIN")
                self.assertEqual(sr.pilot_mount_options("other-boot"), [])
                self.assertIsNone(q.read_state(root, sr.PILOT))
                verify.side_effect = None
                with patch.object(sr, "platform_ready", return_value=False):
                    self.assertEqual(sr.pilot_mount_options("other-boot"), [])
                self.assertIsNone(q.read_state(root, sr.PILOT))
                (base/sr.AUTHORIZATION).unlink()
                self.assertEqual(sr.pilot_mount_options("other-boot"), [])
