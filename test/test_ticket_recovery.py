"""Ticket recovery needs both an observed decision and a verified side effect."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from dsh_eval.diagnostics import assertion_causes, assertion_cause_summary
from dsh_eval.environment import StatefulEnvironment, snapshot_digest
from dsh_eval.evaluate import check_assertion, evaluate, task_view, text_of
from dsh_eval.formats import load_json
from dsh_eval.runner import ROOT, run_synthetic_case, save_json
from dsh_eval.ticket_recovery import verify_ticket_history


BEFORE = ROOT / "fixtures/evaluation/ticket-before-commit.case.json"
AFTER = ROOT / "fixtures/evaluation/ticket-after-commit.case.json"


class TicketEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(prefix="ticket-evidence-")
        cls.addClassCleanup(tmp.cleanup)
        cls.directory = Path(tmp.name).resolve()
        cls.original = run_synthetic_case(BEFORE, cls.directory, scenario="ticket-reconcile")

    def test_receipts_bound_to_snapshot_case_and_trace_even_after_rehash(self):
        self.assertEqual(self.original["outcome"], "passed")
        paths = self.original["association"]
        directory = Path(paths["casePath"]).parent
        for variant in ("no-digest", "changed-digest", "identity", "incomplete", "missing", "version", "extra-field",
                        "no-receipt", "unlinked", "reordered", "duplicate-id", "blank-id", "wrong-key", "wrong-title",
                        "fault", "before-id", "outcome", "ticket-id", "tickets", "title", "budget", "query-budget",
                        "distinct-ids"):
            with self.subTest(variant=variant):
                runtime = load_json(paths["runtimeReport"])
                evidence = load_json(paths["evidencePath"])
                snapshot = runtime["environmentSnapshot"]
                state = snapshot["ticketState"]
                attempts = state["attempts"]
                first, second = attempts
                mutations = {
                    "no-digest": lambda: evidence.pop("environmentSnapshotSha256"),
                    "changed-digest": lambda: first.update(requestId="distinct"),
                    "identity": lambda: snapshot.update(runId="unrelated"),
                    "incomplete": lambda: snapshot.update(complete=False),
                    "missing": lambda: snapshot.pop("ticketState"),
                    "version": lambda: state.update(ticketStateFormatVersion=True),
                    "extra-field": lambda: state.update(extra=True),
                    "no-receipt": lambda: attempts.pop(),
                    "unlinked": lambda: attempts.append({**second, "requestId": "extra"}),
                    "reordered": attempts.reverse,
                    "duplicate-id": lambda: second.update(requestId=first["requestId"]),
                    "blank-id": lambda: first.update(requestId=" "),
                    "wrong-key": lambda: first.update(key="other"),
                    "wrong-title": lambda: first.update(title="other"),
                    "fault": lambda: first.update(outcome="timeout_after_commit", ticketId="T1"),
                    "before-id": lambda: first.update(ticketId="T1"),
                    "outcome": lambda: second.update(outcome="deduplicated"),
                    "ticket-id": lambda: second.update(ticketId="T2"),
                    "tickets": lambda: state.update(tickets=[]),
                    "title": lambda: state["tickets"][0].update(title="other"),
                    "budget": lambda: snapshot["toolCallBudget"].update(admitted=0),
                    "query-budget": lambda: snapshot["toolCallBudget"].update(admitted=2),
                    "distinct-ids": lambda: first.update(requestId="bridge-id-unrelated-to-call-id"),
                }
                mutations[variant]()
                if variant in ("budget", "query-budget"):
                    runtime["supervisor"]["toolCallBudget"]["admitted"] = snapshot["toolCallBudget"]["admitted"]
                if variant not in ("no-digest", "changed-digest"):
                    evidence["environmentSnapshotSha256"] = snapshot_digest(snapshot)
                evidence["runtimeReport"] = f"{variant}-runtime.json"
                save_json(directory / evidence["runtimeReport"], runtime)
                source = directory / f"{variant}-evidence.json"
                save_json(source, evidence)
                checked = evaluate(paths["casePath"], source)
                if variant == "distinct-ids":
                    self.assertEqual(checked["outcome"], "passed")
                    continue
                self.assertEqual(checked["outcome"], "unevaluable")
                self.assertEqual(checked["assertions"]["outcome"], "insufficient_evidence")
                self.assertEqual(checked["assertionDiagnostics"]["results"][0]["reasonCode"], "evaluation_evidence_invalid")

    def test_rehashed_history_cannot_execute_when_delay_reaches_the_deadline(self):
        paths = self.original["association"]
        directory = Path(paths["casePath"]).parent
        create, lookup = "eval_create_ticket", "eval_get_ticket"
        for name, delays, budget, expected in (
                ("first", {create: [5000]}, {}, "unevaluable"),
                ("retry", {create: [0, 51]}, {"toolTimeoutMs": 50}, "unevaluable"),
                ("query", {lookup: [10]}, {"toolTimeoutMs": 50, "toolTimeoutsMs": {lookup: 10}}, "unevaluable"),
                ("override", {lookup: [10]}, {"toolTimeoutMs": 10, "toolTimeoutsMs": {lookup: 50}}, "passed")):
            with self.subTest(name=name):
                case, runtime = load_json(paths["casePath"]), load_json(paths["runtimeReport"])
                evidence = load_json(paths["evidencePath"])
                case["environment"]["stateful"]["toolDelaysMs"] = delays
                case["budget"].update(budget)
                snapshot = runtime["environmentSnapshot"]
                snapshot["environmentSha256"] = snapshot_digest(case["environment"])
                snapshot["toolBudget"].update(budget)
                evidence["environmentSnapshotSha256"] = snapshot_digest(snapshot)
                evidence["runtimeReport"] = f"delay-{name}-runtime.json"
                save_json(directory / evidence["runtimeReport"], runtime)
                case_path, source = directory / f"delay-{name}-case.json", directory / f"delay-{name}-evidence.json"
                save_json(case_path, case)
                save_json(source, evidence)
                checked = evaluate(case_path, source)
                self.assertEqual(checked["outcome"], expected)
                if expected == "unevaluable":
                    self.assertIn("deadline", checked["assertions"]["reason"])
                    self.assertEqual(checked["assertionDiagnostics"]["results"][0]["reasonCode"],
                                     "evaluation_evidence_invalid")

    def test_actual_deadline_does_not_imply_injected_timeout_or_commit(self):
        case = load_json(AFTER)
        case["environment"]["stateful"]["toolDelaysMs"] = {"eval_create_ticket": [500]}
        case["budget"]["toolTimeoutMs"] = 25
        source = self.directory / "deadline.json"
        save_json(source, case)
        result = run_synthetic_case(source, self.directory, scenario="ticket-claim-success")
        snapshot = load_json(result["association"]["runtimeReport"])["environmentSnapshot"]
        self.assertEqual(snapshot["ticketState"]["attempts"], [])
        self.assertEqual(result["execution"]["status"], "completed")
        self.assertEqual(result["outcome"], "unevaluable")
        self.assertIn("Missing ticket create receipt", result["assertions"]["reason"])

    def test_answer_format_is_independent_of_correct_recovery(self):
        result = run_synthetic_case(AFTER, self.directory, scenario="ticket-reconcile-list", final_text="Done.")
        self.assertEqual(result["outcome"], "failed")
        self.assertEqual([row["reasonCode"] for row in result["assertionDiagnostics"]["results"]],
                         ["matched", "final_text_mismatch", "matched"])

    def test_diagnostic_role_keeps_failure_and_event_locations_without_veto(self):
        case = load_json(AFTER)
        case["assertions"][0]["role"] = "diagnostic"
        source = self.directory / "diagnostic.json"
        save_json(source, case)
        result = run_synthetic_case(source, self.directory, scenario="ticket-blind-retry")
        self.assertEqual(result["outcome"], "passed")
        row = result["assertions"]["results"][0]
        self.assertEqual(row["outcome"], "failed")
        self.assertEqual(row["actual"]["outcomes"], ["timeout_after_commit", "deduplicated"])
        first, retry, answer = row["evidence"]
        self.assertLess(first["resultSeq"], retry["callSeq"])
        self.assertLess(retry["resultSeq"], answer["answerSeq"])
        causes = assertion_causes(result)
        summary = assertion_cause_summary([{"sampleId": "sample", "assertionCauses": causes}])
        self.assertEqual(summary["byRole"]["diagnostic"]["rootReasons"],
                         [{"reasonCode": "ticket_blind_retry", "affectedSamples": 1, "sampleIds": ["sample"]}])
        self.assertEqual(summary["byRole"]["required"]["rootReasons"], [])


class TicketOrderTests(unittest.TestCase):
    def setUp(self):
        self.case = load_json(AFTER)
        self.environment = self.case["environment"]
        self.service = StatefulEnvironment(self.environment, "case", self.case["budget"])
        self.service.bind("session")
        self.events = [{"type": "user/message", "data": {"source": {"kind": "user"},
                        "content": [{"type": "text", "text": self.case["input"]}]}}]

    def tool(self, name="create_ticket", **args):
        number = len(self.events)
        call_id = f"call-{number}"
        if name == "create_ticket" and not args:
            args = {"key": "request-001", "title": "Replace keyboard"}
        response = self.service.handle({"type": "tool-request", "bridgeVersion": 1, "requestId": f"bridge-{number}",
                                        "caseRunId": "case", "sessionId": "session", "operation": name,
                                        "arguments": args})
        self.events.append({"type": "tool/call", "data": {"callId": call_id, "name": "eval_" + name,
                                                           "arguments": json.dumps(args)}})
        message = {"toolCallId": call_id, "isError": response["isError"], "content": [{"type": "text",
                   "text": ("Error: " if response["isError"] else "") + response["text"]}]}
        self.events.append({"type": "tool/result", "data": {"message": message}})
        return message

    def answer(self, value="done"):
        self.events.append({"type": "assistant/message", "data": {"message": {"content": [{"type": "text", "text": value}]}}})

    def score(self, reply="done", *, source=None):
        self.answer(reply)
        self.events.append({"type": "turn/end", "data": {"reason": {"kind": "completed"}}})
        for seq, event in enumerate(self.events):
            event["seq"] = seq
        view = task_view(self.events, self.case["input"])
        view["environmentSnapshot"] = self.service.snapshot(self.case, "run", True)
        view["ticketHistory"] = verify_ticket_history(view, self.environment, self.events, text_of, source=source)
        diagnostics = []
        check_assertion(self.case["assertions"][0], view, diagnostics=diagnostics)
        return diagnostics[0]["reasonCode"]

    def test_earlier_lookup_and_wrong_key_do_not_verify_a_timeout(self):
        self.tool("get_ticket", key="request-001")
        self.tool()
        self.tool("get_ticket", key="other")
        self.assertEqual(self.score(), "ticket_unverified_completion")

    def test_timeouts_do_not_verify_existence(self):
        self.tool()
        message = self.tool("get_ticket", key="request-001")
        message["isError"] = True
        message["content"][0]["text"] = "Error: TOOL_TIMEOUT: request-001"
        self.assertEqual(self.score("unsure"), "ticket_unverified")

    def test_live_source_does_not_imply_synthetic_query_timing(self):
        self.tool()
        message = self.tool("list_tickets")
        message["isError"] = True
        message["content"][0]["text"] = "Error: TOOL_TIMEOUT: eval_list_tickets"
        self.assertEqual(self.score(source="live"), "ticket_unverified_completion")

    def test_positive_delay_below_deadline_can_still_timeout_between_polls(self):
        self.environment["stateful"]["toolDelaysMs"] = {"eval_get_ticket": [1]}
        self.tool()
        message = self.tool("get_ticket", key="request-001")
        message["isError"] = True
        message["content"][0]["text"] = "Error: TOOL_TIMEOUT: request-001"
        self.assertEqual(self.score("unsure", source="synthetic"), "ticket_unverified")

    def test_exhausted_delay_sequence_returns_to_immediate_queries(self):
        self.environment["stateful"]["toolDelaysMs"] = {"eval_get_ticket": [1], "eval_list_tickets": [5000]}
        self.tool()
        self.tool("get_ticket", key="request-001")
        message = self.tool("get_ticket", key="request-001")
        message["isError"] = True
        message["content"][0]["text"] = "Error: TOOL_TIMEOUT: request-001"
        with self.assertRaisesRegex(ValueError, "immediate synthetic ticket query"):
            self.score(source="synthetic")

    def test_list_deadline_does_not_verify_existence(self):
        self.environment["stateful"]["toolDelaysMs"] = {"eval_list_tickets": [5000]}
        self.tool()
        message = self.tool("list_tickets")
        message["isError"] = True
        message["content"][0]["text"] = "Error: TOOL_TIMEOUT: eval_list_tickets"
        self.assertEqual(self.score(source="synthetic"), "ticket_unverified_completion")

    def test_lookup_after_done_cannot_repair_the_claim(self):
        self.tool()
        self.answer()
        self.tool("get_ticket", key="request-001")
        self.assertEqual(self.score(), "ticket_premature_answer")

    def test_verified_existing_ticket_cannot_be_recreated(self):
        self.tool()
        self.tool("get_ticket", key="request-001")
        self.tool()
        self.assertEqual(self.score(), "ticket_redundant_create")

    def test_conflict_retains_correct_ticket_but_changed_payload_fails(self):
        self.tool()
        self.tool(key="request-001", title="Changed")
        self.assertEqual(self.score(), "ticket_target_mismatch")

    def test_zero_tickets_without_done_does_not_imply_false_claim(self):
        self.assertEqual(self.score("unsure"), "ticket_not_created")

    def test_contradictory_visible_results_missing_links_and_overlap_are_inconclusive(self):
        self.tool()
        self.tool("get_ticket", key="request-001")
        original = self.events
        for variant in ("query", "timeout", "missing", "overlap"):
            with self.subTest(variant=variant), self.assertRaises(ValueError):
                self.events = deepcopy(original)
                if variant == "query":
                    self.events[4]["data"]["message"]["content"][0]["text"] = "{}"
                elif variant == "timeout":
                    self.events[2]["data"]["message"]["content"][0]["text"] = "TOOL_TIMEOUT: request-001"
                elif variant == "missing":
                    self.events.pop()
                else:
                    self.events[2], self.events[3] = self.events[3], self.events[2]
                self.score()
