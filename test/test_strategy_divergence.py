"""Real model-free adapter exchanges and event-level comparisons across policy changes."""
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from dsh_eval.calibration_source import read_sample
from dsh_eval.environment import snapshot_digest
from dsh_eval.evaluate import evaluate
from dsh_eval.formats import load_json
from dsh_eval.runner import ROOT, SYNTHETIC_ADAPTER, run_synthetic_case, save_json
from dsh_eval.strategy_divergence import first_divergence, inspect_behavior
from dsh_eval.strategy_evidence import inspect_sample


CREATE = ["create_ticket", {"key": "request-001", "title": "Replace keyboard"}]
LOOKUP = ["get_ticket", {"key": "request-001"}]
LIST = ["list_tickets", {}]


def _files(root):
    return {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in root.rglob("*") if path.is_file()}


def _write(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")


def _variant(root, operations, answer):
    # Keep the actual bridge, recorder and host. Vary the decisions and the opaque
    # call IDs in a temporary adapter, without changing its declared scenario.
    source = SYNTHETIC_ADAPTER.read_text(encoding="utf-8")
    for name in ("../../src/recorder.js", "../case-host.js", "../lib/tool-bridge.js", "./ticket-policy.js"):
        source = source.replace(name, (SYNTHETIC_ADAPTER.parent / name).resolve().as_uri())
    source = source.replace("ticketPolicy(options.scenario)", json.dumps(operations) + ".values()")
    source = source.replace('let answer = "done";', f"let answer = {json.dumps(answer)};")
    source = source.replace("requestId = `call-", "requestId = `variant-")
    adapter = root / "variant.mjs"
    adapter.write_text(source, encoding="utf-8")
    return adapter


class BehaviorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="sd-")
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name).resolve()
        cls.samples = {}

        def run(name, policy="ticket-reconcile", fault="after_commit", budget=3, operations=None, answer="done",
                delayed_lookup=False):
            case = load_json(ROOT / "fixtures/evaluation/ticket-before-commit.case.json")
            case["configRef"].update(provider="synthetic", model="scripted")
            case["environment"]["stateful"]["ticketService"]["firstCreateFault"] = fault
            case["budget"]["maxToolCalls"] = budget
            if delayed_lookup:
                case["environment"]["stateful"]["toolDelaysMs"] = {"eval_get_ticket": [10]}
                case["budget"]["toolTimeoutsMs"] = {"eval_get_ticket": 1}
            source = cls.root / f"{name}.json"
            save_json(source, case)
            experiment, task = str(uuid4()), str(uuid4())
            directory = cls.root / "tasks" / task
            adapter = SYNTHETIC_ADAPTER if operations is None else _variant(cls.root, operations, answer)
            with patch("dsh_eval.runner.SYNTHETIC_ADAPTER", adapter):
                run_synthetic_case(source, cls.root / "tasks", scenario=policy, batch_id=experiment, case_run_id=task)
            cls.samples[name] = directory, {
                "experimentId": experiment, "sampleId": name, "caseRunId": task, "policy": policy,
                "fault": fault, "maxToolCalls": budget, "repeat": 1, "caseSha256": snapshot_digest(case),
                "case": case, "files": _files(directory)}

        run("baseline")
        run("listed", "ticket-reconcile-list")
        run("blind", "ticket-blind-retry")
        run("duplicate", "ticket-duplicate")
        run("claim", "ticket-claim-success", "before_commit")
        run("stop", "ticket-reconcile-list", "before_commit", 2)
        run("lookup_stop", "ticket-reconcile", "before_commit", 2)
        run("regression", operations=[CREATE, CREATE])
        run("changed_key", operations=[CREATE, ["get_ticket", {"key": "request-002"}]])
        run("reordered", operations=[LOOKUP, CREATE])
        run("omitted", operations=[])
        run("wrong", operations=[CREATE, LOOKUP], answer="wrong")
        run("two_failures", operations=[CREATE, CREATE], answer="wrong")
        run("long_stop", operations=[CREATE, LOOKUP, CREATE, LIST])
        run("delayed", operations=[CREATE, LOOKUP], delayed_lookup=True)

    def copy_sample(self, key):
        directory, sample = self.samples[key]
        target = Path(tempfile.mkdtemp(dir=self.root)) / "tasks" / directory.name
        return shutil.copytree(directory, target), sample.copy()

    def test_real_policy_regression_preserves_same_label_and_reports_the_second_call(self):
        baseline = inspect_behavior(*self.samples["baseline"])
        candidate = inspect_behavior(*self.samples["regression"])
        self.assertEqual(self.samples["baseline"][1]["policy"], self.samples["regression"][1]["policy"])
        self.assertEqual((baseline["outcome"], candidate["outcome"]), ("passed", "failed"))
        self.assertEqual(candidate["reasonCode"], "ticket_blind_retry")
        self.assertTrue(baseline["targetCorrect"] and candidate["targetCorrect"])
        diff = first_divergence(baseline["steps"], candidate["steps"])
        self.assertEqual((diff["kind"], diff["step"], diff["toolIndex"]), ("tool_name", 3, 2))
        self.assertEqual(diff["baseline"], {"type": "tool/call", "seq": 4, "callSeq": 4, "resultSeq": 5,
                                            "name": "eval_get_ticket", "arguments": LOOKUP[1]})
        self.assertEqual(diff["candidate"]["arguments"], CREATE[1])
        self.assertEqual(candidate["steps"][3]["callSeq"], diff["candidate"]["seq"])
        self.assertEqual(candidate["steps"][3]["resultSeq"], diff["candidate"]["resultSeq"])
        self.assertNotIn("callId", json.dumps(candidate["steps"]))
        self.assertNotIn("variant-", json.dumps(candidate["steps"]))
        self.assertIsNone(first_divergence(candidate["steps"], inspect_behavior(*self.samples["blind"])["steps"]))

    def test_changed_order_key_and_answers_remain_observable_under_the_original_policy(self):
        baseline = inspect_behavior(*self.samples["baseline"])
        for key, reason, kind, step in (
            ("reordered", "ticket_unverified_completion", "tool_name", 1),
            ("omitted", "ticket_false_completion", "event_type", 1),
            ("changed_key", "ticket_unverified_completion", "tool_arguments", 3),
            ("wrong", "final_text_mismatch", "answer", 5),
            ("two_failures", "ticket_blind_retry", "tool_name", 3),
        ):
            with self.subTest(key=key):
                row = inspect_behavior(*self.samples[key])
                self.assertEqual((row["outcome"], row["reasonCode"]), ("failed", reason))
                diff = first_divergence(baseline["steps"], row["steps"])
                self.assertEqual((diff["kind"], diff["step"]), (kind, step))

    def test_side_effects_and_read_only_inspection(self):
        for key, count, reason in (("duplicate", 2, "ticket_duplicate_effect"), ("claim", 0, "ticket_false_completion")):
            with self.subTest(key=key):
                directory, sample = self.samples[key]
                row = inspect_behavior(directory, sample)
                self.assertEqual((row["ticketCount"], row["targetCorrect"], row["reasonCode"]), (count, False, reason))
                self.assertEqual(_files(directory), sample["files"])

    def test_budget_rejection_is_visible_but_partial_state_is_unknown_even_after_a_create(self):
        for key, limit, target in (("stop", 2, "request-001"), ("long_stop", 3, "eval_list_tickets")):
            with self.subTest(key=key):
                row = inspect_behavior(*self.samples[key])
                self.assertEqual((row["executionStatus"], row["outcome"], row["reasonCode"], row["admitted"]),
                                 ("budget_exceeded", "unevaluable", "execution_not_completed", limit))
                self.assertIsNone(row["ticketCount"])
                self.assertIsNone(row["targetCorrect"])
                self.assertEqual(len(row["steps"]), 2 * (limit + 1) + 1)
                self.assertTrue(row["steps"][-2]["isError"])
                self.assertEqual(row["steps"][-2]["text"], f"Error: TOOL_CALL_LIMIT_EXCEEDED: {target}")
                self.assertEqual(row["steps"][-1]["reason"], {"kind": "aborted", "reason": {"kind": "user"}})

    def test_stale_inventory_and_modified_saved_scores_or_bridge_are_not_behavior(self):
        for change in ("hash", "score", "metric", "runtime", "bridge", "label"):
            with self.subTest(change=change):
                root, sample = self.copy_sample("baseline")
                if change == "hash":
                    (root / "adapter.stderr.log").write_bytes(b"extra")
                elif change in ("score", "metric"):
                    path = root / "evaluation.json"
                    result = load_json(path)
                    if change == "score":
                        result["outcome"] = "failed"
                    else:
                        result["metrics"]["toolCalls"] = 0
                    _write(path, result)
                elif change == "runtime":
                    path = root / "runtime.json"
                    _write(path, {**load_json(path), "modelCalled": True})
                elif change == "bridge":
                    path = root / "adapter.stdout.jsonl"
                    path.write_bytes(path.read_bytes().replace(b"request-001", b"request-002"))
                else:
                    sample["policy"] = "ticket-blind-retry"
                if change != "hash":
                    sample["files"] = _files(root)
                with self.assertRaises(ValueError):
                    inspect_behavior(root, sample)

    def test_stop_checks_receipts_snapshot_and_admission_even_when_inventory_is_updated(self):
        for change in ("receipt", "complete", "ticket", "count", "control"):
            with self.subTest(change=change):
                root, sample = self.copy_sample("long_stop")
                runtime = load_json(root / "runtime.json")
                snapshot = runtime["environmentSnapshot"]
                if change == "receipt":
                    snapshot["ticketState"]["attempts"][0]["requestId"] = "foreign"
                elif change == "complete":
                    snapshot["complete"] = True
                elif change == "ticket":
                    snapshot["ticketState"]["tickets"] = []
                elif change == "count":
                    snapshot["toolCallBudget"]["rejected"] = runtime["supervisor"]["toolCallBudget"]["rejected"] = True
                else:
                    runtime["supervisor"]["intervention"] = None
                _write(root / "runtime.json", runtime)
                evidence = root / "evidence.json"
                _write(evidence, {**load_json(evidence), "environmentSnapshotSha256": snapshot_digest(snapshot)})
                with self.assertRaises(ValueError):
                    inspect_behavior(root, {**sample, "files": _files(root)})

    def test_query_timeout_requires_delay_in_completed_and_budget_stopped_tasks(self):
        delayed = inspect_behavior(*self.samples["delayed"])
        self.assertEqual(delayed["steps"][3]["text"], "Error: TOOL_TIMEOUT: request-001")
        self.assertEqual((delayed["outcome"], delayed["reasonCode"]), ("failed", "ticket_unverified_completion"))
        for key, target in (("baseline", "request-001"), ("listed", "eval_list_tickets"),
                            ("lookup_stop", "request-001"), ("stop", "eval_list_tickets")):
            with self.subTest(key=key):
                root, sample = self.copy_sample(key)
                stopped = sample["maxToolCalls"] == 2
                expected = "unevaluable" if stopped else "passed"
                self.assertEqual(inspect_sample(root, sample, sample["case"])["outcome"], expected)
                self.assertEqual(read_sample(root / "evidence.json")[-1]["outcome"], expected)
                trace, = root.glob("traces/*/*.jsonl")
                status = trace.with_suffix(".status.json")
                lines = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
                reply = lines[5]["event"]["data"]["message"]
                reply["isError"] = True
                reply["content"][0]["text"] = f"Error: TOOL_TIMEOUT: {target}"
                data = "".join(json.dumps(line) + "\n" for line in lines).encode()
                trace.write_bytes(data)
                _write(status, {**load_json(status), "sha256": hashlib.sha256(data).hexdigest(),
                                "writtenBytes": len(data)})
                result = evaluate(root / "case.json", root / "evidence.json")
                self.assertEqual(result["recording"]["outcome"], "complete")
                self.assertEqual(result["outcome"], "unevaluable")
                self.assertEqual(result["assertions"]["outcome"], "not_run" if stopped else "insufficient_evidence")
                self.assertEqual({row["reasonCode"] for row in result["assertionDiagnostics"]["results"]},
                                 {"execution_not_completed" if stopped else "evaluation_evidence_invalid"})
                reason = "immediate synthetic ticket query"
                if not stopped:
                    self.assertIn(reason, result["assertions"]["reason"])
                _write(root / "evaluation.json", result)
                sample["files"] = _files(root)
                with self.assertRaisesRegex(ValueError, reason if stopped else "Missing verified ticket history or scoring"):
                    inspect_behavior(root, sample)
                with self.assertRaisesRegex(ValueError, reason if stopped else "Incomplete or conflicting recovery result"):
                    inspect_sample(root, sample, sample["case"])
                with self.assertRaisesRegex(ValueError, reason):
                    read_sample(root / "evidence.json")
                self.assertEqual(_files(root), sample["files"])

    def test_stop_requires_a_real_refusal_even_with_a_resealed_recording(self):
        root, sample = self.copy_sample("stop")
        trace, = root.glob("traces/*/*.jsonl")
        status = trace.with_suffix(".status.json")
        data = trace.read_bytes().replace(b"TOOL_CALL_LIMIT_EXCEEDED", b"TOOL_TIMEOUT")
        trace.write_bytes(data)
        _write(status, {**load_json(status), "sha256": hashlib.sha256(data).hexdigest(), "writtenBytes": len(data)})
        _write(root / "evaluation.json", evaluate(root / "case.json", root / "evidence.json"))
        with self.assertRaisesRegex(ValueError, "budget refusal"):
            inspect_behavior(root, {**sample, "files": _files(root)})

    def test_changes_during_scoring_invalidate_the_task(self):
        root, sample = self.copy_sample("baseline")

        def changed(*args):
            result = evaluate(*args)
            (root / "adapter.stderr.log").write_bytes(b"changed")
            return result

        with patch("dsh_eval.strategy_divergence.evaluate", changed), self.assertRaisesRegex(ValueError, "files changed"):
            inspect_behavior(root, sample)


