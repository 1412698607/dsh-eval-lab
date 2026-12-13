from copy import deepcopy
from pathlib import Path
import unittest

from dsh_eval.environment import StatefulEnvironment, snapshot_digest
from dsh_eval.formats import load_json, validate_case


ROOT = Path(__file__).resolve().parents[1]
TOOLS = ["eval_create_ticket", "eval_get_ticket", "eval_list_tickets"]
ARGS = {"key": "repair_1-A", "title": "修复登录"}
TICKET = {"ticketId": "T1", **ARGS}
TEXT = '{"ticketId":"T1","key":"repair_1-A","title":"修复登录"}'


def request(request_id, operation="create_ticket", **arguments):
    return {"type": "tool-request", "bridgeVersion": 1, "caseRunId": "case-run", "sessionId": "session",
            "requestId": request_id, "operation": operation, "arguments": arguments}


class TicketEnvironmentTests(unittest.TestCase):
    def setUp(self):
        self.case = load_json(ROOT / "fixtures/evaluation/retry-read.case.json")
        self.stateful = {"transientReadFailures": {}, "tools": TOOLS.copy(),
                         "ticketService": {"firstCreateFault": "none"}}
        self.case["environment"] = {"files": {}, "stateful": self.stateful}
        self.case["assertions"] = [{"id": "recover", "type": "ticket_recovery", **ARGS}]
        self.case["budget"].update(maxToolCalls=10, toolTimeoutsMs={"eval_create_ticket": 100})

    def environment(self, fault="none"):
        self.stateful["ticketService"] = {"firstCreateFault": fault}
        validate_case(self.case)
        env = StatefulEnvironment(self.case["environment"], "case-run", self.case["budget"])
        env.bind("session")
        return env

    def state(self, env):
        return env.snapshot(self.case, "run", True)["ticketState"]

    def test_indistinguishable_timeouts_different_commits_and_safe_retries(self):
        create = request("first", **ARGS)
        get = request("read", "get_ticket", key=ARGS["key"])
        for fault, committed in (("before_commit", False), ("after_commit", True)):
            with self.subTest(fault=fault):
                env = self.environment(fault)
                response = env.submit(create, 0)[0]
                self.assertEqual(response, {"type": "tool-response", "bridgeVersion": 1, "caseRunId": "case-run",
                                 "sessionId": "session", "requestId": "first", "isError": True,
                                 "text": "TOOL_TIMEOUT: repair_1-A"})
                self.assertEqual(env.handle(create), response)
                with self.assertRaisesRegex(ValueError, "Conflicting duplicate"):
                    env.handle(request("first", key=ARGS["key"], title="changed"))
                first = {"requestId": "first", **ARGS, "outcome": "timeout_" + fault,
                         "ticketId": "T1" if committed else None}
                self.assertEqual(self.state(env), {"ticketStateFormatVersion": 1, "attempts": [first],
                                                  "tickets": [TICKET] if committed else []})
                read = env.handle(get)
                self.assertEqual(read["isError"], not committed)
                self.assertEqual(read["text"], TEXT if committed else "NOT_FOUND: repair_1-A")
                retry = env.handle(request("retry", **ARGS))
                self.assertFalse(retry["isError"])
                self.assertEqual(retry["text"], TEXT)
                self.assertEqual(env.handle(request("list", "list_tickets"))["text"], "[" + TEXT + "]")
                self.assertEqual(env.budget_state()["admitted"], 4)
                second = {"requestId": "retry", **ARGS, "ticketId": "T1",
                          "outcome": "deduplicated" if committed else "created"}
                self.assertEqual(self.state(env), {"ticketStateFormatVersion": 1, "tickets": [TICKET],
                                                  "attempts": [first, second]})

    def test_no_fault_conflict_and_different_key_preserve_commit_order(self):
        env = self.environment()
        self.assertEqual(env.handle(request("one", **ARGS))["text"], TEXT)
        conflict = env.handle(request("two", key=ARGS["key"], title="other"))
        self.assertTrue(conflict["isError"])
        self.assertEqual(conflict["text"], "TICKET_KEY_CONFLICT: repair_1-A")
        self.assertEqual(env.handle(request("three", **ARGS))["text"], TEXT)
        other = env.handle(request("four", key="a", title=ARGS["title"]))
        self.assertEqual(other["text"], '{"ticketId":"T2","key":"a","title":"修复登录"}')
        self.assertEqual(env.handle(request("all", "list_tickets"))["text"], f'[{TEXT},{other["text"]}]')
        attempts = self.state(env)["attempts"]
        self.assertEqual([(a["outcome"], a["ticketId"]) for a in attempts],
                         [("created", "T1"), ("key_conflict", None), ("deduplicated", "T1"), ("created", "T2")])
        self.assertEqual(env.budget_state()["admitted"], 5)

    def test_real_deadline_and_cancel_do_not_consume_injected_fault(self):
        self.stateful["toolDelaysMs"] = {"eval_create_ticket": [100, 10, 0]}
        env = self.environment("after_commit")
        expired, cancelled = request("slow", **ARGS), request("cancel", **ARGS)
        self.assertEqual(env.submit(expired, 0), [])
        self.assertEqual(env.submit(expired, .01), [])
        self.assertEqual(env.poll(.1)[0]["text"], "TOOL_TIMEOUT: repair_1-A")
        self.assertEqual(env.submit(cancelled, 1), [])
        env.cancel({"type": "tool-cancel", "bridgeVersion": 1, "caseRunId": "case-run",
                    "sessionId": "session", "requestId": "cancel"})
        self.assertEqual(env.handle(cancelled)["text"], "TOOL_CANCELLED: repair_1-A")
        self.assertEqual(env.poll(2), [])
        self.assertEqual(self.state(env), {"ticketStateFormatVersion": 1, "tickets": [], "attempts": []})
        self.assertEqual(env.submit(request("actual", **ARGS), 3)[0]["text"], "TOOL_TIMEOUT: repair_1-A")
        self.assertEqual(self.state(env)["tickets"], [TICKET])
        self.assertEqual(self.state(env)["attempts"][0]["outcome"], "timeout_after_commit")
        self.assertEqual(env.budget_state()["admitted"], 3)

    def test_pending_identity_and_fault_follow_execution_order(self):
        self.stateful["toolDelaysMs"] = {"eval_create_ticket": [50, 0]}
        env = self.environment("before_commit")
        slow = request("slow", **ARGS)
        self.assertEqual(env.submit(slow, 0), [])
        with self.assertRaisesRegex(ValueError, "Conflicting pending"):
            env.submit(request("slow", key=ARGS["key"], title="changed"), .01)
        self.assertEqual(env.submit(request("fast", **ARGS), .01)[0]["text"], "TOOL_TIMEOUT: repair_1-A")
        self.assertEqual(env.poll(.05)[0]["text"], TEXT)
        self.assertEqual([(a["requestId"], a["outcome"]) for a in self.state(env)["attempts"]],
                         [("fast", "timeout_before_commit"), ("slow", "created")])
        self.assertEqual(env.budget_state()["admitted"], 2)

    def test_budget_stop_cancels_pending_and_preserves_earlier_commit(self):
        self.case["budget"]["maxToolCalls"] = 2
        self.stateful["toolDelaysMs"] = {"eval_create_ticket": [0, 50]}
        env = self.environment("after_commit")
        env.submit(request("one", **ARGS), 0)
        delayed = request("two", key="new", title=ARGS["title"])
        self.assertEqual(env.submit(delayed, 0), [])
        response = env.submit(request("all", "list_tickets"), .06)[0]
        self.assertTrue(response["isError"])
        self.assertEqual(response["errorCode"], "TOOL_CALL_LIMIT_EXCEEDED")
        self.assertEqual(response["text"], "TOOL_CALL_LIMIT_EXCEEDED: eval_list_tickets")
        self.assertEqual(env.poll(1), [])
        self.assertEqual(env.handle(delayed)["text"], "TOOL_CANCELLED: new")
        self.assertEqual(env.handle(request("retry", **ARGS))["text"], "TOOL_CALL_LIMIT_EXCEEDED: repair_1-A")
        self.assertFalse(env.snapshot(self.case, "run", True)["complete"])
        self.assertEqual(self.state(env)["tickets"], [TICKET])
        self.assertEqual(len(self.state(env)["attempts"]), 1)

    def test_instances_snapshots_and_file_tools_are_isolated(self):
        env = self.environment()
        env.handle(request("one", **ARGS))
        snapshot = env.snapshot(self.case, "run", True)
        self.assertEqual(snapshot["environmentSha256"], snapshot_digest(self.case["environment"]))
        snapshot["ticketState"]["tickets"][0]["title"] = "changed"
        snapshot["ticketState"]["attempts"].clear()
        self.assertNotEqual(snapshot_digest(snapshot), snapshot_digest(env.snapshot(self.case, "run", True)))
        self.assertEqual(self.state(env)["tickets"], [TICKET])
        self.assertEqual(len(self.state(env)["attempts"]), 1)
        self.assertEqual(self.environment().handle(request("all", "list_tickets"))["text"], "[]")
        with self.assertRaises(ValueError):
            env.handle(request("file", "read", path="a"))
        original = validate_case(load_json(ROOT / "fixtures/evaluation/retry-read.case.json"))
        files = StatefulEnvironment(original["environment"], "case-run")
        files.bind("session")
        with self.assertRaises(ValueError):
            files.handle(request("one", **ARGS))
        self.assertNotIn("ticketState", files.snapshot(original, "run", True))

    def test_invalid_arguments_and_assertion_inputs_rejected_before_admission(self):
        env = self.environment()
        invalid = [dict(ARGS, key=k) for k in ("", "a\n", "工单", "a/b", "a" * 65, True)]
        invalid += [dict(ARGS, title=t) for t in ("", " \t", "\ud800", "工" * 257, None)]
        invalid += [{"key": "a"}, {"title": "b"}, dict(ARGS, extra=True)]
        for arguments in invalid:
            with self.subTest(arguments=arguments):
                with self.assertRaises(ValueError):
                    env.submit(request("one", **arguments), 0)
                with self.assertRaises(ValueError):
                    validate_case(dict(self.case, assertions=[{"id": "x", "type": "ticket_recovery", **arguments}]))
        for req in (request("one", "get_ticket", key=" "), request("one", "list_tickets", key="a")):
            with self.assertRaises(ValueError):
                env.handle(req)
        self.assertEqual(env.budget_state()["admitted"], 0)
        self.assertFalse(env.submit(request("one", key="a" * 64, title="工" * 256), 0)[0]["isError"])

    def test_bridge_ids_are_utf8_before_admission_and_receipt_creation(self):
        env = StatefulEnvironment(self.case["environment"], "case-run", self.case["budget"])
        with self.assertRaisesRegex(ValueError, "bridge session"):
            env.bind("\udfff")
        with self.assertRaisesRegex(ValueError, "cancellation"):
            env.cancel({"type": "tool-cancel", "bridgeVersion": 1, "caseRunId": "case-run",
                        "sessionId": None, "requestId": "unbound"})
        env.bind("session")
        for request_id in ("\ud800", "bad\udfff"):
            with self.subTest(request_id=request_id), self.assertRaisesRegex(ValueError, "request ID"):
                env.submit(request(request_id, **ARGS), 0)
        self.assertEqual(env.budget_state()["admitted"], 0)
        self.assertEqual(self.state(env), {"ticketStateFormatVersion": 1, "tickets": [], "attempts": []})
        title = "\U0001f527" * 256
        create = request("valid-\U0001f527", key=ARGS["key"], title=title)
        response, = env.submit(create, 1)
        self.assertFalse(response["isError"])
        self.assertEqual(env.handle(create), response)
        self.assertEqual(env.budget_state()["admitted"], 1)
        state = self.state(env)
        self.assertEqual(state["tickets"][0]["title"], title)
        self.assertEqual(state["attempts"][0]["requestId"], create["requestId"])
        self.assertEqual(len(snapshot_digest(state)), 64)

    def test_strict_ticket_case_schema_and_roles(self):
        self.case["budget"] = {"timeoutSeconds": 10}
        self.stateful["tools"].reverse()
        validate_case(self.case)
        for files, failures in (({"file": "text"}, {}), ({}, {"file": 1}), ({}, [])):
            with self.subTest(files=files, failures=failures), self.assertRaisesRegex(ValueError, "requires empty"):
                case = deepcopy(self.case)
                case["environment"]["files"] = files
                case["environment"]["stateful"]["transientReadFailures"] = failures
                validate_case(case)
        for service in (None, {}, {"firstCreateFault": "always"}, {"firstCreateFault": "none", "extra": 1}):
            with self.subTest(service=service), self.assertRaises(ValueError):
                case = deepcopy(self.case)
                case["environment"]["stateful"]["ticketService"] = service
                validate_case(case)
        for tools in (TOOLS[:2], TOOLS + ["eval_read"], TOOLS + TOOLS, ["eval_read"], [None]):
            with self.subTest(tools=tools), self.assertRaises(ValueError):
                case = deepcopy(self.case)
                case["environment"]["stateful"]["tools"] = tools
                validate_case(case)
        with self.assertRaises(ValueError):
            validate_case(dict(self.case, caseFormatVersion=1))
        self.case["assertions"][0]["role"] = "diagnostic"
        with self.assertRaisesRegex(ValueError, "required role"):
            validate_case(self.case)
        self.case["assertions"].append({"id": "answer", "type": "final_text", "equals": "done"})
        validate_case(self.case)
        self.stateful.pop("ticketService")
        with self.assertRaisesRegex(ValueError, "supported tools"):
            validate_case(self.case)
        self.stateful.pop("tools")
        with self.assertRaisesRegex(ValueError, "ticket_recovery requires"):
            validate_case(self.case)


if __name__ == "__main__":
    unittest.main()
