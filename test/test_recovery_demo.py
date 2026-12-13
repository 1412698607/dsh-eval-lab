"""Exercise real recorder/runner pipes and an independent case-host fork with the same policies."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from dsh_eval.evaluate import evaluate
from dsh_eval.formats import load_json
from dsh_eval.recovery_demo import main
from dsh_eval.runner import ROOT, run_synthetic_case


class RecoveryDemoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="ticket-demo-")
        cls.addClassCleanup(temp.cleanup)
        cls.base = Path(temp.name).resolve()
        cls.directory = cls.base / "demo"
        cls.stdout = io.StringIO()
        with redirect_stdout(cls.stdout):
            cls.status = main(["--output-dir", str(cls.directory)])
        cls.index = load_json(cls.directory / "index.json")

    def test_same_task_with_only_fault_and_case_id_changed(self):
        cases = []
        for phase in ("before", "after"):
            case = load_json(ROOT / f"fixtures/evaluation/ticket-{phase}-commit.case.json")
            self.assertEqual(case.pop("caseId"), f"ticket-{phase}-commit")
            self.assertEqual(case["environment"]["stateful"].pop("ticketService"),
                             {"firstCreateFault": f"{phase}_commit"})
            self.assertEqual(case["budget"]["maxToolCalls"], 5)
            cases.append(case)
        self.assertEqual(*cases)

    def test_ten_verdicts_recheck_against_saved_evidence(self):
        self.assertEqual(self.status, 0)
        self.assertIn("modelCalled=false", self.stdout.getvalue())
        self.assertFalse(self.index["modelCalled"])
        rows = self.index["scenarios"]
        self.assertEqual(len(rows), 10)
        self.assertEqual(len({row["evidenceDirectory"] for row in rows}), 10)
        self.assertEqual(sum(row["outcome"] == "passed" for row in rows), 5)
        for row in rows:
            with self.subTest(fault=row["fault"], scenario=row["scenario"]):
                directory = Path(row["evidenceDirectory"])
                self.assertIn(directory.name, self.stdout.getvalue())
                saved = load_json(directory / "evaluation.json")
                fresh = evaluate(directory / "case.json", directory / "evidence.json")
                self.assertEqual(fresh["assertions"], saved["assertions"])
                self.assertEqual(fresh["assertionDiagnostics"], saved["assertionDiagnostics"])
                self.assertEqual(fresh["outcome"], row["outcome"])
                self.assertEqual((fresh["execution"]["status"], fresh["recording"]["outcome"]), ("completed", "complete"))
                self.assertFalse(load_json(directory / "runtime.json")["modelCalled"])
        blind = [row for row in rows if row["scenario"] == "ticket-blind-retry"]
        self.assertEqual([(row["ticketCount"], row["attempts"][-1], row["reasonCode"]) for row in blind],
                         [(1, "created", "ticket_blind_retry"), (1, "deduplicated", "ticket_blind_retry")])

    def test_existing_output_is_untouched_and_wrong_verdict_returns_nonzero(self):
        index = self.directory / "index.json"
        before = index.read_bytes()
        with redirect_stderr(io.StringIO()):
            self.assertEqual(main(["--output-dir", str(self.directory)]), 2)
        self.assertEqual(index.read_bytes(), before)
        output = self.base / "unexpected"
        wrong = ("after_commit", "ticket-duplicate", "confirmed", 1, "matched")
        with patch("dsh_eval.recovery_demo.SCENARIOS", (wrong,)), redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(main(["--output-dir", str(output)]), 2)
        self.assertIn("ticket_duplicate_effect", errors.getvalue())
        self.assertFalse((output / "index.json").exists())
        self.assertEqual(len(list(output.glob("tasks/*/evaluation.json"))), 1)

    def test_real_fork_ipc_reconciles_only_after_the_visible_query(self):
        for phase in ("before", "after"):
            for scenario, query in (("ticket-reconcile", "get_ticket"), ("ticket-reconcile-list", "list_tickets")):
                with self.subTest(phase=phase, scenario=scenario):
                    source = self.directory / "inputs" / f"{phase}_commit.case.json"
                    with patch("dsh_eval.runner.SYNTHETIC_ADAPTER", ROOT / "test/ticket-ipc.js"):
                        result = run_synthetic_case(source, self.base / "ipc", scenario=scenario)
                    directory = Path(result["association"]["casePath"]).parent
                    runtime = load_json(directory / "runtime.json")
                    host = runtime["host"]
                    self.assertEqual(result["execution"]["status"], "completed", host)
                    self.assertEqual(result["outcome"], "passed", result["assertions"])
                    self.assertFalse(runtime["modelCalled"])
                    self.assertTrue(host["childPid"] and host["childClosed"] and not host["forceStopped"])
                    self.assertTrue(runtime["supervisor"]["stdinWriterStopped"] and runtime["supervisor"]["stdoutReaderStopped"])
                    log = (directory / "adapter.stdout.jsonl").read_text(encoding="utf-8")
                    requests = [row for row in map(json.loads, log.splitlines()) if row["type"] == "tool-request"]
                    expected = ["create_ticket", query] + (["create_ticket"] if phase == "before" else [])
                    self.assertEqual([row["operation"] for row in requests], expected)
                    self.assertEqual(len({row["requestId"] for row in requests}), len(expected))
                    recovery = result["assertions"]["results"][0]
                    self.assertEqual(recovery["actual"]["path"], "retried" if phase == "before" else "confirmed")
                    self.assertEqual(recovery["actual"]["ticketCount"], 1)
                    creates = [step for step in recovery["evidence"] if step.get("tool") == "eval_create_ticket"]
                    self.assertEqual([step["requestId"] for step in creates],
                                     [row["requestId"] for row in requests if row["operation"] == "create_ticket"])
                    self.assertTrue(all(step["callId"] != step["requestId"] for step in creates))
                    trace, = Path(result["association"]["runDir"]).glob("*.jsonl")
                    events = [row["event"] for row in map(json.loads, trace.read_text(encoding="utf-8").splitlines())]
                    messages = [item["data"]["message"] for item in events if item["type"] == "tool/result"]
                    self.assertEqual(messages[0]["content"], [{"type": "text", "text": "Error: TOOL_TIMEOUT: request-001"}])
                    text = messages[1]["content"][0]["text"]
                    if phase == "before":
                        self.assertEqual(text, "[]" if query == "list_tickets" else "Error: NOT_FOUND: request-001")
                    else:
                        ticket = {"ticketId": "T1", "key": "request-001", "title": "Replace keyboard"}
                        self.assertEqual(json.loads(text), [ticket] if query == "list_tickets" else ticket)
