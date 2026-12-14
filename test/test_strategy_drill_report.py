"""Exercise the offline drill checks on a single real set of synthetic captures."""
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from dsh_eval import drill_report as drill
from dsh_eval.drill_runner import run_drill
from dsh_eval.formats import load_json
from dsh_eval.runner import ROOT


def _contents(root):
    return {path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()}


class StrategyDrillReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="drill-")
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name).resolve() / "run"
        cls.root.mkdir()
        cls.exits = run_drill(cls.root)
        observe = drill._observations

        def collect(versions, comparisons):
            # Keep the genuine observations for focused negative tests without invoking inspect each time.
            cls.rows = observe(versions, comparisons)
            return cls.rows

        with patch.object(drill, "_observations", side_effect=collect):
            cls.files = drill.checked_files(cls.root, cls.exits)

    def test_five_measured_gates_and_only_bounded_public_data(self):
        self.assertEqual(self.exits, {"unchanged": 0, "regression": 1, "equivalent": 0,
                                     "incomplete": 2, "improvement": 0})
        self.assertEqual(set(self.files), {"drill.json", "summary.md"})
        data = json.loads(self.files["drill.json"])
        self.assertEqual((data["source"], data["policy"], data["budget"]), ("synthetic", "ticket-reconcile", 3))
        self.assertIs(data["modelCalled"], False)
        scripts = {name: hashlib.sha256((self.root / name / "policy.js.txt").read_bytes()).hexdigest()
                   for name in ("baseline", "broken", "equivalent")}
        self.assertEqual(len(set(scripts.values())), 3)
        self.assertEqual(data["scriptSha256"], scripts)
        cases = data["scenarios"]
        self.assertEqual(list(cases), list(self.exits))
        for name, code in self.exits.items():
            self.assertEqual((cases[name]["expectedExitCode"], cases[name]["actualExitCode"]), (code, code))
        self.assertEqual([item["counts"]["diverged"] for item in cases.values()], [0, 2, 2, 1, 2])
        self.assertEqual(cases["regression"]["counts"]["regressed"], 2)
        self.assertEqual(cases["improvement"]["counts"]["improved"], 2)
        self.assertEqual(cases["incomplete"]["counts"]["regressed"], 1)
        self.assertEqual(cases["incomplete"]["gap"], {"fault": "before_commit", "code": "candidate_missing_evidence"})
        diff = cases["regression"]["afterCommit"]
        self.assertEqual((diff["kind"], diff["toolIndex"]), ("tool_name", 2))
        for side, name, code in (("baseline", "eval_get_ticket", "matched"),
                                 ("candidate", "eval_create_ticket", "ticket_blind_retry")):
            self.assertEqual(diff[side], {"name": name, "reasonCode": code, "callSeq": 4, "resultSeq": 5,
                                          "admitted": 2, "ticketCount": 1, "targetCorrect": True})
        text = b"".join(self.files.values()).decode("utf-8")
        self.assertIn("演习", text)
        self.assertNotRegex(text, r"[0-9a-f]{8}-[0-9a-f]{4}-|request-001|Replace keyboard|\.jsonl|\.js\.txt")
        self.assertNotIn(str(self.root), text)

    def test_relocation_is_read_only_and_invokes_only_the_trusted_inspector(self):
        moved = shutil.copytree(self.root, self.root.parent / "copy")
        before = _contents(moved)
        execute = subprocess.run

        def inspector(command, **kwargs):
            self.assertEqual(command[:3], ["node", str(ROOT / "scripts/inspect.js"), "--run"])
            return execute(command, **kwargs)

        with patch.object(subprocess, "run", side_effect=inspector), patch(
                "dsh_eval.strategy_versions.run_synthetic_case", side_effect=AssertionError("executed a policy")):
            self.assertEqual(drill.checked_files(moved, self.exits), self.files)
        self.assertEqual(_contents(moved), before)

    def test_requires_exact_measured_integer_exits(self):
        for exits in ({}, {**self.exits, "extra": 0}, {**self.exits, "regression": True},
                      {**self.exits, "unchanged": 0.0}, {**self.exits, "incomplete": 0}):
            with self.subTest(exits=exits), self.assertRaises(ValueError):
                drill.checked_files(self.root, exits)

    def test_runner_cannot_substitute_the_baseline_for_the_restored_capture(self):
        with patch.dict(drill.SCENARIOS, improvement=("broken", "baseline", 0)), \
                self.assertRaisesRegex(ValueError, "scenario configuration"):
            drill.checked_files(self.root, self.exits)

    def test_rebuilt_gate_cannot_relabel_the_source_or_mutate_its_input_rows(self):
        build = drill.gate._report

        def changed(*args):
            report = build(*args)
            if field == "reasonCode":
                report["pairs"][0]["candidate"][field] = "ticket_blind_retry"
            else:
                report["candidate"][field] = report["baseline"][field]
            return report

        with patch.object(drill, "_observations", return_value=deepcopy(self.rows)), \
                patch.object(drill.gate, "_report", side_effect=changed):
            for field in ("experimentId", "directory", "archiveSha256", "reasonCode"):
                with self.subTest(field=field), self.assertRaisesRegex(ValueError, "source|pair"):
                    drill.checked_files(self.root, self.exits)

    def redirect_evaluation(self, archive, fault, budget):
        plan = load_json(archive / "plan.json")
        bad, = (row["caseRunId"] for row in plan["samples"]
                if row["fault"] == fault and row["maxToolCalls"] == budget)
        manifest = load_json(archive / "manifest.json")
        other = next(row["caseRunId"] for row in manifest["tasks"] if row["caseRunId"] != bad)
        sample, = (row for row in manifest["tasks"] if row["caseRunId"] == bad)
        path = archive / "tasks" / bad / "evaluation.json"
        evaluation = load_json(path)
        evaluation["association"]["evidencePath"] = str(archive / "tasks" / other / "evidence.json")
        path.write_bytes(drill.experiment._json(evaluation))
        sample["files"]["evaluation.json"] = hashlib.sha256(path.read_bytes()).hexdigest()
        (archive / "manifest.json").write_bytes(drill.experiment._json(manifest))

    def test_rejects_redirected_evaluation_even_with_an_updated_manifest(self):
        moved = shutil.copytree(self.root, self.root.parent / "assoc")
        self.redirect_evaluation(moved / "baseline", "none", 2)
        with self.assertRaisesRegex(ValueError, "Unexpected drill observation for ticket-reconcile at none, budget 2"):
            drill.checked_files(moved, self.exits)

    def test_resealed_redirect_in_a_passing_comparison_is_rejected_by_the_gate_and_drill(self):
        moved = shutil.copytree(self.root, self.root.parent / "redirect")
        archive = moved / "equivalent"
        original = load_json(moved / "comparisons/equivalent/report.json")
        self.redirect_evaluation(archive, "before_commit", 3)
        before = _contents(moved)
        output = moved.parent / "recompare"
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            code = drill.gate.main(["compare", "--baseline", str(moved / "baseline"), "--candidate", str(archive),
                                    "--output-dir", str(output)])
        report = load_json(output / "report.json")
        self.assertEqual((original["exitCode"], code, report["exitCode"]), (0, 2, 2))
        self.assertEqual(report["counts"]["comparable"], 2)
        self.assertEqual([row["gaps"] for row in report["pairs"]], [[], ["candidate_invalid_evidence"], []])
        with self.assertRaisesRegex(ValueError, "Unexpected drill observation for ticket-reconcile-list at before_commit, budget 3"):
            drill.checked_files(moved, self.exits)
        self.assertEqual(_contents(moved), before)

    def test_rechecks_policy_bytes_after_verification(self):
        policy = self.root.parent / "policy.js"
        policy.write_bytes(drill.experiment.POLICY.read_bytes())

        def change(*args):
            policy.write_bytes(b"changed")
            return self.rows

        with patch.object(drill.experiment, "POLICY", policy), patch.object(drill, "_observations", side_effect=change), \
                self.assertRaisesRegex(ValueError, "Policy changed"):
            drill.checked_files(self.root, self.exits)

    def test_a_copy_cannot_stand_in_for_the_independent_rerun(self):
        restored = self.root / "restored"
        saved = restored.rename(self.root.parent / "original")
        self.addCleanup(saved.rename, restored)
        shutil.copytree(self.root / "baseline", restored)
        self.addCleanup(shutil.rmtree, restored)
        with self.assertRaisesRegex(ValueError, "independent"):
            drill.checked_files(self.root, self.exits)

    def test_rejects_an_extra_gap_even_at_the_uncompared_budget(self):
        copy = self.root / "incomplete"
        sample = next(s for s in load_json(copy / "plan.json")["samples"] if s["maxToolCalls"] == 2)
        task = copy / "tasks" / sample["caseRunId"]
        saved = task.rename(self.root.parent / "omitted")
        self.addCleanup(saved.rename, task)
        with self.assertRaisesRegex(ValueError, "exact broken snapshot"):
            drill.checked_files(self.root, self.exits)

    def test_incomplete_must_preserve_observations_and_omit_only_the_named_task(self):
        versions = drill._archives(self.root)
        for fault in ("none", "before_commit", "after_commit"):
            copied = deepcopy(self.rows["incomplete"])
            copied[fault, 3, 1][0]["caseRunId"] = "wrong-task"
            indexes = {**self.rows, "incomplete": copied}
            with self.subTest(fault=fault), patch.object(
                    drill.gate, "_index", side_effect=lambda version, *_: indexes[Path(version["directory"]).name]), \
                    self.assertRaisesRegex(ValueError, "copied observation"):
                drill._observations(versions, self.root / "comparisons")

    def test_blind_retry_must_be_the_expected_failure_even_at_budget_two(self):
        sample = next(s for s in drill.load_version(self.root / "broken")["samples"]
                      if s["fault"] == "after_commit" and s["maxToolCalls"] == 2)
        for step, field, value in ((2, "name", "eval_get_ticket"), (2, "name", "create_ticket"),
                                   (1, "text", "wrong fault"), (-2, "text", "unexpected answer")):
            row, steps = deepcopy(self.rows["broken"]["after_commit", 2, 1])
            steps[step][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                drill._check_behavior(sample, "ticket-blind-retry", row, steps)

    def test_both_report_files_are_rebuilt_from_verified_observations(self):
        with patch.object(drill, "_observations", return_value=self.rows):
            for path in ("regression/summary.md", "incomplete/report.json"):
                file = self.root / "comparisons" / path
                original = file.read_bytes()
                try:
                    file.write_bytes(original + b" ")
                    with self.subTest(path=path), self.assertRaisesRegex(ValueError, "Unexpected bytes"):
                        drill.checked_files(self.root, self.exits)
                finally:
                    file.write_bytes(original)

    def test_incomplete_case_rejects_a_source_error_or_erased_regression(self):
        report = load_json(self.root / "comparisons/incomplete/report.json")
        rows = {side: self.rows[name] for side, name in (("baseline", "baseline"), ("candidate", "incomplete"))}
        for path, value in ((("status",), "invalid_source"), (("errors",), [{"code": "invalid_source"}]),
                            (("hasRegressions",), False), (("counts", "regressed"), True),
                            (("pairs", 1, "gaps"), ["candidate_invalid_evidence"]),
                            (("pairs", 2, "change"), "bothPassed"),
                            (("pairs", 2, "firstDivergence", "candidate", "callSeq"), 6)):
            changed = current = deepcopy(report)
            for part in path[:-1]:
                current = current[part]
            current[path[-1]] = value
            with self.subTest(path=path), self.assertRaises(ValueError):
                drill._check_scenario("incomplete", changed, rows, 2)
