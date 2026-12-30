"""G11-C: real Trio scheduling with an injectable FUSE loop, plus physical FUSE."""
import importlib.util
import os
from pathlib import Path
import signal
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import lib

HAS_TRIO = importlib.util.find_spec("trio") is not None
HAS_FUSE = importlib.util.find_spec("pyfuse3") is not None and Path("/dev/fuse").exists()


class Adapter:
    def __init__(self, native):
        self.native = native
        self.payload = Mock(side_effect=AssertionError("read before attach"))

    def directories(self):
        return ["empty", "gamedata"] if self.native else []

    def layout(self, *args, **kwargs):
        if self.native:
            return None, None, [("gamedata/data.bin", "data", 42)]
        return "roms/test.nes", None, [("roms/test.nes", "rom", 42)]

    def check_metadata(self):
        pass

    authorized_read = property(lambda self: self.payload)
    verify_open = property(lambda self: self.payload)


@unittest.skipUnless(HAS_TRIO, "Trio runtime unavailable")
class ProjectedStartup(unittest.TestCase):
    def setUp(self):
        import trio
        self.trio = trio
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.mount = Path(self.temp.name) / "mount"
        self.mount.mkdir(mode=0o700)
        self.fuse = SimpleNamespace(Operations=object, ROOT_INODE=1,
            default_options={"default_permissions", "max_read=131072"},
            init=Mock(), close=Mock(), terminate=Mock(), main=trio.sleep_forever)
        name = "lib._g11_projection_test"
        spec = importlib.util.spec_from_file_location(name, Path(next(iter(lib.__path__))) / "gaming_projection.py")
        self.module = importlib.util.module_from_spec(spec)
        # Keep the fake module isolated from the real FUSE tests.
        with patch.dict(sys.modules, {"pyfuse3": self.fuse, name: self.module}):
            spec.loader.exec_module(self.module)

    def test_only_notifies_after_probe_for_both_layouts(self):
        for native in (False, True):
            with self.subTest(native=native):
                adapter = Adapter(native)
                order = []
                async def run():
                    view = self.module.Projection(adapter, {})
                    async def probe(actual, mount):
                        self.assertIs(actual, view)
                        self.assertEqual(mount, self.mount)
                        order.append("metadata")
                        await self.trio.sleep(0)
                    def ready():
                        order.append("ready")
                        os.kill(os.getpid(), signal.SIGTERM)
                    with patch.object(self.module, "probe_metadata", probe):
                        await self.module.hold_projected(view, self.mount, source="fixture",
                                                        ready=ready, fault=Mock())
                self.trio.run(run)
                self.assertEqual(order, ["metadata", "ready"])
                flags = self.fuse.init.call_args.args[2]
                self.assertFalse(any(f.startswith("max_read") for f in flags))
                self.assertTrue({"ro", "noexec", "nosuid", "nodev", "default_permissions", "allow_other"} <= flags)
                adapter.payload.assert_not_called()
                self.fuse.close.assert_called_with(unmount=True)

    def fail_with(self, code, *, probe=None, loop=None, init=None):
        ready, fault = Mock(), Mock()
        if loop is not None:
            self.fuse.main = loop
        if init is not None:
            self.fuse.init.side_effect = init
        async def run():
            view = self.module.Projection(Adapter(True), {})
            probe_fn = probe or (lambda *a: self.trio.sleep_forever())
            with patch.object(self.module, "probe_metadata", probe_fn):
                await self.module.hold_projected(view, self.mount, source="fixture",
                                                 ready=ready, fault=fault)
        with self.assertRaisesRegex(self.module.ProjectionStartupError, code):
            self.trio.run(run)
        ready.assert_not_called()
        fault.assert_called()

    def test_loop_exits_before_kernel_reply(self):
        async def exited():
            return
        self.fail_with("FUSE_LOOP_EXITED", loop=exited)
        self.fuse.close.assert_called_once_with(unmount=True)

    def test_loop_raises_before_kernel_reply(self):
        async def failed():
            raise OSError("init negotiation")
        self.fail_with("FUSE_LOOP_FAILED", loop=failed)

    def test_init_rejected(self):
        self.fail_with("FUSE_INIT_FAILED", init=RuntimeError("max read mismatch"))
        self.fuse.close.assert_not_called()

    def test_metadata_failure_and_timeout(self):
        for code in ("FUSE_METADATA_UNVERIFIED", "FUSE_METADATA_TIMEOUT"):
            async def fail(*args):
                raise self.module.ProjectionStartupError(code)
            self.fail_with(code, probe=fail)

    def test_metadata_probe_selects_signed_entry_without_opening(self):
        async def run():
            for native, expected in ((True, "gamedata/data.bin"), (False, "roms/test.nes")):
                adapter = Adapter(native)
                view = self.module.Projection(adapter, {})
                child = AsyncMock()
                with patch.object(self.trio, "run_process", child):
                    await self.module.probe_metadata(view, self.mount)
                args = child.call_args.args[0]
                self.assertEqual(args[-4], expected)
                adapter.payload.assert_not_called()
        self.trio.run(run)

    def test_real_probe_is_bounded_and_rejects_plain_directory(self):
        async def run():
            view = self.module.Projection(Adapter(False), {})
            with self.assertRaisesRegex(self.module.ProjectionStartupError, "FUSE_METADATA_UNVERIFIED"):
                await self.module.probe_metadata(view, self.mount)
            async def stall(*args, **kwargs):
                await self.trio.sleep_forever()
            with patch.object(self.module, "METADATA_TIMEOUT", 0.01), \
                 patch.object(self.trio, "run_process", stall):
                with self.assertRaisesRegex(self.module.ProjectionStartupError, "FUSE_METADATA_TIMEOUT"):
                    await self.module.probe_metadata(view, self.mount)
        self.trio.run(run)


@unittest.skipUnless(HAS_TRIO and HAS_FUSE, "Physical FUSE lab unavailable")
class PhysicalProjectedStartup(unittest.TestCase):
    def test_actual_kernel_metadata_before_ready_native_and_rom(self):
        import trio
        from lib.gaming_projection import Projection, hold_projected
        for native in (True, False):
            with self.subTest(native=native), tempfile.TemporaryDirectory() as tmp:
                mount = Path(tmp) / "mount"
                mount.mkdir(mode=0o700)
                adapter = Adapter(native)
                ready, fault = Mock(), Mock()
                def notify():
                    ready()
                    os.kill(os.getpid(), signal.SIGTERM)
                async def run():
                    with trio.fail_after(25):
                        await hold_projected(Projection(adapter, {}), mount, source="g11-ready-test",
                                             ready=notify, fault=fault)
                trio.run(run)
                ready.assert_called_once()
                fault.assert_not_called()
                adapter.payload.assert_not_called()
                self.assertFalse(mount.is_mount())
