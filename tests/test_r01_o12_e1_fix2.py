"""Authenticated backend status with accumulated IPC metrics and overlay fencing."""
import json
import os
from pathlib import Path
import socket
import sys
import threading
import unittest
from unittest.mock import patch

from lib import cloud_daemon as daemon


def frame(mode="NORMAL", metrics=100):
    return json.dumps({"version":1,"mode":mode,"storage":{"link":"UP"},
        "ticks":9442,"gaming_ipc_metrics":{"operations":{
            "gaming-mixed/1/status-stage:fixture-%d" % i:
                {"count":349,"samples":256,"p50_ms":215.890919,"p95_ms":282.112125}
            for i in range(metrics)}}},separators=(",",":")).encode()+b"\n"


class Status(unittest.TestCase):
    def exchange(self, raw, *, expected_pid=None):
        # AF_UNIX socketpair exercises real reads and SO_PEERCRED without
        # requiring permission to bind a filesystem socket in the test sandbox.
        client, server = socket.socketpair()
        errors=[]
        class Connected:
            def __enter__(self):
                return self
            def __exit__(self, *exc):
                client.close()
            def connect(self, path):
                self.path=path
            def __getattr__(self, name):
                return getattr(client,name)
        def run():
            try:
                with server:
                    server.settimeout(2)
                    if server.recv(64) != b"status\n":
                        return
                    try:
                        for offset in range(0,len(raw),4096):
                            server.sendall(raw[offset:offset+4096])
                    except (BrokenPipeError,ConnectionResetError):
                        pass
            except Exception as error:
                errors.append(error)
        thread=threading.Thread(target=run)
        thread.start()
        try:
            with patch.object(daemon.socket,"socket",return_value=Connected()):
                result=daemon.status(Path("/unused"),expected_pid=expected_pid)
        finally:
            client.close()
            thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertFalse(errors)
        return result

    def test_large_metrics_actual_socket_and_pid(self):
        raw=frame()
        self.assertGreater(len(raw),8192)
        self.assertEqual(self.exchange(raw,expected_pid=os.getpid()),json.loads(raw))

    def test_legacy_and_active_modes(self):
        for mode in ("NORMAL","GAMING","DRAINING"):
            with self.subTest(mode=mode):
                self.assertEqual(self.exchange(frame(mode,1))["mode"],mode)

    def test_limit_exact_and_exceeded(self):
        raw=frame(metrics=0)
        exact=raw[:-1]+b" "*(daemon.MAX_STATUS_RESPONSE-len(raw))+b"\n"
        self.assertEqual(len(exact),daemon.MAX_STATUS_RESPONSE)
        self.assertEqual(self.exchange(exact)["mode"],"NORMAL")
        self.assertIsNone(self.exchange(exact[:-1]+b" \n"))

    def test_malformed_truncated_unknown(self):
        for raw in (frame()[:-1],b"bad\n",b'{"version":true,"mode":"NORMAL","storage":{}}\n',
                    b'{"version":1,"mode":"UNKNOWN","storage":{}}\n',
                    b'{"version":1,"mode":"GAMING","mode":"NORMAL","storage":{}}\n',
                    b'{"version":1,"mode":"NORMAL","storage":null}\n'):
            with self.subTest(raw=raw[:64]):
                self.assertIsNone(self.exchange(raw))

    def test_wrong_pid_and_uid(self):
        self.assertIsNone(self.exchange(frame(),expected_pid=os.getpid()+1))
        with patch.object(daemon,"peer_credentials",return_value=(os.getpid(),os.geteuid()+1,0)):
            self.assertIsNone(self.exchange(frame(),expected_pid=os.getpid()))

    def test_missing_socket(self):
        with patch.object(daemon.socket,"socket",side_effect=FileNotFoundError):
            self.assertIsNone(daemon.status(Path("/missing")))


class OverlayStatus(unittest.TestCase):
    def setUp(self):
        tools=Path(__file__).resolve().parents[1]/"service.cloud.masqelec/tools"
        sys.path.insert(0,str(tools))
        self.addCleanup(sys.path.remove,str(tools))
        import gaming_e1_overlay as overlay
        self.overlay=overlay

    def test_unavailable_not_gaming(self):
        o=self.overlay
        backend={"ActiveState":"active","MainPID":"3375","InvocationID":"prior"}
        with patch.object(o,"unit",return_value=backend), patch.object(daemon,"status",return_value=None):
            with self.assertRaisesRegex(ValueError,"BACKEND_STATUS_UNAVAILABLE"):
                o.backend_normal_snapshot()
        with patch.object(o,"unit",return_value=backend), patch.object(daemon,"status",return_value={"mode":"GAMING"}):
            with self.assertRaisesRegex(ValueError,"BACKEND_NOT_NORMAL"):
                o.backend_normal_snapshot()

    def test_normal_pinned_to_same_invocation(self):
        o=self.overlay
        backend={"ActiveState":"active","MainPID":"3375","InvocationID":"prior"}
        snapshot={"units":{o.BACKEND:backend}}
        with patch.object(o,"unit",return_value=backend), patch.object(daemon,"status",return_value={"mode":"NORMAL"}) as status, patch.object(o,"protected",return_value=snapshot):
            self.assertEqual(o.backend_normal_snapshot(),snapshot)
            status.assert_called_once_with(expected_pid=3375)
        with patch.object(o,"unit",return_value=backend), patch.object(daemon,"status",return_value={"mode":"NORMAL"}), patch.object(o,"protected",return_value={"units":{o.BACKEND:dict(backend,InvocationID="changed")}}):
            with self.assertRaisesRegex(ValueError,"BACKEND_STATUS_CHANGED"):
                o.backend_normal_snapshot()
