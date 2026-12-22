"""Regression coverage for the complete IPC reload boundary."""

import ast
import socket
import threading
import unittest

from pathlib import Path
from contextlib import ExitStack
from unittest.mock import patch, Mock

from lib import gaming_ipc as ipc
from lib import cloud_daemon
from lib import backend_reload


class ReloadFinalTests(unittest.TestCase):

    def test_response_in_progress_blocks_reload(self):
        dispatcher = ipc.Dispatcher({}, "2.3.43")

        sending = threading.Event()
        release = threading.Event()
        errors = []

        request = {
            "transport": ipc.VERSION,
            "id": "reload-test",
            "protocol": "transport/1",
            "request": {"operation": "capabilities"},
        }

        server, client = socket.socketpair()

        original_send = ipc.send

        def delayed_send(sock, raw):
            sending.set()

            if not release.wait(5):
                raise TimeoutError("Test response timeout")

            original_send(sock, raw)

        def worker():
            try:
                ipc.connection(
                    server,
                    dispatcher,
                    lambda: release.is_set(),
                    authenticate=lambda sock: True,
                )
            except Exception as exc:
                errors.append(exc)

        thread = threading.Thread(target=worker)

        try:
            with patch.object(ipc, "send", delayed_send):
                thread.start()

                original_send(client, ipc.encode(request))

                self.assertTrue(sending.wait(5))

                self.assertEqual(dispatcher.active_requests, 1)
                self.assertFalse(dispatcher.begin_reload())

                release.set()

                response = ipc.decode(ipc.receive(client))

                self.assertEqual(response["id"], "reload-test")
                self.assertEqual(
                    response["response"]["result"], "OK"
                )

                thread.join(5)

                self.assertFalse(thread.is_alive())
                self.assertFalse(errors)
                self.assertEqual(dispatcher.active_requests, 0)
                self.assertTrue(dispatcher.begin_reload())

        finally:
            release.set()
            client.close()
            server.close()

            if thread.is_alive():
                thread.join(5)

            dispatcher.cancel_reload()

    def test_closed_admission_rejects_dispatch(self):
        handler = Mock(return_value={"result": "OK"})

        dispatcher = ipc.Dispatcher(
            {"gaming/1": handler}, "2.3.43"
        )

        self.assertTrue(dispatcher.begin_reload())

        request = {
            "transport": ipc.VERSION,
            "id": "closed",
            "protocol": "gaming/1",
            "request": {"operation": "status"},
        }

        response, negotiated = dispatcher.handle(
            request, True
        )

        self.assertEqual(
            response["error"]["code"],
            "BUSY_NOT_DISPATCHED",
        )

        handler.assert_not_called()

    def test_shutdown_guard_retains_admission(self):
        from contextlib import contextmanager

        worker = cloud_daemon.Daemon(
            Path("/unused/profile"),
            Path("/unused/runtime"),
            "test-boot",
            "2.3.43",
        )

        worker.revision_detector = Mock()
        worker.revision_detector.changed.return_value = True

        dispatcher = ipc.Dispatcher({}, "2.3.43")
        worker.ipc = dispatcher

        events = []

        @contextmanager
        def admission(current):
            self.assertTrue(current.ipc.begin_reload())
            events.append("closed")

            try:
                yield True
            finally:
                current.ipc.cancel_reload()
                events.append("released")

        with patch.object(
            cloud_daemon, "operating_mode",
            return_value="NORMAL",
        ), patch.object(
            backend_reload, "admission", admission
        ):
            with ExitStack() as guard:
                self.assertTrue(
                    worker.check_backend_revision(guard)
                )

                self.assertTrue(worker.reload_requested)
                self.assertTrue(dispatcher.reload_closed)

                self.assertEqual(events, ["closed"])
                self.assertFalse(dispatcher.enter_request())

            self.assertFalse(dispatcher.reload_closed)
            self.assertEqual(events, ["closed", "released"])

    def test_no_duplicate_dispatcher_methods(self):
        tree = ast.parse(
            Path(ipc.__file__).read_text()
        )

        dispatcher = next(
            node for node in tree.body
            if isinstance(node, ast.ClassDef)
            and node.name == "Dispatcher"
        )

        methods = [
            node.name for node in dispatcher.body
            if isinstance(node, ast.FunctionDef)
        ]

        self.assertEqual(len(methods), len(set(methods)))


if __name__ == "__main__":
    unittest.main()
