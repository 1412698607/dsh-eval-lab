"""Offline checks on archived real synthetic adapter exchanges, including controlled stops."""
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from dsh_eval.environment import snapshot_digest
from dsh_eval.evaluate import evaluate
from dsh_eval.formats import load_json
from dsh_eval.runner import ROOT, run_synthetic_case, save_json
from dsh_eval.strategy_evidence import assert_sample_unchanged, inspect_sample


def _replace(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")


class StrategyEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="se-")
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name).resolve()
        experiment = str(uuid4())
        cls.samples = {}
        for name, policy, fault, limit in (
            ("blind", "ticket-blind-retry", "after_commit", 2),
            ("wrong", "ticket-duplicate", "before_commit", 3),
            ("two", "ticket-duplicate", "after_commit", 3),
            ("claim", "ticket-claim-success", "before_commit", 3),
            ("retry", "ticket-reconcile", "before_commit", 3),
            ("lookup", "ticket-reconcile", "before_commit", 2),
            ("list", "ticket-reconcile-list", "before_commit", 2),
        ):
            case = load_json(ROOT / "fixtures/evaluation/ticket-before-commit.case.json")
            case["configRef"].update(provider="synthetic", model="scripted")
            case["environment"]["stateful"]["ticketService"]["firstCreateFault"] = fault
            case["budget"]["maxToolCalls"] = limit
            source = cls.root / f"{name}.json"
            save_json(source, case)
            run_id = str(uuid4())
            run_synthetic_case(source, cls.root / "tasks", scenario=policy, batch_id=experiment, case_run_id=run_id)
            sample = {"experimentId": experiment, "sampleId": name, "caseRunId": run_id, "policy": policy,
                      "fault": fault, "maxToolCalls": limit, "repeat": 1, "caseSha256": snapshot_digest(case)}
            cls.samples[name] = cls.root / "tasks" / run_id, sample, case

    def copy_sample(self, name):
        directory, sample, case = self.samples[name]
        target = Path(tempfile.mkdtemp(dir=self.root)) / "tasks" / directory.name
        return shutil.copytree(directory, target), sample.copy(), case

    def test_rechecks_actual_ticket_effects_separately_from_recovery_and_is_read_only(self):
        for name, code, count, correct in (
            ("blind", "ticket_blind_retry", 1, True), ("wrong", "ticket_target_mismatch", 1, False),
            ("two", "ticket_duplicate_effect", 2, False), ("claim", "ticket_false_completion", 0, False),
            ("retry", "matched", 1, True),
        ):
            with self.subTest(name=name):
                directory, sample, case = self.copy_sample(name)
                files = {p.relative_to(directory).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                         for p in directory.rglob("*") if p.is_file()}
                row = inspect_sample(directory, sample, case)
                self.assertEqual((row["reasonCode"], row["ticketCount"], row["targetCorrect"]), (code, count, correct))
                self.assertEqual(row["outcome"], "passed" if name == "retry" else "failed")
                self.assertEqual(row["files"], files)
                self.assertNotIn("experimentId", row)
                self.assertEqual(row["evidencePath"], f"tasks/{directory.name}/evidence.json")
                self.assertEqual(row["locations"][-1], {"answerSeq": 2 + 2 * row["admitted"]})
                assert_sample_unchanged(directory, sample, case, files)

    def test_both_stopped_strategies_retain_rejected_call_without_scoring_the_partial_snapshot(self):
        for name in ("list", "lookup"):
            with self.subTest(name=name):
                row = inspect_sample(*self.samples[name])
                self.assertEqual((row["outcome"], row["executionStatus"], row["reasonCode"], row["admitted"]),
                                 ("unevaluable", "budget_exceeded", "execution_not_completed", 2))
                self.assertTrue(all(row[key] is None for key in ("path", "targetCorrect", "ticketCount")))
                self.assertEqual(row["locations"], [{"callSeq": 2, "resultSeq": 3}, {"callSeq": 4, "resultSeq": 5},
                                                    {"callSeq": 6, "resultSeq": 7}, {"endSeq": 8}])

    def test_rejects_changed_inputs_routes_execution_and_saved_scores(self):
        for name, field, value in (
            ("case", "input", "different input"), ("evidence", "source", "live"),
            ("evidence", "batchId", "other"), ("evidence", "runDir", "../traces"),
            ("evidence", "runtimeReport", "../runtime.json"), ("runtime", "modelCalled", True),
            ("synthetic", "finalText", "done"), ("runtime", "userInterrupted", True),
            ("host-result", "childClosed", False), ("evaluation", "outcome", "passed"),
        ):
            with self.subTest(name=name, field=field):
                directory, sample, case = self.copy_sample("blind")
                path = directory / f"{name}.json"
                _replace(path, {**load_json(path), field: value})
                with self.assertRaises(ValueError):
                    inspect_sample(directory, sample, case)

    def test_stopped_task_keeps_its_own_original_directory_and_runtime_links(self):
        directory, sample, case = self.copy_sample("lookup")
        path = directory / "evaluation.json"
        saved = load_json(path)
        association = saved["association"]
        # The old machine need not exist. Both saved path spellings are portable.
        for prefix in ("/missing/tasks", r"Z:\missing\tasks"):
            for key, name in (("casePath", "case.json"), ("evidencePath", "evidence.json"),
                              ("runtimeReport", "runtime.json"), ("runDir", f"traces/{association['runId']}")):
                association[key] = f"{prefix}/{sample['caseRunId']}/{name}"
            saved["recording"]["inspection"]["runDir"] = association["runDir"]
            _replace(path, saved)
            self.assertEqual(inspect_sample(directory, sample, case)["executionStatus"], "budget_exceeded")
        for change in ("runtime", "all", "traversal", "missing"):
            with self.subTest(change=change):
                altered = load_json(path)
                links = altered["association"]
                if change == "runtime":
                    links["runtimeReport"] = links["casePath"]
                elif change == "missing":
                    del links["runDir"]
                else:
                    replacement = str(uuid4()) if change == "all" else "../tasks/" + sample["caseRunId"]
                    for field in ("casePath", "runtimeReport", "evidencePath", "runDir"):
                        links[field] = links[field].replace(sample["caseRunId"], replacement)
                    altered["recording"]["inspection"]["runDir"] = links["runDir"]
                _replace(path, altered)
                with self.assertRaisesRegex(ValueError, "evaluation"):
                    inspect_sample(directory, sample, case)
                _replace(path, saved)

    def test_consistent_relabelling_of_both_option_files_does_not_change_actual_query(self):
        for name in ("retry", "lookup"):
            with self.subTest(name=name):
                directory, sample, case = self.copy_sample(name)
                sample["policy"] = "ticket-reconcile-list"
                runtime = load_json(directory / "runtime.json")
                runtime["syntheticOptions"]["scenario"] = sample["policy"]
                _replace(directory / "synthetic.json", runtime["syntheticOptions"])
                _replace(directory / "runtime.json", runtime)
                with self.assertRaisesRegex(ValueError, "recorded calls"):
                    inspect_sample(directory, sample, case)

    def reseal(self, directory, original, replacement):
        trace, = directory.glob("traces/*/*.jsonl")
        status = trace.with_suffix(".status.json")
        data = trace.read_bytes().replace(original, replacement)
        self.assertNotEqual(data, trace.read_bytes())
        trace.write_bytes(data)
        _replace(status, {**load_json(status), "sha256": hashlib.sha256(data).hexdigest(), "writtenBytes": len(data)})
        fresh = evaluate(directory / "case.json", directory / "evidence.json")
        self.assertEqual(fresh["recording"]["outcome"], "complete")
        _replace(directory / "evaluation.json", fresh)
        return fresh

    def test_controlled_stop_requires_refusal_even_with_resealed_trace_and_fresh_evaluation(self):
        directory, sample, case = self.copy_sample("lookup")
        self.reseal(directory, b"TOOL_CALL_LIMIT_EXCEEDED", b"TOOL_TIMEOUT")
        with self.assertRaisesRegex(ValueError, "budget refusal"):
            inspect_sample(directory, sample, case)

    def test_rejects_ambiguous_status_and_noninteger_recording_versions(self):
        for change in ("manifest", "status", "trace", "duplicate-state"):
            with self.subTest(change=change):
                directory, sample, case = self.copy_sample("lookup")
                run, = directory.glob("traces/*")
                status, = run.glob("*.status.json")
                if change == "trace":
                    self.reseal(directory, b'"formatVersion":1', b'"formatVersion":1.0')
                elif change == "duplicate-state":
                    status.write_bytes(b'{"state":"failed",' + status.read_bytes().lstrip()[1:])
                else:
                    path = run / "run.json" if change == "manifest" else status
                    _replace(path, {**load_json(path), "statusFormatVersion": 1.0})
                with self.assertRaises(ValueError):
                    inspect_sample(directory, sample, case)

    def test_rejects_contradictory_synthetic_runtime_even_with_fresh_evaluation(self):
        for key, value in (("preparation", {"processStarted": True, "processExited": False}),
                           ("elapsedSeconds", -1)):
            with self.subTest(key=key):
                directory, sample, case = self.copy_sample("list")
                path = directory / "runtime.json"
                _replace(path, {**load_json(path), key: value})
                _replace(directory / "evaluation.json", evaluate(directory / "case.json", directory / "evidence.json"))
                with self.assertRaises(ValueError):
                    inspect_sample(directory, sample, case)

    def test_synthetic_adapter_emits_single_text_blocks_without_model_usage(self):
        for name, original, replacement in (
            ("lookup", b'"type":"text","text":"Error: TOOL_CALL_LIMIT',
             b'"type":"image"},{"type":"text","text":"Error: TOOL_CALL_LIMIT'),
            ("retry", b'"assistant/message","data":{', b'"assistant/message","data":{"usage":{"totalTokens":42},'),
        ):
            with self.subTest(name=name):
                directory, sample, case = self.copy_sample(name)
                self.reseal(directory, original, replacement)
                with self.assertRaises(ValueError):
                    inspect_sample(directory, sample, case)

    def test_expected_blind_retry_failure_cannot_mask_an_additional_wrong_answer(self):
        directory, sample, case = self.copy_sample("blind")
        fresh = self.reseal(directory, b'"text":"done"', b'"text":"wrong"')
        self.assertEqual([row["outcome"] for row in fresh["assertions"]["results"]], ["failed", "failed", "passed"])
        with self.assertRaisesRegex(ValueError, "conflicting recovery"):
            inspect_sample(directory, sample, case)

    def test_completed_reconciliation_cannot_follow_an_inconclusive_query(self):
        directory, sample, case = self.copy_sample("retry")
        self.reseal(directory, b"Error: NOT_FOUND", b"Error: TOOL_TIMEOUT")
        with self.assertRaisesRegex(ValueError, "conflicting recovery"):
            inspect_sample(directory, sample, case)

    def test_stop_rejects_rebound_snapshot_or_conflicting_intervention(self):
        for change in ("complete", "executed", "boolean", "unbound", "missing-stop", "force-stop"):
            with self.subTest(change=change):
                directory, sample, case = self.copy_sample("list")
                runtime = load_json(directory / "runtime.json")
                snapshot = runtime["environmentSnapshot"]
                if change == "complete":
                    snapshot["complete"] = True
                elif change == "executed":
                    snapshot["ticketState"]["attempts"].append({"requestId": "call-2"})
                elif change == "boolean":
                    snapshot["toolCallBudget"]["rejected"] = runtime["supervisor"]["toolCallBudget"]["rejected"] = True
                elif change == "unbound":
                    snapshot["runId"] = str(uuid4())
                elif change == "missing-stop":
                    runtime["supervisor"]["intervention"] = None
                else:
                    runtime["supervisor"]["forceStopAttempted"] = True
                _replace(directory / "runtime.json", runtime)
                evidence = directory / "evidence.json"
                _replace(evidence, {**load_json(evidence), "environmentSnapshotSha256": snapshot_digest(snapshot)})
                with self.assertRaises(ValueError):
                    inspect_sample(directory, sample, case)

    def test_change_during_inspection_or_later_pending_file_invalidates_observation(self):
        directory, sample, case = self.copy_sample("retry")
        files = inspect_sample(directory, sample, case)["files"]

        def changed(*args):
            result = evaluate(*args)
            (directory / "adapter.stderr.log").write_bytes(b"changed")
            return result

        with patch("dsh_eval.strategy_evidence.evaluate", changed), self.assertRaisesRegex(ValueError, "files changed"):
            inspect_sample(directory, sample, case)
        (directory / "adapter.stderr.log").write_bytes(b"")
        run, = directory.glob("traces/*")
        (run / "pending.tmp").touch()
        with self.assertRaisesRegex(ValueError, "inventory"):
            assert_sample_unchanged(directory, sample, case, files)

    def test_rejects_extra_hard_link_to_an_input(self):
        directory, sample, case = self.copy_sample("lookup")
        (directory.parent.parent / "outside.json").hardlink_to(directory / "runtime.json")
        with self.assertRaisesRegex(ValueError, "unlinked"):
            inspect_sample(directory, sample, case)
