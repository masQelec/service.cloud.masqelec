import ast
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call

SOURCE = Path(__file__).resolve().parents[1] / "service.cloud.masqelec/service.py"


def load(**env):
    tree = ast.parse(SOURCE.read_text())
    selected = [n for n in tree.body if getattr(n, "name", "").startswith("_library_priority_")]
    exec(compile(ast.Module(body=selected, type_ignores=[]), str(SOURCE), "exec"), env)
    return env


class PriorityTests(unittest.TestCase):
    def scenario(self, states, gates, times, *, started=True, finished=True, kind="scan", result="completed"):
        gate = Mock(side_effect=gates)
        mon = SimpleNamespace(started=started, finished=finished, result=result,
                              abortRequested=lambda: False, waitForAbort=lambda _: False)
        pending = Mock()
        env = load(quiesce=SimpleNamespace(ROOT=None, closed=gate),
                   time=SimpleNamespace(monotonic=Mock(side_effect=times)))
        rpc = env["_library_priority_status"] = Mock(side_effect=states)
        outcome = env["_library_priority_wait"](mon, pending, kind, 0, 5, 10)
        return outcome, pending, rpc

    def test_running_scan_waits_for_native_drain_even_after_finished_event(self):
        outcome, pending, rpc = self.scenario([True, False], [False]*4, [1, 2])
        self.assertEqual(outcome, "completed")
        pending.unlink.assert_called_once_with(missing_ok=True)
        self.assertEqual(rpc.call_count, 2)

    def test_cancel_before_start_is_deferred_and_removes_confirmed_intent(self):
        outcome, pending, rpc = self.scenario([True, False], [True], [1, 2],
                                              started=False, finished=False)
        self.assertEqual(outcome, "deferred")
        pending.unlink.assert_called_once_with(missing_ok=True)
        self.assertEqual(rpc.call_args_list, [call(cancel=True), call(cancel=True)])

    def test_admission_after_start_stays_interrupted(self):
        outcome, pending, rpc = self.scenario([True, False], [False,False,True], [1,2])
        self.assertEqual(outcome, "deferred")
        pending.unlink.assert_called_once_with(missing_ok=True)
        rpc.assert_called_with(cancel=True)

    def test_missing_native_proof_retains_intent(self):
        outcome, pending, _ = self.scenario([None], [False,False], [10])
        self.assertEqual(outcome, "unknown")
        pending.unlink.assert_not_called()

    def test_idle_without_event_never_means_success(self):
        outcome, pending, _ = self.scenario([False], [False,False], [5],
                                           started=False, finished=False)
        self.assertEqual(outcome, "unknown")
        pending.unlink.assert_called_once_with(missing_ok=True)

    def test_clean_requires_positive_result(self):
        outcome, pending, _ = self.scenario([False], [False,False], [1],
                                           kind="clean", result="cancelled")
        self.assertEqual(outcome, "cancelled")
        pending.unlink.assert_called_once_with(missing_ok=True)

    def test_native_response_strict(self):
        for version, pending, expected in ((1,False,False),(1,True,True),(True,False,None),
                                            (2,False,None),(1,0,None)):
            rpc = Mock(return_value=json.dumps({"jsonrpc":"2.0","id":"r31-library",
                                               "result":{"version":version,"pending":pending}}))
            env = load(json=json, xbmc=SimpleNamespace(executeJSONRPC=rpc))
            self.assertIs(env["_library_priority_status"](cancel=True), expected)
            self.assertEqual(json.loads(rpc.call_args.args[0])["params"], {"cancel":True})

    def test_unconfirmed_record_demoted(self):
        q = SimpleNamespace(read_state=Mock(return_value={"cooperative":True, "pid":7}),
                            write_state=Mock())
        env = load(quiesce=q)
        path = Path("/fixture/kodi-job-1")
        env["_library_priority_demote"](path)
        q.write_state.assert_called_once_with(path.parent, path.name, {"cooperative":False,"pid":7})

    def test_declined_admission_does_not_submit(self):
        q = SimpleNamespace(ROOT=None, closed=Mock(return_value=True), kodi_job=Mock())
        rpc = Mock()
        env = load(quiesce=q, jsonrpc_utils=SimpleNamespace(jsonrpc_call=rpc))
        mon = SimpleNamespace(abortRequested=lambda:False)
        self.assertEqual(env["_library_priority_execute"]("scan",mon,None,5,10), "deferred")
        q.kodi_job.assert_not_called()
        rpc.assert_not_called()

    def test_gate_closes_after_intent_before_submit(self):
        marker = Mock()
        q = SimpleNamespace(ROOT=None, closed=Mock(side_effect=[False,True]),
                            kodi_job=Mock(return_value=marker), read_state=Mock(return_value=None),
                            write_state=Mock())
        rpc = Mock()
        env = load(quiesce=q, jsonrpc_utils=SimpleNamespace(jsonrpc_call=rpc))
        mon = SimpleNamespace(abortRequested=lambda:False)
        self.assertEqual(env["_library_priority_execute"]("clean",mon,None,5,10), "deferred")
        q.kodi_job.assert_called_once_with("clean", cooperative=True)
        marker.unlink.assert_called_once_with(missing_ok=True)
        rpc.assert_not_called()
