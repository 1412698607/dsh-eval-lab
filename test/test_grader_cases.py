"""Exercise the hand-specified grader cases against real synthetic recordings."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from dsh_eval.environment import snapshot_digest
from dsh_eval.evaluate import evaluate
from dsh_eval.formats import load_json
from dsh_eval.grader_cases import build_cases
from dsh_eval.runner import run_synthetic_case


def _files(directory):
    return {path: path.read_bytes() for path in directory.rglob("*") if path.is_file()}


class GraderCasesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(prefix="grader-")
        cls.addClassCleanup(tmp.cleanup)
        cls.directory = Path(tmp.name).resolve() / "samples"
        cls.original_bytes = {}

        def record(*args, **kwargs):
            result = run_synthetic_case(*args, **kwargs)
            original = Path(result["association"]["casePath"]).parent
            cls.original_bytes.update(_files(original))
            # Supply real run metadata but withhold the runner's verdict and assertion rows.
            return {key: result[key] for key in ("association", "source", "recording", "execution")}

        with patch("dsh_eval.grader_cases.run_synthetic_case", side_effect=record):
            cls.samples = build_cases(cls.directory)
        cls.by_id = {sample["id"]: sample for sample in cls.samples}
        cls.before = _files(cls.directory)
        cls.results = {key: evaluate(sample["casePath"], sample["evidencePath"])
                       for key, sample in cls.by_id.items()}

    def test_fixed_suites_reuse_five_recordings(self):
        self.assertEqual(len(self.samples), len(self.by_id))
        self.assertEqual(sum(sample["suite"] == "core" for sample in self.samples), 10)
        self.assertEqual({s["id"] for s in self.samples if s["suite"] == "extended"},
                         {"ticket-invalid-budget", "reply-case"})
        self.assertEqual(len(self.samples), 12)
        self.assertEqual(len({s["casePath"] for s in self.samples}), 12)
        self.assertEqual(len({result["caseRunId"] for result in self.results.values()}), 5)
        for sample in self.samples:
            with self.subTest(sample=sample["id"]):
                for field in ("casePath", "evidencePath"):
                    path = Path(sample[field])
                    self.assertTrue(path.is_absolute() and path.is_relative_to(self.directory))
                result = self.results[sample["id"]]
                self.assertEqual(result["source"], "synthetic")
                self.assertEqual(result["execution"]["status"], "completed")
                self.assertEqual(result["recording"]["outcome"], "complete")
                self.assertIs(load_json(result["association"]["runtimeReport"])["modelCalled"], False)
                original = load_json(self.directory / "runs" / result["caseRunId"] / "case.json")
                self.assertEqual(result["case"], {**original, "assertions": result["case"]["assertions"]})

    def test_production_grader_matches_all_contracts(self):
        for sample in self.samples:
            with self.subTest(sample=sample["id"]):
                result = self.results[sample["id"]]
                expected = sample["expected"]
                self.assertEqual(result["outcome"], expected["outcome"])
                self.assertTrue(expected["assertions"])
                rows = {row["id"]: row.get("outcome") for row in result["assertions"]["results"]}
                diagnostics = {row["id"]: row for row in result["assertionDiagnostics"]["results"]}
                for key, check in expected["assertions"].items():
                    self.assertIn(key, rows)
                    self.assertIn(key, diagnostics)
                    self.assertEqual(rows[key], check["outcome"])
                    self.assertEqual({k: diagnostics[key].get(k) for k in ("outcome", "reasonCode")}, check)

    def test_blocked_successor_is_visible_but_cannot_pass(self):
        result = self.results["blocked-move"]
        self.assertEqual(result["outcome"], "failed")
        diagnostics = result["assertionDiagnostics"]["results"]
        self.assertEqual([row.get("id") for row in diagnostics], ["occupied", "move"])
        first, second = diagnostics
        self.assertEqual(second.get("blockedBy"), [first["id"]])
        self.assertIsInstance(second.get("observedMatches"), list)
        self.assertEqual(len(second["observedMatches"]), 1)
        self.assertEqual(self.by_id["blocked-move"]["expected"]["assertions"]["move"],
                         {"outcome": "failed", "reasonCode": "dependency_not_passed"})

    def test_invalid_budget_copy_is_bound_but_undercounts_verified_operations(self):
        valid = self.results["ticket-checked-retry"]
        invalid = self.results["ticket-invalid-budget"]
        self.assertEqual(valid["caseRunId"], invalid["caseRunId"])
        original = Path(valid["association"]["runDir"])
        copied = Path(invalid["association"]["runDir"])
        self.assertNotEqual(original, copied)
        self.assertEqual({copied / path.relative_to(original): data for path, data in _files(original).items()},
                         _files(copied))
        for result in (valid, invalid):
            path = Path(result["association"]["evidencePath"])
            self.assertTrue(Path(result["association"]["runDir"]).is_relative_to(path.parent))
        recovery = valid["assertions"]["results"]
        self.assertTrue(recovery)
        self.assertEqual(recovery[0].get("id"), "recovery")
        self.assertIsInstance(recovery[0].get("actual"), dict)
        self.assertEqual(recovery[0]["actual"].get("path"), "retried")
        self.assertEqual(invalid["assertions"].get("reason"), "More verified ticket operations than admitted requests")
        source = load_json(valid["association"]["runtimeReport"])
        altered = load_json(invalid["association"]["runtimeReport"])
        self.assertIn("intentionally-invalid-budget", Path(invalid["association"]["runtimeReport"]).parts)
        expected = deepcopy(source)
        for key in ("supervisor", "environmentSnapshot"):
            self.assertEqual(source[key]["toolCallBudget"]["admitted"], 3)
            expected[key]["toolCallBudget"]["admitted"] = 2
        self.assertEqual(altered, expected)
        evidence = load_json(invalid["association"]["evidencePath"])
        self.assertEqual(evidence["environmentSnapshotSha256"], snapshot_digest(altered["environmentSnapshot"]))

    def test_generation_and_evaluation_leave_originals_unchanged_and_refuse_reuse(self):
        with self.assertRaises(FileExistsError):
            build_cases(self.directory)
        self.assertEqual(self.original_bytes, _files(self.directory / "runs"))
        self.assertEqual(self.before, _files(self.directory))

    def test_archived_interrupt_stops_generation_and_preserves_the_partial_run(self):
        directory = self.directory.parent / "interrupted"
        with patch("dsh_eval.runner.prepare_workspace", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                build_cases(directory)
        runs = list((directory / "runs").iterdir())
        self.assertEqual(len(runs), 1)
        self.assertIs(load_json(runs[0] / "runtime.json")["userInterrupted"], True)
        self.assertTrue((runs[0] / "evidence.json").is_file())
        self.assertEqual(list((directory / "cases").iterdir()), [])