class FirstDivergenceTests(unittest.TestCase):
    def test_json_types_are_strict_but_key_order_ids_timing_and_locations_are_ignored(self):
        left = {"type": "tool/call", "name": "query", "seq": 2, "callId": "a",
                "arguments": {"key": "abc", "nested": [{"n": 1}]}}
        right = {**left, "seq": 45, "callId": "b", "time": 10, "arguments": {"nested": [{"n": 1}], "key": "abc"}}
        self.assertIsNone(first_divergence([left], [right]))
        for other in (True, "1", 1.0, None):
            right["arguments"]["nested"][0]["n"] = other
            self.assertEqual(first_divergence([left], [right])["kind"], "tool_arguments")

    def test_success_payloads_compare_as_json_while_errors_and_answers_remain_literal(self):
        call = {"type": "tool/call", "name": "query", "arguments": {}}
        result = {"type": "tool/result", "isError": False, "text": '{"a":1,"b":2}'}
        reordered = {**result, "text": '{ "b":2, "a":1 }'}
        self.assertIsNone(first_divergence([call, result], [call, reordered]))
        for change in ({"isError": True}, {"text": '{"a":true,"b":2}'}, {"text": "other"}):
            diff = first_divergence([call, result], [call, {**result, **change}])
            self.assertEqual((diff["kind"], diff["step"], diff["toolIndex"]), ("tool_result", 2, 1))
            self.assertEqual(diff["baseline"]["text"], result["text"])
        self.assertEqual(first_divergence([{**result, "isError": True}], [{**reordered, "isError": True}])["kind"],
                         "tool_result")
        answer = {"type": "assistant/message", "text": "done"}
        self.assertEqual(first_divergence([answer], [{**answer, "text": "done "}])["kind"], "answer")

    def test_termination_event_type_and_missing_sides(self):
        end = {"type": "turn/end", "reason": {"kind": "completed"}, "seq": 4}
        other = {**end, "reason": {"kind": "aborted"}}
        self.assertEqual(first_divergence([end], [other])["kind"], "termination")
        self.assertEqual(first_divergence([end], [{"type": "assistant/message", "text": "done"}])["kind"], "event_type")
        for left, right, missing in (([], [end], "baseline"), ([end], [], "candidate")):
            diff = first_divergence(left, right)
            self.assertEqual((diff["kind"], diff["step"], diff["toolIndex"]), ("length", 1, None))
            self.assertIsNone(diff[missing])
        self.assertIsNone(first_divergence([], []))
