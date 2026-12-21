import os
import socket
import struct
import threading
import time
import unittest
from unittest.mock import Mock, patch

from lib import gaming_ipc as ipc


def request(protocol="transport/1", op="capabilities", rid="1", **fields):
    return {"transport": ipc.VERSION, "protocol": protocol, "id": rid,
            "request": {"operation": op, **fields}}


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.handler = Mock(return_value={"version": 1, "result": "OK"})
        self.dispatcher = ipc.Dispatcher({"gaming/1": self.handler}, "2.3.42")

    def exchange(self, client, obj):
        ipc.send(client, ipc.encode(obj))
        size, = struct.unpack("!I", ipc._read_exact(client, 4, time.monotonic()+2))
        return ipc.decode(ipc._read_exact(client, size, time.monotonic()+2))

    def pair(self, allowed=True):
        client, server = socket.socketpair()
        def worker():
            with server:
                ipc.connection(server, self.dispatcher, lambda: False,
                               authenticate=lambda _: allowed)
        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(client.close)
        return client

    def test_native_response_unchanged_and_reuse(self):
        client = self.pair()
        self.assertIn("gaming/1", self.exchange(client, request())["response"]["protocols"])
        for rid in ("2", "3"):
            obj = request("gaming/1", "status", rid, version=1)
            self.assertEqual(self.exchange(client, obj),
                             {"transport": ipc.VERSION, "id": rid,
                              "response": {"version": 1, "result": "OK"}})
        self.assertEqual(self.handler.call_count, 2)

    def test_requires_negotiation(self):
        client = self.pair()
        resp = self.exchange(client, request("gaming/1", "status"))
        self.assertEqual(resp["error"]["code"], "NEGOTIATION_REQUIRED")
        self.handler.assert_not_called()

    def test_reject_unauthorized_peer(self):
        client = self.pair(allowed=False)
        self.assertEqual(client.recv(1), b"")
        self.handler.assert_not_called()

    def test_duplicate_keys_close_connection(self):
        client = self.pair()
        ipc.send(client, b'{"transport":"a","transport":"b"}')
        size, = struct.unpack("!I", ipc._read_exact(client, 4, time.monotonic()+2))
        result = ipc.decode(ipc._read_exact(client, size, time.monotonic()+2))
        self.assertEqual(result["error"]["code"], "INVALID_FRAME")
        self.assertEqual(client.recv(1), b"")

    def test_oversize_frame_closes_without_dispatch(self):
        client = self.pair()
        client.sendall(struct.pack("!I", ipc.MAX_REQUEST + 1))
        self.assertEqual(client.recv(1), b"")
        self.handler.assert_not_called()

    def test_fragmented_frame(self):
        client = self.pair()
        raw = ipc.encode(request())
        for b in struct.pack("!I", len(raw)) + raw:
            client.sendall(bytes([b]))
        size, = struct.unpack("!I", ipc._read_exact(client, 4, time.monotonic()+2))
        self.assertEqual(ipc.decode(ipc._read_exact(client,size,time.monotonic()+2))["response"]["result"], "OK")

    def test_control_limit(self):
        client = self.pair()
        self.exchange(client, request())
        self.handler.return_value = {"data": "x" * ipc.MAX_CONTROL}
        response = self.exchange(client, request("gaming/1", "status"))
        self.assertEqual(response["error"]["code"], "RESPONSE_LIMIT")

    def test_busy_does_not_dispatch_heavy_but_status_available(self):
        client = self.pair()
        self.exchange(client, request())
        self.dispatcher.heavy.acquire()
        try:
            self.assertEqual(self.exchange(client, request("gaming/1", "prepare_gaming"))["error"]["code"],
                             "BUSY_NOT_DISPATCHED")
            self.assertEqual(self.exchange(client, request("gaming/1", "status"))["response"]["result"], "OK")
        finally:
            self.dispatcher.heavy.release()
        self.assertEqual(self.handler.call_count, 1)

    def test_dispatch_exception_reports_uncertain(self):
        client = self.pair()
        self.exchange(client, request())
        self.handler.side_effect = RuntimeError("private data")
        raw = self.exchange(client, request("gaming/1", "confirm_gaming"))
        self.assertEqual(raw["error"]["code"], "DISPATCH_UNCERTAIN")
        self.assertNotIn("private", str(raw))

    def test_disconnect_does_not_cancel_or_replay_mutation(self):
        entered = threading.Event()
        finish = threading.Event()
        complete = threading.Event()
        self.addCleanup(finish.set)

        def handle(req):
            if req["operation"] == "prepare_gaming":
                entered.set()
                finish.wait(2)
                complete.set()
            return {"result": "OK"}

        self.handler.side_effect = handle
        client = self.pair()
        self.exchange(client, request())
        ipc.send(client, ipc.encode(request("gaming/1", "prepare_gaming")))
        self.assertTrue(entered.wait(2))
        client.close()
        other = self.pair()
        self.exchange(other, request())
        self.assertEqual(self.exchange(other, request("gaming/1", "status"))["response"]["result"], "OK")
        finish.set()
        self.assertTrue(complete.wait(2))
        self.assertEqual(sum(call.args[0]["operation"] == "prepare_gaming"
                             for call in self.handler.call_args_list), 1)

    def test_role_requires_handshake_and_reports_unknown(self):
        client = self.pair()
        self.assertEqual(self.exchange(client, request(op="role"))["error"]["code"],
                         "NEGOTIATION_REQUIRED")
        self.exchange(client, request())
        self.dispatcher.role_reader = lambda: "MASTER"
        self.assertEqual(self.exchange(client, request(op="role"))["response"],
                         {"result": "OK", "role": "MASTER"})
        self.dispatcher.role_reader = lambda: "CLIENT"
        self.assertEqual(self.exchange(client, request(op="role"))["response"],
                         {"result": "OK", "role": "CLIENT"})
        self.dispatcher.role_reader = lambda: "UNKNOWN"
        self.assertEqual(self.exchange(client, request(op="role"))["response"],
                         {"result": "BLOCKED", "role": "UNKNOWN", "reason": "ROLE_UNVERIFIED"})

    def test_bulk_image_does_not_block_control(self):
        self.dispatcher.handlers["gaming-navigation/1"] = self.handler
        entered = threading.Event()
        finish = threading.Event()
        self.addCleanup(finish.set)

        def handle(req):
            if req["operation"] == "image":
                entered.set()
                finish.wait(2)
            return {"result": "OK"}

        self.handler.side_effect = handle
        image = self.pair()
        control = self.pair()
        self.exchange(image, request())
        self.exchange(control, request())
        ipc.send(image, ipc.encode(request("gaming-navigation/1", "image")))
        self.assertTrue(entered.wait(2))
        self.assertEqual(self.exchange(control, request("gaming/1", "prepare_gaming"))["response"],
                         {"result": "OK"})
        finish.set()
        length, = struct.unpack("!I", ipc._read_exact(image, 4, time.monotonic()+2))
        self.assertEqual(ipc.decode(ipc._read_exact(image,length,time.monotonic()+2))["response"],
                         {"result": "OK"})

    def test_metrics_no_payload(self):
        client = self.pair()
        self.exchange(client, request())
        self.exchange(client, request("gaming/1", "status", secret="test fixture"))
        snap = self.dispatcher.metrics.snapshot()
        self.assertEqual(snap["gaming/1:status"]["count"], 1)
        self.assertNotIn("secret", str(snap))

    def test_native_peer_credential(self):
        a, b = socket.socketpair()
        with a, b:
            self.assertEqual(ipc.authorized(a), os.geteuid() == 0)


if __name__ == "__main__":
    unittest.main()
