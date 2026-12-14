"""C05-B on temporary state and AF_UNIX sockets, without Kodi or mounts."""
import ast
from contextlib import contextmanager
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from lib import backend_owner, cloud_daemon, gaming, persistent_scheduler, quiesce

BOOT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
SESSION = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
KODI = "a" * 32
RESTORED = "b" * 32
ADDON_ROOT = Path(__file__).resolve().parents[1] / "service.cloud.masqelec"


class CloudDaemonTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        home = Path(directory.name)
        self.root = home / "run"
        self.path = backend_owner.schedule_path(home / "profile")
        self.boot = home / "boot"
        self.boot.write_text(BOOT)
        self.restored = None
        self.online = False

    def request(self, operation, **args):
        return gaming.command(dict(version=1, operation=operation, boot_id=BOOT,
                                   session_id=SESSION, **args), self.root, self.boot,
                              safe=lambda: self.restored, instance=lambda: KODI)

    def mode(self, owner=backend_owner.DAEMON):
        backend_owner.select(self.path, owner, self.root)

    def worker(self):
        def observe(root):
            assert root == self.root
            return {"route": "AVAILABLE" if self.online else "UNAVAILABLE",
                    "presence": "PRESENT" if self.online else "ABSENT"}

        return cloud_daemon.Daemon(self.path, self.root, BOOT, "fixture", observe=observe, log=Mock())

    def wait(self, timeout=3):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            response = cloud_daemon.status(self.root)
            if response and response["ticks"]:
                return response
            time.sleep(0.01)
        self.fail("Cloud daemon socket unavailable")

    @contextmanager
    def serving(self, worker):
        errors = []
        def run():
            try:
                worker.serve()
            except Exception as error:
                errors.append(error)

        child = threading.Thread(target=run, daemon=True)
        child.start()
        try:
            self.wait()
            yield
        finally:
            worker.stopping = True
            cloud_daemon.status(self.root)
            child.join(3)
            self.assertFalse(child.is_alive())
            self.assertEqual(errors, [])

    def exchange(self, requests):
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(1)
            client.connect(str(self.root / cloud_daemon.SOCKET))
            for request in requests:
                client.sendall(request)
            with client.makefile("rb") as stream:
                return json.loads(stream.readline()) if requests else None

    def test_selected_owner_survives_absent_daemon(self):
        self.mode()
        with backend_owner.addon(self.path, self.root) as owner:
            self.assertEqual(owner, backend_owner.DAEMON)
            self.assertIsNone(cloud_daemon.status(self.root))
            with self.assertRaises(BlockingIOError):
                self.mode(backend_owner.ADDON)
        self.mode(backend_owner.ADDON)
        with backend_owner.addon(self.path, self.root) as owner:
            self.assertEqual(owner, backend_owner.ADDON)
            with self.assertRaises(PermissionError):
                with backend_owner.daemon(self.path, self.root):
                    self.fail("duplicate backend")

    def test_invalid_selector_does_not_start_either_owner(self):
        quiesce.write_state(self.path, backend_owner.SELECTOR, {"version": 2, "owner": "daemon"})
        with self.assertRaises(ValueError), backend_owner.addon(self.path, self.root):
            self.fail("addon accepted unknown selector")
        with self.assertRaises(ValueError), backend_owner.daemon(self.path, self.root):
            self.fail("daemon accepted unknown selector")

    def test_interrupted_handoff_keeps_previous_selection(self):
        self.mode()
        with patch.object(quiesce, "write_state", side_effect=OSError):
            with self.assertRaises(OSError):
                self.mode(backend_owner.ADDON)
        self.assertEqual(backend_owner.selected(self.path), backend_owner.DAEMON)
        self.mode(backend_owner.ADDON)
        self.assertEqual(backend_owner.selected(self.path), backend_owner.ADDON)

    def test_simultaneous_start_respects_selected_backend(self):
        for selected in (backend_owner.ADDON, backend_owner.DAEMON):
            with self.subTest(selected=selected):
                self.mode(selected)
                barrier = threading.Barrier(3)
                finished = threading.Event()
                entries = []

                def start(role):
                    barrier.wait()
                    try:
                        with role(self.path, self.root) as owner:
                            entries.append((role.__name__, owner if role is backend_owner.addon else owner.owned()))
                            finished.wait(2)
                    except PermissionError:
                        entries.append((role.__name__, "refused"))

                threads = [threading.Thread(target=start, args=(role,))
                           for role in (backend_owner.addon, backend_owner.daemon)]
                for thread in threads:
                    thread.start()
                barrier.wait(timeout=2)
                deadline = time.monotonic() + 2
                while len(entries) < 2 and time.monotonic() < deadline:
                    time.sleep(0.01)
                finished.set()
                for thread in threads:
                    thread.join(2)
                daemon = True if selected == backend_owner.DAEMON else "refused"
                self.assertCountEqual(entries, [("addon", selected), ("daemon", daemon)])

    def test_active_lease_kodi_job_and_gaming_block_handoff(self):
        self.mode()
        with quiesce.operation(self.root):
            with self.assertRaises(BlockingIOError):
                self.mode(backend_owner.ADDON)
        job = quiesce.kodi_job("clean", self.root)
        with self.assertRaises(BlockingIOError):
            self.mode(backend_owner.ADDON)
        job.unlink()
        with backend_owner.addon(self.path, self.root):
            self.assertEqual(self.request("prepare_gaming", source="USB", resources=[])["result"], "READY")
            self.assertEqual(self.request("confirm_gaming")["result"], "CONFIRMED")
        with self.assertRaises(BlockingIOError):
            self.mode(backend_owner.ADDON)
        self.restored = RESTORED
        self.assertEqual(self.request("release")["result"], "RELEASED")
        self.mode(backend_owner.ADDON)

    def test_daemon_and_frontend_prove_distinct_roles(self):
        self.mode()
        worker = self.worker()
        with self.serving(worker):
            with self.assertRaises(BlockingIOError):
                with backend_owner.daemon(self.path, self.root):
                    self.fail("duplicate daemon")
            self.assertEqual(self.request("prepare_gaming", source="LOCAL", resources=[])["reason"],
                             "CLOUD_SERVICE_UNVERIFIED")
            for _ in range(2):
                with backend_owner.addon(self.path, self.root) as owner:
                    self.assertEqual(owner, backend_owner.DAEMON)
                    frontend = persistent_scheduler.Schedule(self.path, BOOT, "frontend", "fixture", owner=None)
                    frontend.checkpoint("test", "pending")
                    self.assertEqual(frontend.start, "frontend_attached")
                    self.assertEqual(self.wait()["mode"], "NORMAL")
            self.assertEqual(worker.schedule.read()["owner"]["kind"], "daemon")

    def test_v1_session_and_pending_work_survive_daemon_restart(self):
        self.mode()
        with self.serving(self.worker()):
            with backend_owner.addon(self.path, self.root):
                self.assertEqual(self.request("prepare_gaming", source="LOCAL", resources=[])["result"], "READY")
                self.assertEqual(self.wait()["mode"], "DRAINING")
                self.assertEqual(self.request("confirm_gaming")["result"], "CONFIRMED")
            self.assertEqual(self.wait()["mode"], "GAMING")
        worker = self.worker()
        with self.serving(worker):
            self.assertEqual(self.wait()["mode"], "GAMING")
            self.assertEqual(worker.schedule.read()["tasks"]["offline_readiness"]["status"], "pending")
            with self.assertRaises(BlockingIOError):
                with quiesce.operation(self.root):
                    self.fail("gaming admits incompatible worker")
            with backend_owner.addon(self.path, self.root):
                self.restored = RESTORED
                self.assertEqual(self.request("reconcile")["result"], "RELEASED")
                self.assertEqual(self.wait()["mode"], "NORMAL")

    def test_offline_observation_retries_then_reconnects(self):
        self.mode()
        worker = self.worker()
        worker.schedule = persistent_scheduler.Schedule(self.path, BOOT, "owner", "fixture", owner="daemon")
        worker.tick()
        state = worker.schedule.read()
        task = state["tasks"]["offline_readiness"]
        self.assertEqual(task["status"], "pending")
        self.assertEqual(task["reason"], "no_route")
        worker.tick()
        self.assertEqual(worker.schedule.read()["tasks"]["offline_readiness"], task)
        self.online = True
        worker.tick()
        self.assertEqual(worker.schedule.read()["tasks"]["offline_readiness"]["status"], "success")
        self.assertIsNone(worker.snapshot()["offline"])
        worker.observation["internet"] = "REACHABLE_TO_CONFIG_ORIGIN"
        self.assertIs(worker.snapshot()["offline"], False)

    def test_corrupt_session_is_never_reported_as_normal(self):
        self.mode()
        with self.serving(self.worker()):
            quiesce.write_state(self.root, gaming.SESSION, {"mode": "GAMING", "boot_id": "other"})
            self.assertEqual(self.wait()["mode"], "DRAINING")
            quiesce.write_state(self.root, gaming.SESSION, {"invalid": True})
            self.assertEqual(self.wait()["mode"], "DRAINING")

    def test_ipc_fragmentation_allowlist_and_peer_uid(self):
        self.mode()
        worker = self.worker()
        with self.serving(worker):
            self.assertEqual(self.exchange([b"capa", b"bilities\n"]), cloud_daemon.CAPABILITIES)
            self.assertEqual(self.exchange([b"exec /bin/true\n"]), {"error": "INVALID_REQUEST"})
            self.assertEqual(self.exchange([b'{"operation":"prepare_gaming"}\n']), {"error": "INVALID_REQUEST"})
            self.assertEqual((self.root / cloud_daemon.SOCKET).stat().st_mode & 0o777, 0o600)
            with patch.object(cloud_daemon, "peer_uid", return_value=os.geteuid() + 1):
                with socket.socket(socket.AF_UNIX) as client:
                    client.settimeout(1)
                    client.connect(str(self.root / cloud_daemon.SOCKET))
                    self.assertEqual(client.recv(1), b"")

    def test_process_sigkill_recovers_socket_owner_and_state(self):
        self.mode()
        args = [sys.executable, "-m", "lib.cloud_daemon", "--profile", str(self.path.parent),
                "--runtime", str(self.root)]
        def spawn():
            return subprocess.Popen(args, cwd=ADDON_ROOT, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)
        child = spawn()
        try:
            self.wait()
            with backend_owner.addon(self.path, self.root) as owner:
                self.assertEqual(owner, backend_owner.DAEMON)
            before = json.loads((self.path / "state.json").read_text())["tasks"]
            child.kill()
            child.wait(timeout=3)
            self.assertTrue((self.root / cloud_daemon.SOCKET).exists())
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
        child = spawn()
        try:
            self.wait()
            self.assertEqual(json.loads((self.path / "state.json").read_text())["tasks"], before)
            child.terminate()
            self.assertEqual(child.wait(timeout=8), 0)
            self.assertFalse((self.root / cloud_daemon.SOCKET).exists())
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()

    def test_kodi_writer_waits_for_selected_backend(self):
        source = ast.parse((ADDON_ROOT / "service.py").read_text())
        fn = next(node for node in source.body if isinstance(node, ast.FunctionDef)
                  and node.name == "_storage_schedule_tick")
        retry = Mock()
        ask = Mock(return_value=None)
        pending = Mock()
        scope = {"backend_owner": backend_owner, "_backend": backend_owner.DAEMON,
                 "_retry_storage_startup": retry, "_storage_startup": pending,
                 "cloud_daemon": Mock(status=ask), "time": time, "_backend_mount_recheck": None}
        exec(compile(ast.Module(body=[fn], type_ignores=[]), "service.py", "exec"), scope)
        scope[fn.name](Mock())
        retry.assert_not_called()
        ask.return_value = {"storage": {"route": "AVAILABLE", "presence": "ABSENT"}}
        scope[fn.name](Mock())
        scope[fn.name](Mock())
        pending.require_recovery.assert_called_once()
        self.assertTrue(retry.call_args.kwargs["observed_route"])
