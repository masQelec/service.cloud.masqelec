import asyncio
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from lib import gaming_native_runtime as runtime, quiesce as q
from lib import gaming_pack_pilot as pack


class Retirement(unittest.TestCase):
    def test_pack_marker_is_not_a_runtime_selector(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            owner = types.SimpleNamespace(profile=root, root=root, boot="boot",
                                          limits={"reserve_bytes": 0}, projector=Mock())
            state = {"native": {}, "receipt": [], "reservation": "test"}
            selected = types.SimpleNamespace(identity={})
            q.write_state(root, pack.MARKER, {"obsolete": True})
            adapter = Mock()
            projection = types.ModuleType("lib.gaming_projection")
            projection.Projection = Mock()
            projection.hold_projected = AsyncMock()
            trio = types.ModuleType("trio")
            trio.run = lambda f: asyncio.run(f())
            with patch.dict(sys.modules, {"lib.gaming_projection": projection, "trio": trio}), \
                 patch.object(runtime, "guard"), patch.object(runtime, "selection", return_value=selected), \
                 patch.object(runtime.tree, "FencedSource"), \
                 patch.object(runtime.tree, "VerifiedTree", return_value=adapter) as verified, \
                 patch.object(runtime.os, "statvfs", return_value=types.SimpleNamespace(f_bavail=10**9, f_frsize=4096)), \
                 patch.object(pack, "marker", side_effect=AssertionError("obsolete selector")):
                runtime.serve(owner, state, Mock(), Mock())
            verified.assert_called_once()
            self.assertFalse(projection.Projection.call_args.kwargs["kernel_cache"])
            projection.hold_projected.assert_awaited_once()
            adapter.close.assert_called_once()
            self.assertEqual(q.read_state(root, pack.MARKER), {"obsolete": True})
