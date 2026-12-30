import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

from lib import gaming_native_fuse as fuse, gaming_native_provider as provider
from lib import gaming_ipc as ipc, gaming_native_protocol as protocol, gaming_mixed as mixed
from lib import gaming_projection_service as projection, quiesce as q


class RuntimeTests(unittest.TestCase):
    def test_accredited_archives_extract_and_reuse(self):
        for arch in fuse.ARCHIVES:
            with self.subTest(arch=arch), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                path = fuse.install(root, arch)
                self.assertEqual(fuse.install(root, arch), path)
                self.assertTrue((path / "bin/fusermount3").is_file())
                self.assertEqual((path / "bin/fusermount3").stat().st_mode & 0o777, 0o700)
                (path / "python/trio/__init__.py").write_bytes(b"tamper")
                with self.assertRaises(ValueError):
                    fuse.install(root, arch)

    def test_mount_alone_is_not_readiness(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rid = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
            q.write_state(root, mixed.GAME, {"native":{"port_id":"test"}, "reservation":rid})
            obj = projection.SystemProjection(root)
            with patch.object(obj, "native_runtime_root", return_value=root), \
                 patch.object(fuse, "install", return_value=root / "private"), \
                 patch.object(obj, "mounted", return_value=True), \
                 patch.object(projection.subprocess, "run", return_value=Mock(returncode=3)):
                with self.assertRaisesRegex(ValueError, "FUSE_PROJECTION_NOT_READY"):
                    obj.start(rid)
            with patch.object(obj, "mounted", return_value=True), \
                 patch.object(projection.subprocess, "run") as run:
                q.write_state(root, "projection-fault-" + rid, {"reservation":rid})
                self.assertTrue(obj.faulted(rid))
                run.assert_not_called()

    def test_bad_tar_and_digest(self):
        raw = fuse.archive("NG")
        with self.assertRaises(ValueError):
            fuse.inventory(raw, "NE")
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "runtime"
            p.write_bytes(raw + b"bad")
            with self.assertRaises(ValueError):
                fuse.checked(p, fuse.ARCHIVES["NG"], fuse.MAX_ARCHIVE)

    def test_extraction_rejects_root_alias(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / ("native-fuse-v1-NG-" + fuse.ARCHIVES["NG"][:16])
            target.symlink_to(root)
            with self.assertRaises(ValueError):
                fuse.install(root, "NG")

    def test_worker_command_private_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rid = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
            q.write_state(root, mixed.GAME, {"native":{"port_id":"test"}, "reservation":rid})
            obj = projection.SystemProjection(root)
            with patch.object(obj, "native_runtime_root", return_value=root), \
                 patch.object(fuse, "install", return_value=root / "private") as install, \
                 patch.object(obj, "mounted", return_value=True), \
                 patch.object(projection.subprocess, "run", return_value=Mock(returncode=0)) as run:
                obj.start(rid)
            install.assert_called_once_with(root)
            args = run.call_args_list[0].args[0]
            self.assertIn("--setenv=LD_LIBRARY_PATH=" + str(root / "private/lib"), args)
            self.assertIn("--setenv=PATH=" + str(root / "private/bin") + ":/usr/bin:/bin", args)


class ProviderTests(unittest.TestCase):
    def test_default_hold_and_legacy_passthrough(self):
        dispatcher = ipc.native_dispatcher("candidate")
        req = {"version":mixed.VERSION, "operation":"capabilities", "extensions":[protocol.EXTENSION]}
        with patch.object(provider, "enabled", return_value=False), \
             patch.object(mixed, "configured", side_effect=AssertionError):
            self.assertEqual(dispatcher.dispatch(mixed.VERSION, req)["reason"], "NATIVE_CAPABILITY_UNAVAILABLE")
        with patch.object(mixed, "handle_request", return_value={"legacy":True}):
            self.assertEqual(dispatcher.dispatch(mixed.VERSION, {"operation":"capabilities"}), {"legacy":True})
        self.assertEqual(mixed.handle_request(req)["reason"], "NATIVE_CAPABILITY_UNAVAILABLE")

    def test_boot_role_arch_and_flag_guard(self):
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(q, "ROOT", Path(tmp)), \
             patch.object(provider.os, "geteuid", return_value=0), \
             patch.object(fuse, "target", return_value="NG") as arch, \
             patch.object(fuse, "available", return_value=True), \
             patch.object(provider.gaming_editorial, "role", return_value="MASTER") as role:
            # q.write_state validates actual owner, so use normal file write.
            path = Path(tmp) / provider.PILOT
            path.write_text('{"boot":"one","extension":"native-tree/1"}')
            path.chmod(0o600)
            with patch.object(q, "read_state", wraps=q.read_state) if os.getuid() == 0 else patch.object(q, "read_state", return_value={"boot":"one","extension":"native-tree/1"}):
                self.assertTrue(provider.enabled("one"))
                self.assertFalse(provider.enabled("two"))
                arch.return_value = "NE"
                self.assertFalse(provider.enabled("one"))
                arch.return_value = "NG"
                role.return_value = "CLIENT"
                self.assertFalse(provider.enabled("one"))
