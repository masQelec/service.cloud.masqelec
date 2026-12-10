# -*- coding: utf-8 -*-
"""Transporte GH/MASTER con stubs; sin credenciales ni peticiones reales."""
import importlib.util
import json
from pathlib import Path
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "service.cloud.masqelec"))
from lib import rclone_two_mount_master_runtime as runtime
from lib import rclone_two_mount_config_routes as routes
from lib import constants


class MasterV2RuntimeTests(unittest.TestCase):
    def setUp(self):
        route_patches = (
            mock.patch.object(
                constants, "CLOUD_BRANCH", "21"
            ),
            mock.patch.object(
                constants, "CLOUD_RAW_BASE",
                "https://raw.githubusercontent.com/"
                "masQelec/cloud.masqelec/21"
            ),
        )

        for patch in route_patches:
            patch.start()
            self.addCleanup(patch.stop)

        self.calls = []

    def request(self, method, url, token, payload=None):
        self.calls.append((method, url, payload))
        if "/branches/" in url:
            return 200, {"commit": {"sha": "a" * 40}}
        if method == "GET":
            return 404, {"message": "Not Found"}
        if method == "PUT":
            return 409, {"message": "Conflict"}
        raise AssertionError("bad method")

    def test_head_get_put_use_only_v2_cloud_path(self):
        t = runtime.GitHubV2Transport("TEST_GH_TOKEN", self.request)
        self.assertEqual(t.head(), "a" * 40)
        status, _ = t.get(routes.V2_REMOTE_PATH)
        self.assertEqual(status, 404)
        status, _ = t.put(routes.V2_REMOTE_PATH, {
            "branch": "21", "content": "fake", "message": "test"})
        self.assertEqual(status, 409)
        self.assertEqual(self.calls[0][1],
                         "https://api.github.com/repos/masQelec/cloud.masqelec/branches/21")
        for op, url, _ in self.calls[1:]:
            self.assertTrue(url.startswith(
                "https://api.github.com/repos/masQelec/cloud.masqelec/contents/rclone/rclone-v2.conf.crypt"))
            self.assertNotIn("rclone.conf.crypt?", url)

    def test_legacy_destination_always_denied(self):
        t = runtime.GitHubV2Transport("TEST", self.request)
        for method in (lambda: t.get(routes.LEGACY_REMOTE_PATH),
                       lambda: t.put(routes.LEGACY_REMOTE_PATH,
                                     {"branch": "21"})):
            with self.assertRaises(ValueError):
                method()
        self.assertFalse(self.calls)

    def test_other_branch_denied(self):
        t = runtime.GitHubV2Transport("TEST", self.request)
        with self.assertRaises(ValueError):
            t.put(routes.V2_REMOTE_PATH, {"branch": "master"})
        self.assertEqual(self.calls, [])

    def test_no_token_fails_before_http(self):
        with self.assertRaises(ValueError):
            runtime.GitHubV2Transport("", self.request)
        self.assertEqual(self.calls, [])

    def test_head_invalid_json_is_not_authorization(self):
        def response(method, url, token, payload=None):
            return 200, "not-json"
        t = runtime.GitHubV2Transport("TEST", response)
        self.assertIsNone(t.head())

    def test_head_403_is_not_authorization(self):
        def response(method, url, token, payload=None):
            return 403, {"message": "Forbidden"}
        t = runtime.GitHubV2Transport("TEST", response)
        self.assertIsNone(t.head())

    def test_status_none_blocks(self):
        t = runtime.GitHubV2Transport("TEST", lambda *a: (None, "error"))
        self.assertEqual(t.get(routes.V2_REMOTE_PATH), (None, None))

    def test_response_too_large_blocks(self):
        t = runtime.GitHubV2Transport(
            "TEST", lambda *a: (200, "A" * (runtime.MAX_HTTP_BODY + 1)))
        self.assertEqual(t.get(routes.V2_REMOTE_PATH), (None, None))

    def test_run_default_blocked_without_network(self):
        with mock.patch.object(runtime, "GitHubV2Transport",
                               side_effect=AssertionError("network")):
            self.assertEqual(runtime.run_once(), "blocked_not_authorized")

    def test_master_flag_off_blocks_without_probing(self):
        with mock.patch.object(constants, "RCLONE_TWO_MOUNT_FEATURE_ALLOWED",
                               True), \
             mock.patch.object(constants, "RCLONE_TWO_MOUNT_MASTER_SYNC_ENABLED",
                               False, create=True), \
             mock.patch.object(runtime, "GitHubV2Transport",
                               side_effect=AssertionError("network")):
            self.assertEqual(
                runtime.run_once(release_authorized=True),
                "blocked_master_not_ready")

    def test_not_master_blocks_without_probing(self):
        with mock.patch.object(constants, "RCLONE_TWO_MOUNT_FEATURE_ALLOWED",
                               True), \
             mock.patch.object(constants, "RCLONE_TWO_MOUNT_MASTER_SYNC_ENABLED",
                               True, create=True), \
             mock.patch.object(runtime, "_get_role",
                               return_value="CLIENT"), \
             mock.patch.object(runtime, "GitHubV2Transport",
                               side_effect=AssertionError("network")):
            self.assertEqual(runtime.run_once(release_authorized=True),
                             "blocked_master_not_ready")

    def test_legacy_mode_blocks_even_with_enabled_flags(self):
        with mock.patch.object(constants, "RCLONE_TWO_MOUNT_FEATURE_ALLOWED",
                               True), \
             mock.patch.object(constants, "RCLONE_TWO_MOUNT_MASTER_SYNC_ENABLED",
                               True, create=True), \
             mock.patch.object(runtime, "_get_role",
                               return_value="MASTER"), \
             mock.patch.object(runtime.rollout, "mode",
                               return_value="legacy"), \
             mock.patch.object(runtime, "GitHubV2Transport",
                               side_effect=AssertionError("network")):
            self.assertEqual(runtime.run_once(release_authorized=True),
                             "blocked_master_not_ready")

    def test_active_master_invokes_pipeline_with_real_callbacks(self):
        fake = object()
        with mock.patch.object(constants, "RCLONE_TWO_MOUNT_FEATURE_ALLOWED",
                               True), \
             mock.patch.object(constants, "RCLONE_TWO_MOUNT_MASTER_SYNC_ENABLED",
                               True, create=True), \
             mock.patch.object(runtime, "_get_role",
                               return_value="MASTER"), \
             mock.patch.object(runtime.rollout, "mode",
                               return_value="active"), \
             mock.patch.object(runtime.master, "sync_once",
                               return_value="created_verified") as sync:
            self.assertEqual(runtime.run_once(
                release_authorized=True, key=b"K"*32,
                token="TEST", request=self.request,
                sources=lambda: fake, probe=lambda a, b: {}),
                "created_verified")
            self.assertTrue(sync.called)
            self.assertEqual(self.calls, [])

    def test_master_prepublication_uses_existing_legacy_sources(self):
        source = (b"canonical", (1, 2, 3))
        with mock.patch.object(runtime, "_get_role", return_value="MASTER"), \
             mock.patch.object(runtime.rollout, "mode", return_value="legacy"), \
             mock.patch.object(runtime.stage, "_read_sources",
                               return_value=(source, {"legacy": b"unit"}, {})), \
             mock.patch.object(runtime.plan, "generate",
                               return_value={}) as generated, \
             mock.patch.object(runtime.plan, "account_snapshot",
                               side_effect=[b"account1", b"account2"]), \
             mock.patch.object(runtime.master, "sync_once") as sync:
            def verify(sources, *_args, **kwargs):
                self.assertEqual(sources(), (b"canonical",
                                            (b"account1", b"account2")))
                self.assertTrue(kwargs["release_authorized"])
                self.assertTrue(kwargs["master_attested"])
                return "created_verified"
            sync.side_effect = verify
            self.assertEqual(runtime.publish_from_legacy_before_cutover(
                authorized=True, key=b"K" * 32, token="TEST",
                request=self.request), "created_verified")
        generated.assert_called_once()
        self.assertEqual(self.calls, [])

    def test_client_does_not_publish_before_cutover(self):
        with mock.patch.object(runtime, "_get_role", return_value="CLIENT"), \
             mock.patch.object(runtime.master, "sync_once",
                               side_effect=AssertionError("cannot publish")):
            self.assertEqual(runtime.publish_from_legacy_before_cutover(
                authorized=True), "blocked_master_not_ready")

    def test_legacy_prepublication_requires_explicit_authorization(self):
        with mock.patch.object(runtime, "_get_role",
                               side_effect=AssertionError("cannot check role")):
            self.assertEqual(runtime.publish_from_legacy_before_cutover(),
                             "blocked_not_authorized")

    def test_real_master_probe_rejects_private_refresh_rotation(self):
        from test_rclone_two_mount_config_split import fixture
        from lib import rclone_token_policy as policy
        from pathlib import Path
        candidate, _accounts = fixture()
        names = tuple(sorted(policy.oauth_tokens(candidate)))
        def rotate_first(name, path):
            if name == names[0]:
                source = Path(path).read_bytes()
                token = policy.oauth_tokens(source)[name]["refresh_token"]
                Path(path).write_bytes(source.replace(
                    token.encode("utf-8"), b"NEW-PRIVATE-ONLY-REFRESH"))
            return "ok"
        with mock.patch.dict(sys.modules, {
                "lib.rclone_token_sync": types.SimpleNamespace(_probe=rotate_first)}):
            reports = []
            result = runtime._probe_candidate(candidate, names, report=reports.append)
        self.assertEqual(reports, ["refresh_rotated"])
        self.assertEqual(result[names[0]], "unavailable")
        self.assertEqual(result[names[1]], "ok")
        self.assertEqual(set(result), set(names))

    def test_real_master_probe_allows_unchanged_refresh(self):
        from test_rclone_two_mount_config_split import fixture
        from lib import rclone_token_policy as policy
        candidate, _accounts = fixture()
        names = tuple(sorted(policy.oauth_tokens(candidate)))
        with mock.patch.dict(sys.modules, {
                "lib.rclone_token_sync": types.SimpleNamespace(_probe=lambda *_: "ok")}):
            result = runtime._probe_candidate(candidate, names)
        self.assertEqual(result, {name: "ok" for name in names})

    def test_real_master_probe_rejects_static_tamper(self):
        from test_rclone_two_mount_config_split import fixture
        from lib import rclone_token_policy as policy
        from pathlib import Path
        candidate, _accounts = fixture()
        names = tuple(sorted(policy.oauth_tokens(candidate)))
        def tamper(name, path):
            Path(path).write_bytes(Path(path).read_bytes().replace(
                b"drive_type = personal", b"drive_type = business"))
            return "ok"
        with mock.patch.dict(sys.modules, {
                "lib.rclone_token_sync": types.SimpleNamespace(_probe=tamper)}):
            result = runtime._probe_candidate(candidate, names)
        self.assertEqual(result, {name: "unavailable" for name in names})

    def test_probe_callback_is_not_called_with_release_false(self):
        with mock.patch.object(runtime, "_probe_candidate",
                               side_effect=AssertionError("oauth")):
            self.assertEqual(runtime.run_once(), "blocked_not_authorized")

    def test_http_not_called_with_wrong_branch(self):
        with mock.patch.object(constants, "CLOUD_BRANCH", "master"):
            self.assertEqual(runtime.run_once(release_authorized=True),
                             "blocked_master_not_ready")
        self.assertEqual(self.calls, [])

    def test_source_has_no_direct_activation_command(self):
        txt = (Path(__file__).resolve().parents[1] / "service.cloud.masqelec" /
               "lib/rclone_two_mount_master_runtime.py").read_text()
        for bad in ("systemctl", "os.system(", "subprocess.run",
                    "rclone mount", "umount "):
            with self.subTest(bad=bad):
                self.assertNotIn(bad, txt)


if __name__ == "__main__":
    unittest.main()
