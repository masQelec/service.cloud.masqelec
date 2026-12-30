"""E2 request agreement: no permission granted by validation."""
import unittest
from unittest.mock import patch
from lib import gaming_native_protocol as protocol, gaming_mixed as mixed, gaming_navigation as nav


class NativeProtocol(unittest.TestCase):
    def request(self, op="prepare"):
        return {"version": mixed.VERSION, "operation": op, "extensions":["native-tree/1"],
                "boot":"aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                "session":"bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
                "library": nav.LIBRARY, "generation":"a"*64, "system":"ports",
                "game":"gc-ad2a618c077dfc0c78e4b189167d1b50",
                "reservation":"cccccccc-cccc-4ccc-8ccc-cccccccccccc",
                "native":{"port_id":"super-mario-galaxy","variant":"RMGE01-r0-s1",
                          "resource_revision":"b"*64,"manifest_digest":"c"*64}}

    def test_exact_echo_while_hold_no_backend(self):
        with patch.object(mixed, "configured", side_effect=AssertionError("must not enter backend")):
            for op in protocol.OPERATIONS:
                request = self.request(op)
                protocol.validate(request)
                response = mixed.handle_request(request)
                self.assertEqual(response["result"], "BLOCKED")
                self.assertEqual(response["reason"], "NATIVE_CAPABILITY_UNAVAILABLE")
                for key in protocol.IDENTITY:
                    self.assertEqual(response[key], request[key])

    def test_bad_request_fields(self):
        for bad in ({"boot":"invalid"}, {"system":"wii"}, {"game":"gc-"+"0"*32},
                    {"native":{"port_id":"super-mario-galaxy"}}, {"extra":True},
                    {"operation":"read"}, {"generation":None}):
            with self.subTest(bad=bad):
                request = dict(self.request(), **bad)
                self.assertEqual(mixed.handle_request(request)["reason"],"NATIVE_PROTOCOL_INVALID")

    def test_view_in_production_stays_hold(self):
        query = {k: self.request()[k] for k in ("version","extensions","boot","session")}
        query["operation"] = "view"
        with patch.object(mixed, "configured", side_effect=AssertionError("must not enter backend")):
            reply = mixed.handle_request(query)
        self.assertEqual(reply["reason"], "NATIVE_CAPABILITY_UNAVAILABLE")
        self.assertEqual(reply["session"], query["session"])
        self.assertEqual(reply["boot"], query["boot"])
        self.assertNotIn("platforms", reply)
