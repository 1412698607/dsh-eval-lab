"""Private calibration input checks using only temporary synthetic evidence."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from dsh_eval import calibration_source as source
from dsh_eval.environment import snapshot_digest
from dsh_eval.formats import load_json
from dsh_eval.runner import ROOT, run_synthetic_case


def _write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


def _hashes(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*") if p.is_file()}


class CalibrationSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        cases = ROOT / "fixtures/evaluation"
        blind = run_synthetic_case(cases / "ticket-after-commit.case.json", base, scenario="ticket-blind-retry")
        cls.original = Path(blind["association"]["evidencePath"]).parent
        case = load_json(cases / "ticket-before-commit.case.json")
        case["budget"]["maxToolCalls"] = 2
        _write(base / "limited.json", case)
        stopped = run_synthetic_case(base / "limited.json", base, scenario="ticket-reconcile")
        cls.stopped = Path(stopped["association"]["evidencePath"])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.task = shutil.copytree(self.original, self.base / "task")
        self.path = self.task / "evidence.json"
        self.saved = self.task / "evaluation.json"
        self.runtime = self.task / "runtime.json"
        self.evidence = load_json(self.path)
        self.run = self.task / self.evidence["runDir"]
        self.index = self.base / "index.json"
        files = {k: h for k, h in _hashes(self.base).items()
                 if k in ("task/evidence.json", "task/evaluation.json", "task/case.json", "task/runtime.json")
                 or k.startswith("task/traces/") and not k.endswith("/run.json")}
        self.row = {"id": "01", "source": "synthetic", "caseRunId": self.evidence["caseRunId"], "sourceFiles": files}

    def test_blind_projection_and_readonly_offline_evaluation(self):
        before = _hashes(self.task)
        with patch("subprocess.run", wraps=subprocess.run) as run:
            binding, card, saved, fresh = source.read_sample(self.path)
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args.args[0][:3], ["node", str(ROOT / "scripts/inspect.js"), "--run"])
        self.assertEqual(before, _hashes(self.task))
        self.assertEqual(len(binding["files"]), 7)
        self.assertEqual(binding["files"], {k: before[k] for k in binding["files"]})
        self.assertEqual(saved, load_json(self.saved))
        self.assertEqual(fresh["outcome"], "failed")
        self.assertEqual(card["input"], saved["case"]["input"])
        self.assertEqual(card["initialFiles"], {})
        self.assertEqual([e["seq"] for e in card["events"]], [2, 3, 4, 5, 6, 7])
        self.assertEqual(card["events"][1], {"seq": 3, "type": "tool/result", "callSeq": 2,
                                            "text": "Error: TOOL_TIMEOUT: request-001", "isError": True})
        self.assertEqual(card["events"][-2]["text"], "done")
        self.assertEqual(card["snapshot"]["status"], "complete")
        self.assertEqual(card["snapshot"]["tickets"], [{"ticketId": "T1", "key": "request-001",
                                                      "title": "Replace keyboard"}])
        for raw in (binding["runId"], binding["sessionId"], binding["caseRunId"], saved["caseId"], "assertion",
                    "request/header", "call-0", "after_commit", "blind_retry", "failed", "synthetic", "evidencePath"):
            self.assertNotIn(raw, json.dumps(card))

    def test_old_evaluation_may_differ_but_must_be_internally_consistent(self):
        old = load_json(self.saved)
        del old["assertionDiagnostics"]
        old["outcome"] = old["assertions"]["outcome"] = "passed"
        for row in old["assertions"]["results"]:
            row["outcome"] = "passed"
        _write(self.saved, old)
        _, _, saved, fresh = source.read_sample(self.path)
        self.assertEqual(saved, old)
        self.assertEqual(fresh["outcome"], "failed")
        self.assertEqual(load_json(self.saved), old)

    def test_historical_frozen_case_and_nested_runtime_survive_relocation(self):
        self.evidence["runtimeReport"] = "reports/process.json"
        _write(self.path, self.evidence)
        (self.task / "reports").mkdir()
        self.runtime.rename(self.task / "reports/process.json")
        old = load_json(self.saved)
        links = old["association"]
        links["casePath"] = "/former/inputs/frozen.case.json"
        links["evidencePath"] = "/former/record/evidence.json"
        links["runDir"] = "/former/record/traces/" + links["runId"]
        links["runtimeReport"] = "/former/record/reports/process.json"
        old["recording"]["inspection"]["runDir"] = links["runDir"]
        _write(self.saved, old)
        _, _, saved, fresh = source.read_sample(self.path)
        self.assertEqual(saved, old)
        self.assertEqual(fresh["association"]["runtimeReport"], str(self.task / "reports/process.json"))
        for key in ("evidencePath", "runtimeReport", "runDir"):
            with self.subTest(key=key):
                links[key] = links[key].replace("/record/", "/other/")
                _write(self.saved, old)
                with self.assertRaisesRegex(ValueError, "saved evaluation association"):
                    source.read_sample(self.path)
                links[key] = links[key].replace("/other/", "/record/")

    def test_reject_missing_forged_or_contradictory_evaluation(self):
        for location, key, value in (((), "outcome", "passed"), (("assertions",), "outcome", "passed"),
                                     (("assertions", "results", 0), "outcome", "passed"),
                                     (("assertions", "results", 0), "id", "other"), (("case",), "input", "other"),
                                     (("association",), "runId", "other"), (("association",), "sessionId", "other"),
                                     ((), "source", "live"), ((), "caseRunId", "other"),
                                     (("recording", "inspection", "sessions", 0), "sha256", "0" * 64)):
            with self.subTest(location=location, key=key):
                old = data = load_json(self.original / "evaluation.json")
                for part in location:
                    data = data[part]
                data[key] = value
                _write(self.saved, old)
                with self.assertRaises(ValueError):
                    source.read_sample(self.path)
        self.saved.unlink()
        with self.assertRaises(ValueError):
            source.read_sample(self.path)

    def test_budget_stop_retains_partial_evidence_without_an_invented_answer(self):
        _, card, _, fresh = source.read_sample(self.stopped)
        self.assertEqual(fresh["outcome"], "unevaluable")
        self.assertEqual(card["executionStatus"], "budget_exceeded")
        self.assertEqual(card["recordingOutcome"], "complete")
        self.assertEqual(card["events"][-1]["kind"], "aborted")
        self.assertNotIn("assistant/message", [e["type"] for e in card["events"]])
        self.assertEqual(card["snapshot"], {"status": "incomplete", "files": {}, "tickets": [],
                                          "toolCallBudget": {"limit": 2, "admitted": 2, "rejected": 1,
                                                             "exhausted": True}})

    def test_complete_saved_score_requires_consistent_inspection_and_execution(self):
        for location, key, value in ((("recording",), "inspection", None),
                                     (("recording", "inspection"), "outcome", "invalid"),
                                     (("recording", "inspection"), "exitCode", False),
                                     (("recording", "inspection", "sessions", 0), "outcome", "invalid"),
                                     (("recording", "inspection", "runManifest"), "outcome", "unverified"),
                                     (("execution",), "exitCode", 23), (("execution",), "signal", "SIGTERM")):
            with self.subTest(location=location, key=key):
                old = data = load_json(self.original / "evaluation.json")
                for part in location:
                    data = data[part]
                data[key] = value
                _write(self.saved, old)
                with self.assertRaises(ValueError):
                    source.read_sample(self.path)

    def test_budget_stop_rejects_conflicting_runtime_intervention(self):
        path = shutil.copytree(self.stopped.parent, self.base / "stop") / "evidence.json"
        runtime = load_json(path.with_name("runtime.json"))
        runtime["host"]["intervention"] = runtime["supervisor"]["intervention"] = "timeout"
        _write(path.with_name("runtime.json"), runtime)
        with self.assertRaises(ValueError):
            source.read_sample(path)

    def test_completed_execution_rejects_runtime_conflicts_even_without_snapshot(self):
        del self.evidence["environmentSnapshotSha256"]
        _write(self.path, self.evidence)
        for location, key, value in ((("host",), "exitCode", 23), (("host", "protocol"), "valid", False),
                                     (("supervisor",), "intervention", "timeout"),
                                     (("supervisor",), "adapterExitCode", False), ((), "error", {"type": "error"})):
            with self.subTest(location=location, key=key):
                runtime = data = load_json(self.original / "runtime.json")
                for part in location:
                    data = data[part]
                data[key] = value
                _write(self.runtime, runtime)
                with self.assertRaises(ValueError):
                    source.read_sample(self.path)

    def test_missing_unbound_and_invalid_snapshots(self):
        runtime = load_json(self.runtime)
        snapshot = runtime["environmentSnapshot"]
        snapshot["files"] = {"hidden": "unverified"}
        _write(self.runtime, runtime)
        with self.assertRaises(ValueError):
            source.read_sample(self.path)
        snapshot["sessionId"] = "wrong"
        _write(self.runtime, runtime)
        self.evidence["environmentSnapshotSha256"] = snapshot_digest(snapshot)
        _write(self.path, self.evidence)
        with self.assertRaises(ValueError):
            source.read_sample(self.path)
        del self.evidence["environmentSnapshotSha256"]
        _write(self.path, self.evidence)
        self.assertEqual(source.read_sample(self.path)[1]["snapshot"], {"status": "missing"})
        del runtime["environmentSnapshot"]
        _write(self.runtime, runtime)
        self.assertEqual(source.read_sample(self.path)[1]["snapshot"], {"status": "missing"})

    def test_reject_rehashed_snapshot_with_tickets_contradicting_receipts(self):
        runtime = load_json(self.runtime)
        snapshot = runtime["environmentSnapshot"]
        snapshot["ticketState"]["tickets"] = []
        self.evidence["environmentSnapshotSha256"] = snapshot_digest(snapshot)
        _write(self.runtime, runtime)
        _write(self.path, self.evidence)
        with self.assertRaises(ValueError):
            source.read_sample(self.path)

    def test_both_index_versions_bind_manifest_and_repeat_digest_checks(self):
        for include_manifest in (False, True):
            if include_manifest:
                path = self.run / "run.json"
                self.row["sourceFiles"][path.relative_to(self.base).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
            _write(self.index, [self.row])
            item, = source.index_sources(self.index, self.base)
            self.assertEqual(item["evidencePath"], str(self.path))
            self.assertEqual(len(item["sourceFiles"]), 6 + int(include_manifest))
            binding = source.read_sample(self.path, indexed=item)[0]
            self.assertEqual(len(binding["files"]), 7)
        self.runtime.write_bytes(self.runtime.read_bytes() + b" ")
        with self.assertRaises(ValueError):
            source.read_sample(self.path, indexed=item)

    def test_reject_duplicate_mixed_incomplete_and_escaping_indexes(self):
        files = self.row["sourceFiles"]
        reduced = {k: v for k, v in files.items() if k != "task/runtime.json"}
        for rows in ([self.row, self.row], [self.row, {**self.row, "id": "02"}],
                     [{**self.row, "source": "live"}], [{**self.row, "sourceFiles": reduced}],
                     *([{**self.row, "sourceFiles": {**reduced, name: "0" * 64}}]
                       for name in ("task/runtime.json", "task/host-result.json", "../runtime.json", str(self.runtime)))):
            with self.subTest(count=len(rows)):
                _write(self.index, rows)
                with self.assertRaises(ValueError):
                    source.index_sources(self.index, self.base)

    def test_reject_links_and_absolute_or_parent_recording_paths(self):
        for run_dir in (str(self.run), "other/../traces", "../outside"):
            _write(self.path, {**self.evidence, "runDir": run_dir})
            with self.assertRaises(ValueError):
                source.read_sample(self.path)
        _write(self.path, self.evidence)
        os.link(self.runtime, self.base / "alias.json")
        with self.assertRaises(ValueError):
            source.read_sample(self.path)

    def test_reenumerate_after_scoring_and_before_publication(self):
        binding = source.read_sample(self.path)[0]
        evaluate = source.evaluate

        def changed(*args):
            fresh = evaluate(*args)
            path = self.run / "run.json"
            path.write_bytes(path.read_bytes() + b" ")
            return fresh

        with patch.object(source, "evaluate", side_effect=changed), self.assertRaises(ValueError):
            source.read_sample(self.path)
        with self.assertRaises(ValueError):
            source.assert_unchanged(binding)
        (self.run / "pending.tmp").touch()
        with self.assertRaises(ValueError):
            source.read_sample(self.path)

    def test_ignore_hidden_fields_and_pair_parallel_results_by_call_sequence(self):
        trace = self.base / "events.jsonl"
        text = {"type": "text", "text": "task"}
        events = [("user/message", {"source": {"kind": "user"}, "content": [text]}),
                  ("request/header", {"authorization": "hidden"}),
                  *(("tool/call", {"callId": k, "name": "read", "arguments": "{}"}) for k in ("a", "b")),
                  *(("tool/result", {"message": {"toolCallId": k, "isError": False,
                                                "content": [text, {"type": "text", "text": "\r\n"}]}})
                    for k in ("b", "a")),
                  ("assistant/message", {"message": {"content": [{"type": "reasoning", "text": "hidden"}, text]}}),
                  ("turn/end", {"reason": {"kind": "completed", "detail": "hidden"}})]

        def project():
            trace.write_text("".join(json.dumps({"formatVersion": 1, "event": {"type": name, "data": data,
                                                                              "seq": i}}) + "\n"
                                     for i, (name, data) in enumerate(events, 8)), encoding="utf-8")
            return source._events(trace, "task")[0]

        view = project()
        self.assertEqual([e["callSeq"] for e in view if "callSeq" in e], [11, 10])
        self.assertEqual(view[2]["text"], "task\r\n")
        self.assertNotIn("hidden", json.dumps(view))
        events[4][1]["message"]["content"] = [{"type": "image", "data": "hidden"}]
        with self.assertRaises(ValueError):
            project()
