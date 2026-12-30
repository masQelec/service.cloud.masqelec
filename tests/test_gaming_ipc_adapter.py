"""Existing controller response parity without physical gaming transitions."""
import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from lib import gaming, gaming_local_pilot, gaming_mixed, gaming_navigation, gaming_ipc


class AdapterTests(unittest.TestCase):
    def test_gaming_cli_parity(self):
        req = {"version": 1, "operation": "capabilities", "boot_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"}
        original = {"version": 1, "mode": "NORMAL", "result": "OK"}
        with patch.object(gaming_local_pilot, "configured", return_value=None), \
             patch.object(gaming, "command", return_value=original), \
             patch.object(gaming.os, "geteuid", return_value=0), \
             patch.object(gaming.sys, "stdin", io.TextIOWrapper(io.BytesIO(json.dumps(req).encode()))):
            stream = io.StringIO()
            with redirect_stdout(stream):
                self.assertEqual(gaming.main(), 0)
            self.assertEqual(json.loads(stream.getvalue()), gaming.handle_request(req))

    def test_mixed_cli_parity(self):
        req = {"version": gaming_mixed.VERSION, "operation": "capabilities"}
        with patch.object(gaming_mixed, "configured", return_value=None), \
             patch.object(gaming_mixed.os, "geteuid", return_value=0), \
             patch.object(gaming_mixed.sys, "stdin", io.TextIOWrapper(io.BytesIO(json.dumps(req).encode()))):
            stream = io.StringIO()
            with redirect_stdout(stream):
                gaming_mixed.main()
            self.assertEqual(json.loads(stream.getvalue()), gaming_mixed.handle_request(req))

    def test_navigation_resolve_cli_parity(self):
        req = {"operation": "resolve", "session": "sid", "boot": "boot",
               "system": "gba", "game": "gc-test", "generation": "generation"}
        args = [req[name] for name in ("session","boot","system","game","generation")]
        with patch.object(gaming_navigation, "resolve", return_value={"result": "OK"}) as resolve, \
             patch.object(gaming_navigation.os, "geteuid", return_value=0), \
             patch.object(gaming_navigation.sys, "argv", ["nav", "resolve", *args]):
            stream = io.StringIO()
            with redirect_stdout(stream):
                self.assertEqual(gaming_navigation.main(), 0)
            self.assertEqual(json.loads(stream.getvalue()), gaming_navigation.handle_request(req))
            self.assertEqual(resolve.call_count, 2)
            resolve.assert_called_with(*args)

    def test_native_dispatcher_capabilities(self):
        dispatcher = gaming_ipc.native_dispatcher("2.3.42")
        caps = dispatcher.capabilities()
        self.assertEqual(set(caps["protocols"]), {"transport/1", "gaming/1", "gaming-mixed/1", "gaming-navigation/1", "gaming-media-ro/1", "gaming-native-catalog/1"})
        self.assertEqual(caps["protocols"]["gaming-media-ro/1"], ["pin", "release"])
        self.assertEqual(caps["features"], ["independent-bulk-control", "authenticated-navigation-cache", "prepare-resolves-direct"])

if __name__ == "__main__":
    unittest.main()
