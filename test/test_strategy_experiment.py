"""Exercise the real synthetic ticket matrix and its read-only verifier."""
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from dsh_eval import strategy_experiment as strategy
from dsh_eval.environment import snapshot_digest
from dsh_eval.formats import load_json


def digests(directory):
    return {item.relative_to(directory): hashlib.sha256(item.read_bytes()).hexdigest()
            for item in directory.rglob("*") if item.is_file()}


class StrategyPlanTests(unittest.TestCase):
    def test_reversed_pairs_and_rotated_start_in_all_six_strata(self):
        experiment = str(uuid4())
        plan, cases = strategy._prepare(experiment, 10)
        self.assertEqual((plan, cases), strategy._prepare(experiment, 10))
        self.assertEqual(len(plan["samples"]), 300)
        self.assertEqual(len({row["caseRunId"] for row in plan["samples"]}), 300)
        self.assertEqual(len(cases), 6)
        for key, case in cases.items():
            samples = [row for row in plan["samples"] if (row["fault"], row["maxToolCalls"]) == key]
            self.assertEqual({row["caseSha256"] for row in samples}, {snapshot_digest(case)})
            rounds = [[row["policy"] for row in samples if row["repeat"] == repeat] for repeat in range(1, 11)]
            self.assertEqual(rounds[0], plan["policies"])
            self.assertEqual(rounds[1::2], [order[::-1] for order in rounds[::2]])
            for position in zip(*rounds):
                self.assertEqual(Counter(position), dict.fromkeys(plan["policies"], 2))
        for repeats in (False, True, 1.0, 0, 11):
            with self.assertRaises(ValueError):
                strategy._prepare(experiment, repeats)

    def test_failure_and_interrupt_preserve_the_preallocated_plan(self):
        with tempfile.TemporaryDirectory() as base, redirect_stderr(io.StringIO()):
            for error, code in [(ValueError("failed"), 2), (KeyboardInterrupt(), 130)]:
                directory = Path(base).resolve() / str(code)
                with patch.object(strategy, "run_synthetic_case", side_effect=error) as run:
                    self.assertEqual(strategy.main(["--output-dir", str(directory)]), code)
                plan = load_json(directory / "plan.json")
                self.assertEqual(len(plan["samples"]), 60)
                self.assertEqual(run.call_args.kwargs["case_run_id"], plan["samples"][0]["caseRunId"])
                self.assertEqual(run.call_args.kwargs["batch_id"], plan["experimentId"])
                self.assertFalse((directory / "report.json").exists())
                self.assertEqual(strategy.main(["--verify", str(directory)]), 2)
                self.assertEqual(strategy.main(["--output-dir", str(directory)]), 2)

    def test_existing_and_dangling_outputs(self):
        with tempfile.TemporaryDirectory() as base, redirect_stderr(io.StringIO()):
            output = Path(base).resolve() / "out"
            output.write_text("keep", encoding="utf-8")
            self.assertEqual(strategy.main(["--output-dir", str(output)]), 2)
            self.assertEqual(output.read_text(encoding="utf-8"), "keep")
            link = output.with_name("link")
            target = output.with_name("missing")
            if os.name == "nt":
                import _winapi
                target.mkdir()
                _winapi.CreateJunction(str(target), str(link))
                target.rmdir()
            else:
                link.symlink_to(target, target_is_directory=True)
            self.assertEqual(strategy.main(["--output-dir", str(link)]), 2)
            self.assertTrue(link.is_symlink() or link.is_junction())
            self.assertFalse(target.exists())

    def test_verify_never_accepts_generation_options(self):
        with tempfile.TemporaryDirectory() as base, redirect_stderr(io.StringIO()):
            new = Path(base) / "new"
            for options in (["--output-dir", str(new)], ["--repeats", "1"]):
                self.assertEqual(strategy.main(["--verify", base, *options]), 2)
            self.assertEqual(list(Path(base).iterdir()), [])


class StrategyExperimentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="strategy-")
        cls.addClassCleanup(temp.cleanup)
        cls.directory = Path(temp.name).resolve() / "moved"
        source = cls.directory.with_name("original")
        output = io.StringIO()
        with patch("dsh_eval.runner.run_case", side_effect=AssertionError("live runner")), redirect_stdout(output):
            status = strategy.main(["--repeats", "1", "--output-dir", str(source)])
        if status or "modelCalled=false" not in output.getvalue():
            raise AssertionError(f"Could not generate the real synthetic matrix: {status}")
        cls.output = output.getvalue()
        source.rename(cls.directory)
        cls.plan = load_json(cls.directory / "plan.json")
        cls.report = load_json(cls.directory / "report.json")

    def verify(self, status):
        before = digests(self.directory)
        with patch.object(strategy, "run_synthetic_case", side_effect=AssertionError("unexpected execution")), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(strategy.main(["--verify", str(self.directory)]), status, errors.getvalue())
        self.assertEqual(digests(self.directory), before)

    def test_relocated_matrix_has_only_synthetic_frozen_tasks(self):
        self.verify(0)
        self.assertIn("scored/planned", self.output)
        self.assertIn("ticket-reconcile-list 5/5 5/6 3/3 1/6", " ".join(self.output.split()))
        self.assertEqual(self.report["planSha256"], snapshot_digest(self.plan))
        self.assertEqual(self.plan["policySha256"], hashlib.sha256(strategy.POLICY.read_bytes()).hexdigest())
        self.assertEqual(len(self.plan["inputs"]), 6)
        for row in self.plan["inputs"]:
            expected = load_json(strategy.TEMPLATE)
            expected["configRef"].update(provider="synthetic", model="scripted")
            expected["caseId"] = row["caseId"]
            expected["budget"]["maxToolCalls"] = row["maxToolCalls"]
            expected["environment"]["stateful"]["ticketService"]["firstCreateFault"] = row["fault"]
            self.assertEqual(load_json(self.directory / row["inputPath"]), expected)
            self.assertEqual(row["caseSha256"], snapshot_digest(expected))
        rows = self.report["observations"]
        self.assertEqual(Counter(row["outcome"] for row in rows), {"passed": 16, "failed": 12, "unevaluable": 2})
        for name in ("caseRunId", "sampleId", "runId", "sessionId"):
            self.assertEqual(len({row[name] for row in rows}), 30)
        for row in rows:
            task = self.directory / "tasks" / row["caseRunId"]
            runtime = load_json(task / "runtime.json")
            self.assertIs(runtime["modelCalled"], False)
            self.assertEqual(runtime["syntheticOptions"]["scenario"], row["policy"])
            self.assertEqual(snapshot_digest(load_json(task / "case.json")), row["caseSha256"])
            if row["executionStatus"] == "budget_exceeded":
                self.assertEqual((row["fault"], row["maxToolCalls"], row["outcome"], row["admitted"]),
                                 ("before_commit", 2, "unevaluable", 2))
                self.assertIn(row["policy"], ("ticket-reconcile", "ticket-reconcile-list"))

    def test_rejects_missing_repeated_reordered_or_reassigned_samples(self):
        path = self.directory / "plan.json"
        original = path.read_bytes()
        try:
            for change in ("missing", "repeat", "reorder", "reassign", "wrong_type"):
                with self.subTest(change=change):
                    plan = deepcopy(self.plan)
                    samples = plan["samples"]
                    if change == "missing":
                        samples.pop()
                    elif change == "repeat":
                        samples[-1] = samples[0]
                    elif change == "reorder":
                        samples.reverse()
                    elif change == "reassign":
                        samples[0]["caseRunId"] = str(uuid4())
                    else:
                        samples[0]["repeat"] = True
                    path.write_bytes((json.dumps(plan, ensure_ascii=False, indent=2) + "\n").encode())
                    self.verify(2)
        finally:
            path.write_bytes(original)

    def test_source_and_report_changes_including_semantically_neutral_evidence_edit(self):
        sample = self.plan["samples"][0]
        for relative in ("summary.md", "report.json", self.plan["inputs"][0]["inputPath"],
                         f"tasks/{sample['caseRunId']}/evidence.json"):
            path = self.directory / relative
            original = path.read_bytes()
            try:
                with self.subTest(relative=relative):
                    path.write_bytes(original + b" ")
                    self.verify(2)
            finally:
                path.write_bytes(original)
        with patch.object(strategy, "POLICY", strategy.TEMPLATE):
            self.verify(2)

    def test_redirected_case_is_rejected_even_with_a_matching_observation_digest(self):
        report = deepcopy(self.report)
        first, other = report["observations"][:2]
        path = self.directory / "tasks" / first["caseRunId"] / "evaluation.json"
        target = self.directory / "report.json"
        self.addCleanup(path.write_bytes, path.read_bytes())
        self.addCleanup(target.write_bytes, target.read_bytes())
        saved = load_json(path)
        saved["association"]["casePath"] = str(self.directory / "tasks" / other["caseRunId"] / "case.json")
        path.write_bytes(strategy._json(saved))
        first["files"]["evaluation.json"] = hashlib.sha256(path.read_bytes()).hexdigest()
        target.write_bytes(strategy._json(report))
        self.assertEqual(strategy.render_summary(report), (self.directory / "summary.md").read_text(encoding="utf-8"))
        self.verify(2)

    def test_rejects_unexpected_verdict_and_late_source_change(self):
        real_inspect = strategy.inspect_sample
        with patch.object(strategy, "inspect_sample", side_effect=lambda *args: {**real_inspect(*args), "admitted": 2}):
            self.verify(2)
        path = self.directory / "tasks" / self.plan["samples"][0]["caseRunId"] / "traces" / "extra"
        real_build = strategy.build_report

        def change_during_summary(*args):
            path.mkdir()
            return real_build(*args)

        try:
            with patch.object(strategy, "build_report", side_effect=change_during_summary), \
                    redirect_stderr(io.StringIO()):
                self.assertEqual(strategy.main(["--verify", str(self.directory)]), 2)
        finally:
            if path.exists():
                path.rmdir()
