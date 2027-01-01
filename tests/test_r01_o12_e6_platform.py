"""Common platform capability tests, without physical devices or activation."""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from lib import gaming_port_calibration_platform as p
from lib import gaming_squashfs_runtime as sr
from test_r01_o12_e6_fix2 import pilot


class Platforms(unittest.TestCase):
    def test_native_abis(self):
        for abi, expected in p.fuse.ABIS.items():
            with patch.object(p.fuse.sysconfig, "get_config_var", return_value=abi):
                self.assertEqual(p.require_target(), p.TARGETS[expected])
        with patch.object(p.fuse.sysconfig, "get_config_var", return_value="unknown"):
            self.assertIsNone(p.target())
            with self.assertRaisesRegex(ValueError, "SQUASHFS_TARGET"):
                p.require_target()

    def test_profiles_are_independent(self):
        ng, ne = p.TARGETS["NG"], p.TARGETS["NE"]
        body = {"profiles": {ng: {"read_streams": 1}, ne: {"read_streams": 2}}}
        self.assertEqual(p.profile(body, ng)["read_streams"], 1)
        self.assertEqual(p.profile(body, ne)["read_streams"], 2)
        del body["profiles"][ne]
        with self.assertRaisesRegex(ValueError, "SQUASHFS_TARGET"):
            p.profile(body, ne)

    def test_ne_never_inherits_ng_authorization(self):
        with patch.object(p.fuse, "target", return_value="NG"):
            self.assertEqual(p.runtime_target(), p.TARGETS["NG"])
        with patch.object(p.fuse, "target", return_value="NE"):
            self.assertEqual(p.require_target(), p.TARGETS["NE"])
            self.assertFalse(sr.platform_ready())
            with patch.object(pilot.q, "read_state") as state:
                with self.assertRaisesRegex(ValueError, "SQUASHFS_TARGET_UNQUALIFIED"):
                    pilot.stage({}, b"", b"")
                state.assert_not_called()

    def test_ne_master_can_check_without_runtime_admission(self):
        with patch.object(p.fuse, "target", return_value="NE"), \
             patch.object(pilot.os, "geteuid", return_value=0), \
             patch.object(pilot.gaming_editorial, "role", return_value="MASTER"), \
             patch.object(pilot.shutil, "which", return_value="/fixture"), \
             patch.object(Path, "read_text", side_effect=["squashfs", "test-boot"]):
            self.assertEqual(pilot.platform(), "test-boot")
            self.assertFalse(sr.platform_ready())

    def test_authorization_scope_and_persisted_pin(self):
        ng, ne = p.TARGETS["NG"], p.TARGETS["NE"]
        pin = {k: "a"*64 for k in p.PIN_FIELDS}
        scoped = dict(pin, schema=p.PIN_SCHEMA, target=ne)
        self.assertEqual(p.authorization_target(pin, expected=ng), ng)
        with self.assertRaisesRegex(ValueError, "SQUASHFS_TARGET"):
            p.authorization_target(pin, expected=ne)
        self.assertEqual(p.authorization_target(scoped, expected=ne), ne)
        with self.assertRaisesRegex(ValueError, "SQUASHFS_TARGET"):
            p.authorization_target(scoped, expected=ng)
        for bad in (dict(pin, target=ne),dict(scoped, schema="unknown"),
                    dict(scoped, target="other"),dict(scoped, extra=1)):
            with self.assertRaisesRegex(ValueError,"SQUASHFS_PILOT"):
                p.authorization_target(bad)
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            profile=root/"profile"
            profile.mkdir(mode=0o700)
            base=profile/sr.DIRECTORY
            base.mkdir(mode=0o700)
            pilot.q.write_state(base,sr.AUTHORIZATION,scoped)
            pilot.q.write_state(root,sr.PILOT,dict(scoped,boot="fixture"))
            with patch.object(p.fuse,"target",return_value="NE"):
                self.assertEqual(sr.persistent_row(profile,"fixture")["target"],ne)
                self.assertEqual(sr.marker(root,"fixture")["target"],ne)
                self.assertIsNone(sr.marker(root,"stale"))
                self.assertFalse(sr.platform_ready())
            with patch.object(p.fuse,"target",return_value="NG"):
                with self.assertRaisesRegex(ValueError,"SQUASHFS_TARGET"):
                    sr.persistent_row(profile,"fixture")
                with self.assertRaisesRegex(ValueError,"SQUASHFS_TARGET"):
                    sr.marker(root,"fixture")

    def test_passive_trace_schema_inventory(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root/"instances").mkdir()
            event = "syscalls/sys_enter_read"
            path = root/"events"/event/"format"
            path.parent.mkdir(parents=True)
            data = (b"name: sys_enter_read\n\tfield:int common_pid;\toffset:4;\tsize:4;\n"
                    b"\tfield:unsigned int fd;\toffset:16;\tsize:8;\n")
            path.write_bytes(data)
            before = list(root.rglob("*"))
            result = p.trace_inventory((root,))
            self.assertTrue(result["instances_present"])
            self.assertEqual(result["events"][event],
                             {"status":"PRESENT", "sha256":hashlib.sha256(data).hexdigest(),
                              "fields":["common_pid", "fd"]})
            self.assertEqual(result["events"]["fuse/fuse_request_send"]["status"], "UNKNOWN")
            self.assertEqual(before, list(root.rglob("*")))
            self.assertEqual(path.read_bytes(), data)
            for raw in (b"bad format", b"x"*(p.MAX_FORMAT+1), b"\xff"):
                path.write_bytes(raw)
                self.assertEqual(p.trace_inventory((root,))["events"][event],
                                 {"status":"UNKNOWN", "sha256":None, "fields":[]})
            self.assertFalse(p.trace_inventory((root/"absent",))["instances_present"])
