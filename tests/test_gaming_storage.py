"""Optional slot, recovery gates and real crypt against an isolated local backend."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import sys
import unittest
from unittest.mock import Mock

from lib import backend_owner, cloud_daemon, gaming_recovery, gaming_storage as storage
from lib import persistent_scheduler, quiesce, rclone_token_policy as policy
from lib import rclone_two_mount_config_split as split, rclone_two_mount_plan as plan
from lib import rclone_two_mount_health as health, rclone_two_mount_writer_fence as writer_fence
from lib import storage_retry
from test_rclone_two_mount_config_split import fixture
from test_rclone_two_mount import mountinfo


def account(identity="synthetic-gaming"):
    return (f'[gaming]\ntype = onedrive\ndrive_id = {identity}\n'
            'drive_type = personal\ntoken = {"refresh_token":"synthetic"}\n').encode()


def keys(password="demo-obscured", salt="demo-salt"):
    return f'[gaming_crypt]\npassword = {password}\npassword2 = {salt}\n'.encode()


class LayoutTests(unittest.TestCase):
    def test_expanded_views_keep_mqc2_legacy_media_only(self):
        full, media = fixture()
        third, _ = storage.prepare_account(account(), media, crypt=keys())
        expanded = split.full_view(full, (*media, third), include_gaming=True)
        self.assertEqual(len(policy.validate_master_layout(expanded, allow_gaming=True)), 5)
        with self.assertRaises(ValueError):
            policy.validate_master_layout(expanded)
        self.assertEqual(plan.account_snapshot(expanded, 2, allow_gaming=True), third)
        for index in (0, 1):
            self.assertEqual(plan.account_snapshot(expanded, index, allow_gaming=True), media[index])
        self.assertEqual(split.general_only(expanded, (*media, third)), split.general_only(full, media))
        self.assertEqual(split.full_view(expanded, (*media, third)), split.full_view(full, media))
        self.assertEqual(len(policy.validate_master_layout(full)), 4)

    def test_duplicate_identity_rejected_in_any_enabled_scope(self):
        full, media = fixture()
        duplicate = account("users_library_1-id")
        with self.assertRaises(ValueError):
            storage.prepare_account(duplicate, media)
        with self.assertRaises(ValueError):
            policy.validate_master_layout(full + duplicate, allow_gaming=True)
        with self.assertRaises(ValueError):
            policy.validate_master_layout(full.replace(b"users_library_2-id", b"users_library_1-id"))

    def test_unknown_extra_and_cross_account_dependency_rejected(self):
        full, media = fixture()
        with self.assertRaises(ValueError):
            policy.validate_master_layout(full + account().replace(b"[gaming]", b"[unapproved]"),
                                          allow_gaming=True)
        third = storage.configure_account(account(), encrypted=True)
        injected = (full + third).replace(b"remote = one_a:library", b"remote = gaming:")
        with self.assertRaises(ValueError):
            plan.account_snapshot(injected, 0, allow_gaming=True)
        with self.assertRaises(ValueError):
            split.general_only(full + third, media)
        alias = b"\n[game_alias]\ntype = alias\nremote = gaming_crypt:nes\n"
        with self.assertRaises(ValueError):
            split.full_view(full + third + alias, (*media, third))

    def test_plain_config_and_explicit_crypt_never_fall_back(self):
        full, media = fixture()
        raw, companion = storage.prepare_account(account(), media)
        self.assertEqual(raw, account())
        self.assertIsNone(companion)
        third = storage.configure_account(raw, encrypted=True)
        self.assertEqual(len(policy.validate_master_layout(full + raw, allow_gaming=True)), 5)
        self.assertEqual(policy.sections(third)["gaming_crypt"], policy.GAMING_CRYPT_LAYOUT)
        self.assertNotIn(b"password", third)
        with self.assertRaises(ValueError):
            storage.prepare_account(third, media)
        with self.assertRaises(ValueError):
            storage.mount_command("crypt")
        with self.assertRaises(ValueError):
            storage.prepare_account(raw, media, crypt=keys("OBFUSCATED_TEST_VALUE"))

    def test_crypt_command_uses_no_keys_in_arguments(self):
        arguments, env = storage.mount_command("crypt", storage.validate_crypt(keys()))
        self.assertEqual(arguments[2], "gaming_crypt:")
        self.assertIn("--read-only", arguments)
        self.assertNotIn("demo-obscured", " ".join(arguments))
        self.assertEqual(env["RCLONE_CONFIG_GAMING_CRYPT_PASSWORD"], "demo-obscured")
        self.assertNotIn("token", " ".join(env).lower())

    def test_private_inputs_reject_links_and_insecure_modes(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "account.conf"
            file.write_bytes(account())
            file.chmod(0o644)
            with self.assertRaises(ValueError):
                storage.read_private(file)
            file.chmod(0o600)
            self.assertEqual(storage.read_private(file), account())
            link = file.with_name("link.conf")
            link.symlink_to(file)
            with self.assertRaises(ValueError):
                storage.read_private(link)

    def test_public_config_rejects_embedded_key(self):
        third = storage.configure_account(account(), encrypted=True)
        with self.assertRaises(ValueError):
            policy.validate_gaming_account(third + b"password = forbidden\n")

    def test_media_layout_stays_healthy_when_gaming_mount_is_present(self):
        existing = mountinfo()
        extra = "\n18 1 98:9 / /storage/.mnt/cloud/3 ro - fuse.rclone gaming_crypt: rw\n"
        self.assertTrue(health.check_two_fuse_four_bind(existing))
        self.assertTrue(health.check_two_fuse_four_bind(existing + extra))
        self.assertEqual(storage.observe_mount(existing + extra, mode="crypt"), storage.MountState.ACTIVE)
        self.assertEqual(storage.observe_mount(existing, mode="crypt"), storage.MountState.ABSENT)
        self.assertEqual(storage.observe_mount(existing + extra, mode="plain"), storage.MountState.DEGRADED)
        self.assertEqual(storage.observe_mount(existing + extra * 2, mode="crypt"), storage.MountState.UNKNOWN)
        self.assertEqual(storage.observe_mount(existing + extra + extra.strip(), mode="crypt"), storage.MountState.DEGRADED)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        home = Path(folder.name)
        self.path = backend_owner.schedule_path(home / "profile")
        self.root = home / "run"
        self.fence = home / "fences" / "writers"
        backend_owner.select(self.path, backend_owner.DAEMON, self.root)
        self.now = 50
        self.adapter = Mock()
        self.adapter.observe.return_value = storage.MountState.ABSENT
        self.adapter.quota.return_value = (storage_retry.Result("QUOTA_VERIFIED"), storage.Quota(67, 17, 50))

        def start():
            self.adapter.observe.return_value = storage.MountState.ACTIVE
            return storage_retry.Result("COMPLETE")

        self.adapter.start.side_effect = start

    def worker(self, owner, **policy):
        schedule = persistent_scheduler.Schedule(self.path, "boot", "daemon", "1",
                                                 clock=lambda: self.now, owner="daemon")
        gate = gaming_recovery.RecoveryGate(owner, self.fence)
        policy = {"MASTER": True, **policy}
        return gaming_recovery.GamingRecovery(schedule, gate, self.adapter,
                                             master=policy["MASTER"], enabled=policy.get("enabled", True))

    def test_disabled_missing_and_degraded_do_not_contact_remote(self):
        with backend_owner.daemon(self.path, self.root) as owner:
            self.assertEqual(self.worker(owner, enabled=False).tick(route=True), "DISABLED")
            self.assertEqual(self.worker(owner, MASTER=False).tick(route=True), "DISABLED")
            self.adapter.observe.assert_not_called()
            for state in (storage.MountState.MISSING, storage.MountState.DEGRADED, storage.MountState.UNKNOWN):
                self.adapter.observe.return_value = state
                self.assertEqual(self.worker(owner).tick(route=True), state.value)
        self.adapter.quota.assert_not_called()
        self.adapter.start.assert_not_called()

    def test_offline_handoff_retry_after_and_verified_quota(self):
        with backend_owner.daemon(self.path, self.root) as owner:
            worker = self.worker(owner)
            self.assertEqual(worker.tick(route=False), "NO_ROUTE")
            self.adapter.quota.assert_not_called()
            self.adapter.quota.side_effect = [
                (storage_retry.Result("HTTP_429", 60), None),
                (storage_retry.Result("QUOTA_VERIFIED"), storage.Quota(67, 17, 50)),
            ]
            self.assertEqual(worker.tick(route=True), "HTTP_429")
        backend_owner.select(self.path, backend_owner.ADDON, self.root)
        with backend_owner.addon(self.path, self.root) as current:
            self.assertEqual(current, backend_owner.ADDON)
            self.assertEqual(worker.tick(route=True), "WAIT_RETRY")
        backend_owner.select(self.path, backend_owner.DAEMON, self.root)
        with backend_owner.daemon(self.path, self.root) as owner:
            worker = self.worker(owner)
            self.now += 59
            self.assertEqual(worker.tick(route=True), "WAIT_RETRY")
            self.now += 1
            self.assertEqual(worker.tick(route=True), "COMPLETE")
            self.assertEqual(worker.schedule.checkpoint("gaming_quota")["value"]["total"], 67)
            self.assertEqual(worker.tick(route=True), "ACTIVE")
            self.assertEqual(self.adapter.quota.call_count, 2)

    def test_native_config_lock_survives_exec_and_releases_on_exit(self):
        code = ("import os, sys; from pathlib import Path; from lib import quiesce, backend_owner;"
                "\nwith quiesce._lock('gaming-native', backend_owner.EXCLUSIVE, Path(sys.argv[1])) as fd:"
                "\n os.set_inheritable(fd, True)"
                "\n os.execv(sys.executable, [sys.executable, '-uc',"
                " 'import sys; print(1); sys.stdin.buffer.read()'])")
        with subprocess.Popen([sys.executable, "-c", code, str(self.root)], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE) as child:
            try:
                self.assertEqual(child.stdout.readline(), b"1\n")
                with self.assertRaises(BlockingIOError), \
                        quiesce._lock(storage.NATIVE_LOCK, backend_owner.EXCLUSIVE, self.root):
                    self.fail("native writer no longer owns its configuration")
            finally:
                child.stdin.close()
                self.assertEqual(child.wait(timeout=5), 0)
        with quiesce._lock(storage.NATIVE_LOCK, backend_owner.EXCLUSIVE, self.root):
            pass

    def test_existing_native_writer_blocks_probe_and_retries(self):
        with backend_owner.daemon(self.path, self.root) as owner:
            worker = self.worker(owner)
            with quiesce._lock(storage.NATIVE_LOCK, backend_owner.EXCLUSIVE, self.root):
                self.assertEqual(worker.tick(route=True), "NATIVE_WRITER_ACTIVE")
            self.adapter.quota.assert_not_called()
            self.now += 20
            self.assertEqual(worker.tick(route=True), "COMPLETE")

    def test_gaming_protects_active_mount_and_closes_recovery_admission(self):
        with backend_owner.daemon(self.path, self.root) as owner:
            worker = self.worker(owner)
            quiesce.write_state(self.root, "session-v1", {"mode": "GAMING", "boot_id": "boot"})
            self.assertEqual(worker.tick(route=True), "DEFERRED_ADMISSION_OR_WRITER")
            self.adapter.observe.return_value = storage.MountState.ACTIVE
            self.assertEqual(worker.tick(route=False), "ACTIVE")
            self.adapter.quota.assert_not_called()
            self.adapter.start.assert_not_called()

    def test_fence_prevents_overlap_and_stale_owner_cannot_write(self):
        job = Mock(return_value=storage_retry.Result("COMPLETE"))
        with backend_owner.daemon(self.path, self.root) as owner:
            gate = gaming_recovery.RecoveryGate(owner, self.fence)
            with writer_fence.hold(str(self.fence)):
                self.assertEqual(gate.execute("offline_recovery", job).code, "DEFERRED_ADMISSION_OR_WRITER")
            job.assert_not_called()
            self.assertEqual(gate.execute("offline_recovery", job).code, "COMPLETE")
            with self.assertRaises(BlockingIOError):
                backend_owner.select(self.path, backend_owner.ADDON, self.root)
        backend_owner.select(self.path, backend_owner.ADDON, self.root)
        self.assertEqual(gate.execute("offline_recovery", job).code, "OWNER_UNVERIFIED")
        job.assert_called_once()

    def test_start_requires_observed_mount_and_keeps_pending(self):
        self.adapter.start.side_effect = None
        self.adapter.start.return_value = storage_retry.Result("COMPLETE")
        with backend_owner.daemon(self.path, self.root) as owner:
            self.assertEqual(self.worker(owner).tick(route=True), "START_UNVERIFIED")

    def test_daemon_dispatches_only_in_normal_mode(self):
        hook = Mock()
        worker = cloud_daemon.Daemon(self.path, self.root, "boot", "1",
                                    observe=lambda _: {"route": "AVAILABLE", "presence": "PRESENT"}, log=Mock())
        worker.schedule = persistent_scheduler.Schedule(self.path, "boot", "daemon", "1")
        worker.recovery = hook
        worker.tick()
        hook.tick.assert_called_once_with(route=True)
        for mode in ("DRAINING", "GAMING"):
            quiesce.write_state(self.root, "session-v1", {"mode": mode, "boot_id": "boot"})
            worker.tick()
        hook.tick.assert_called_once()


@unittest.skipUnless(shutil.which("rclone"), "local rclone required")
class CryptRoundTripTests(unittest.TestCase):
    def test_encrypted_contents_clear_logical_names_and_authenticated_read(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            source = home / "synthetic.bin"
            source.write_bytes(b"synthetic authorized C07-A content\x00" * 100)
            ciphertext = home / "ciphertext"
            ciphertext.mkdir()
            config = home / "lab.conf"
            config.write_text("[gaming_crypt]\n" + "\n".join(
                f"{key} = {value}" for key, value in {
                    **policy.GAMING_CRYPT_LAYOUT, "remote": str(ciphertext)
                }.items()) + "\n")
            config.chmod(0o600)
            def obscure(text):
                return subprocess.run(["rclone", "obscure", "-"], input=text, capture_output=True,
                                      check=True, timeout=5).stdout.decode().strip()

            _, values = storage.mount_command("crypt", {
                "password": obscure(b"test-only content key\n"),
                "password2": obscure(b"test-only independent salt\n"),
            })
            env = {"PATH": os.environ["PATH"], **values}
            def run(*args, check=True):
                return subprocess.run(["rclone", "--config", str(config), "--retries", "1", *args],
                                      env=env, capture_output=True, check=check, timeout=10)

            remote = "gaming_crypt:nes/synthetic.bin"
            run("copyto", str(source), remote)
            self.assertEqual(run("lsf", "gaming_crypt:nes").stdout.strip(), b"synthetic.bin")
            raw_files = list((ciphertext / "nes").iterdir())
            self.assertEqual(len(raw_files), 1)
            self.assertIn("synthetic.bin", raw_files[0].name)
            raw = raw_files[0].read_bytes()
            self.assertNotIn(source.read_bytes(), raw)
            self.assertEqual(hashlib.sha256(run("cat", remote).stdout).digest(),
                             hashlib.sha256(source.read_bytes()).digest())
            damaged = bytearray(raw)
            damaged[-10] ^= 0x40
            raw_files[0].write_bytes(damaged)
            self.assertNotEqual(run("cat", remote, check=False).returncode, 0)
