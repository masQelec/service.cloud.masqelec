import threading
import unittest

from lib import gaming_ipc as ipc


class ReloadBarrierTests(unittest.TestCase):

    def setUp(self):
        self.dispatcher = ipc.Dispatcher(
            {},
            "2.3.43",
        )

        self.request = {
            "transport": ipc.VERSION,
            "id": "test",
            "protocol": "transport/1",
            "request": {
                "operation": "capabilities",
            },
        }

    def test_idle_reload(self):
        self.assertTrue(
            self.dispatcher.begin_reload()
        )

        self.assertFalse(
            self.dispatcher.begin_reload()
        )

    def test_active_request_blocks_reload(self):
        self.assertTrue(
            self.dispatcher.enter_request()
        )

        try:
            self.assertFalse(
                self.dispatcher.begin_reload()
            )
        finally:
            self.dispatcher.leave_request()

        self.assertTrue(
            self.dispatcher.begin_reload()
        )

    def test_closed_barrier_rejects_dispatch(self):
        self.assertTrue(
            self.dispatcher.begin_reload()
        )

        response, negotiated = self.dispatcher.handle(
            self.request, True
        )

        self.assertEqual(
            response["error"]["code"],
            "BUSY_NOT_DISPATCHED",
        )

        self.assertTrue(negotiated)

    def test_cancel_restores_admission(self):
        self.assertTrue(
            self.dispatcher.begin_reload()
        )

        self.dispatcher.cancel_reload()

        response, negotiated = self.dispatcher.handle(
            self.request, False
        )

        self.assertEqual(
            response["response"]["result"],
            "OK",
        )

        self.assertTrue(negotiated)

        self.assertEqual(
            self.dispatcher.active_requests, 0
        )

    def test_real_concurrent_request(self):
        entered = threading.Event()
        release = threading.Event()

        def handler(request):
            entered.set()

            if not release.wait(5):
                raise RuntimeError("Test timeout")

            return {"result": "OK"}

        dispatcher = ipc.Dispatcher(
            {"gaming/1": handler},
            "2.3.43",
        )

        request = {
            "transport": ipc.VERSION,
            "id": "concurrent",
            "protocol": "gaming/1",
            "request": {
                "operation": "status",
            },
        }

        results = []

        thread = threading.Thread(
            target=lambda: results.append(
                dispatcher.handle(request, True)
            )
        )

        thread.start()

        try:
            self.assertTrue(entered.wait(2))

            self.assertFalse(
                dispatcher.begin_reload()
            )
        finally:
            release.set()
            thread.join(5)

        self.assertFalse(thread.is_alive())

        self.assertEqual(
            results[0][0]["response"]["result"],
            "OK",
        )

        self.assertTrue(
            dispatcher.begin_reload()
        )

    def test_handler_failure_releases_request(self):
        def handler(request):
            raise RuntimeError("Simulated failure")

        dispatcher = ipc.Dispatcher(
            {"gaming/1": handler},
            "2.3.43",
        )

        request = {
            "transport": ipc.VERSION,
            "id": "failure",
            "protocol": "gaming/1",
            "request": {
                "operation": "status",
            },
        }

        response, _ = dispatcher.handle(
            request, True
        )

        self.assertEqual(
            response["error"]["code"],
            "DISPATCH_UNCERTAIN",
        )

        self.assertEqual(
            dispatcher.active_requests, 0
        )

        self.assertTrue(
            dispatcher.begin_reload()
        )


if __name__ == "__main__":
    unittest.main()
