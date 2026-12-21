"""No network, real keys, Kodi or rclone process during regression."""
from pathlib import Path
from types import SimpleNamespace
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from lib import backend_oauth as b, persistent_scheduler
from lib import rclone_two_mount_master_runtime as master, rclone_two_mount_client_worker as client
from lib import storage_observation


class OAuthTests(unittest.TestCase):
    def setUp(self):
        self.media = Mock()
        self.media.eligible.return_value = True
        self.media.normal.return_value = True
        self.media.absent.return_value = True
        self.media.idle.return_value = True
        self.role = Mock(return_value="MASTER")
        self.secret = Mock(return_value=(b"synthetic-key", "synthetic-token"))
        self.worker = b.OAuthMaintenance(self.media, self.role, secret_reader=self.secret)
        self.guard = patch.object(b.fence, "run_serialized",
                    side_effect=lambda fn, **kw: (fn(), "EXECUTED")[1]).start()
        self.addCleanup(patch.stopall)
        patch.object(b.constants, "CLOUD_BRANCH", "21").start()
        patch.object(b.constants, "CLOUD_RAW_BASE", b.routes.raw_base_for_branch("21")).start()
        patch.object(b, "request_factory", return_value=Mock()).start()

    def test_only_existing_master_worker_and_no_default_kodi_callbacks(self):
        with patch.object(master, "run_once", return_value="unchanged") as run, \
             patch.object(client, "tick") as recover:
            self.assertTrue(self.worker._cycle())
            run.assert_called_once()
            self.assertTrue(run.call_args.kwargs["release_authorized"])
            self.assertEqual(run.call_args.kwargs["role_reader"](), "MASTER")
            self.role.return_value = "UNKNOWN"
            self.assertEqual(run.call_args.kwargs["role_reader"](), "UNKNOWN")
            recover.assert_not_called()

    def test_client_headless_rpc_requires_fresh_tvh_and_absence(self):
        self.role.return_value = "CLIENT"
        with patch.object(master, "run_once") as publish, \
             patch.object(client, "tick", return_value="OAUTH_HEALTHY") as recover:
            self.assertTrue(self.worker._cycle())
            rpc = recover.call_args.args[0]
            args = '{"method":"Player.GetActivePlayers","id":1}'
            self.assertIn('"result":[]', rpc(args))
            self.media.idle.return_value = False
            with self.assertRaises(ValueError):
                rpc(args)
            self.media.idle.return_value = True
            self.media.absent.return_value = False
            with self.assertRaises(ValueError):
                rpc(args)
            publish.assert_not_called()

    def test_inactive_or_recording_does_not_read_keys(self):
        with patch.object(master, "run_once") as publish:
            self.media.eligible.return_value = False
            self.assertEqual(self.worker._cycle().reason, "oauth_activity")
            self.media.eligible.return_value = True
            self.media.idle.return_value = False
            self.assertEqual(self.worker._cycle().reason, "oauth_pending")
            self.secret.assert_not_called()
            publish.assert_not_called()

    def test_writer_refusal_no_credentials(self):
        self.guard.side_effect = None
        self.guard.return_value = "BLOCKED_WRITER_FENCE"
        self.assertEqual(self.worker._cycle().reason, "oauth_writer")
        self.secret.assert_not_called()

    def test_unknown_role_no_credentials(self):
        self.role.return_value = "UNKNOWN"
        self.assertEqual(self.worker._cycle().reason, "oauth_activity")
        self.secret.assert_not_called()

    def test_network_failure_is_pending_not_success(self):
        with patch.object(master, "run_once", side_effect=OSError):
            self.assertEqual(self.worker._cycle().reason, "oauth_unverified")

    def test_client_uses_only_existing_observation(self):
        self.role.return_value = "CLIENT"
        with patch.object(client, "tick", return_value="RECOVERED_VERIFIED") as recover, \
             patch.object(storage_observation, "report") as report:
            self.assertTrue(self.worker._cycle())
            recover.call_args.kwargs["observe"]("OAUTH_AUTH_FAILURE")
            report.assert_called_once()
            self.assertEqual(report.call_args.args[2]["oauth"], "AUTH_FAILURE")

    def test_route_boot_version_bound(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            schedule = persistent_scheduler.Schedule(path, "boot", "p", "v")
            config = SimpleNamespace(CLOUD_BRANCH=None, CLOUD_RAW_BASE=None, CLOUD_VERSION_ROUTING_ENABLED=True)
            self.assertFalse(b.bind_route(schedule, config))
            b.attest_route(schedule, b.constants)
            self.assertTrue(b.bind_route(schedule, config))
            self.assertEqual(config.CLOUD_BRANCH, "21")
            other = persistent_scheduler.Schedule(path, "other-boot", "p", "v")
            self.assertFalse(b.bind_route(other, config))
            other = persistent_scheduler.Schedule(path, "boot", "p", "v2")
            self.assertFalse(b.bind_route(other, config))

    def test_wrong_route_is_not_replaced(self):
        schedule = Mock(boot="boot", version="v")
        schedule.checkpoint.return_value = {"boot":"boot", "version":"v", "value":{"branch":"21"}}
        config = SimpleNamespace(CLOUD_BRANCH="22", CLOUD_RAW_BASE="different", CLOUD_VERSION_ROUTING_ENABLED=True)
        self.assertFalse(b.bind_route(schedule, config))
        self.assertEqual(config.CLOUD_BRANCH, "22")

    def test_offline_never_dispatches(self):
        schedule = Mock(path=Path("/fixture"))
        self.worker.tick(schedule, offline=True)
        schedule.run.assert_not_called()

    def test_fresh_import_does_not_need_kodi(self):
        subprocess.run([sys.executable, "-c", "import sys; from lib import backend_oauth, rclone_two_mount_client_worker, rclone_two_mount_master_runtime; assert not any(n.startswith('xbmc') for n in sys.modules)"], check=True)


class TransportTests(unittest.TestCase):
    def test_scoped_http_rechecks_admission_and_ref(self):
        from lib.rclone_two_mount_config_routes import V2_REMOTE_PATH
        allowed = Mock(return_value=True)
        opener = Mock()
        response = Mock(status=200)
        response.read.return_value = b"{}"
        opener.open.return_value.__enter__ = Mock(return_value=response)
        opener.open.return_value.__exit__ = Mock(return_value=False)
        with patch.object(b.constants, "CLOUD_BRANCH", "21"), \
                patch.object(b.urllib.request, "build_opener", return_value=opener):
            request = b.request_factory(allowed)
            url = b.API + "contents/" + V2_REMOTE_PATH
            self.assertEqual(request("GET", url + "?ref=21", "fixture"), (200, b"{}"))
            for method, target, payload in (
                ("GET", url + "?ref=22", None),
                ("PUT", url, {"branch":"22"}),
                ("GET", b.API + "contents/rclone/rclone.conf.crypt?ref=21", None)):
                with self.assertRaises(ValueError):
                    request(method, target, "fixture", payload)
            allowed.return_value = False
            with self.assertRaises(PermissionError):
                request("PUT", url, "fixture", {"branch":"21"})
            opener.open.assert_called_once()


if __name__ == "__main__":
    unittest.main()
