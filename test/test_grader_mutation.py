"""Exercise mutation accounting and CLI gates without starting the full grader matrix."""
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
import hashlib
import io
import json
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from dsh_eval import grader_mutation as gate
from dsh_eval.formats import load_json


EXPECTED = {"outcome": "failed",
            "assertions": {"second": {"outcome": "failed", "reasonCode": "dependency_not_passed"}}}


def _cases(directory):
    directory.mkdir()
    for name in ("core", "extra", "evidence", "trace"):
        (directory / name).write_text("{}", encoding="utf-8")
    return [{"id": name, "name": name, "suite": scope, "casePath": str(directory / name),
             "evidencePath": str(directory / "evidence"), "expected": deepcopy(EXPECTED)}
            for name, scope in (("core", "core"), ("extra", "extended"))]


def _worker(identity, samples):
    root = Path(samples[0]["casePath"]).parents[1]
    plan = load_json(root / "plan.json")  # Must exist before even the baseline runs.
    rows = {sample["id"]: deepcopy(EXPECTED) for sample in samples}
    for row in rows.values():
        row["assertions"]["ignored"] = {"outcome": "passed", "reasonCode": "matched"}
    result = {"status": "ok", "results": rows, "sourceSha256": None, "mutatedSha256": None}
    if identity is None:
        return result
    module = next(row["module"] for row in plan["mutants"] if row["id"] == identity)
    result.update(sourceSha256=plan["sourcesSha256"][module], mutatedSha256="b" * 64)
    if identity == "M04":
        rows["core"]["assertions"]["second"].update(outcome="passed", reasonCode="matched")
    elif identity == "M05":
        rows["core"]["assertions"]["second"]["reasonCode"] = "tool_order_mismatch"
    elif identity in ("M08", "M09"):
        if "extra" in rows:
            rows["extra"]["outcome"] = "passed"
    else:
        rows["core"]["outcome"] = "passed"
    return result


def _invoke(*args):
    with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
        code = gate.main(list(map(str, args)))
    return code, out.getvalue(), err.getvalue()


class MutationGateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="mut-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.build = self.enterContext(patch.object(gate, "build_cases", side_effect=_cases))
        self.worker = self.enterContext(patch.object(gate, "run_variant", side_effect=_worker))

    def check(self, name, code, *args):
        root = self.root / name
        actual, out, err = _invoke("--output-dir", root, *args)
        self.assertEqual(actual, code, err)
        report = load_json(root / "report.json")
        self.assertEqual(report["exitCode"], code)
        self.assertEqual(json.loads(out)["suites"], report["suites"])
        self.assertEqual(report["planSha256"], hashlib.sha256((root / "plan.json").read_bytes()).hexdigest())
        return report

    def test_full_projects_both_suites_once_and_preserves_assertion_and_reason_only_hits(self):
        report = self.check("complete #1", 0)
        root = self.root / "complete #1"
        plan = load_json(root / "plan.json")
        self.assertEqual(plan["graderMutationPlanFormatVersion"], 1)
        self.assertEqual(report["graderMutationReportFormatVersion"], 1)
        for item in (plan, report):
            self.assertEqual(item["source"], "synthetic")
            self.assertIs(item["modelCalled"], False)
            self.assertNotIn(str(root), json.dumps(item).replace("\\\\", "\\"))
        self.assertEqual(self.worker.call_count, 11)
        self.assertEqual([call.args[0] for call in self.worker.call_args_list],
                         [None, *(row["id"] for row in plan["mutants"])])
        for call in self.worker.call_args_list:
            for sample in call.args[1]:
                self.assertEqual(set(sample), {"id", "casePath", "evidencePath"})
                self.assertTrue(Path(sample["casePath"]).is_absolute())
        self.assertTrue(set(gate.WORKER_FILES) <= plan["sourcesSha256"].keys())
        for path, digest in plan["inputsSha256"].items():
            self.assertEqual(hashlib.sha256((root / path).read_bytes()).hexdigest(), digest)
        self.assertIn("cases/trace", plan["inputsSha256"])
        self.assertEqual(report["baseline"]["results"], {"core": EXPECTED, "extra": EXPECTED})
        core, full = report["suites"]["core"], report["suites"]["full"]
        self.assertEqual((core["score"], core["exitCode"], core["survivors"]), (.8, 1, ["M08", "M09"]))
        self.assertEqual((full["score"], full["exitCode"], full["survivors"]), (1, 0, []))
        rows = {row["id"]: row for row in report["mutants"]}
        self.assertEqual(rows["M01"]["killedBy"], [{"sampleId": "core", "level": "task"}])
        self.assertEqual(rows["M04"]["killedBy"], [{"sampleId": "core", "level": "assertion"}])
        self.assertEqual(rows["M05"]["killedBy"], [{"sampleId": "core", "level": "reasonCode"}])
        self.assertEqual(rows["M04"]["differences"][0], {"sampleId": "core", "assertionId": "second",
                         "field": "outcome", "expected": "failed", "actual": "passed"})
        text = (root / "summary.md").read_text(encoding="utf-8")
        for phrase in ("总判不变", "仅原因码变化", "M08、M09", "不代表评分准确率"):
            self.assertIn(phrase, text)
        for link in re.findall(r"\]\(([^)]+)\)", text):
            self.assertTrue((root / link).is_file(), link)

    def test_core_only_never_scores_extra_cases_and_fails_on_survivors(self):
        report = self.check("core", 1, "--suite", "core")
        self.assertEqual(list(report["suites"]), ["core"])
        self.assertEqual(report["suites"]["core"]["survivors"], ["M08", "M09"])
        self.assertTrue(all([item["id"] for item in call.args[1]] == ["core"] for call in self.worker.call_args_list))
        self.assertEqual([row["id"] for row in report["mutants"] if row["status"] == "survived"], ["M08", "M09"])

    def test_baseline_mismatch_or_missing_observation_blocks_every_mutation(self):
        for mode in ("task", "reason", "missing", "hash", "timeout"):
            with self.subTest(mode):
                def baseline(identity, samples):
                    row = _worker(identity, samples)
                    actual = row["results"]["extra"]
                    if mode == "task":
                        actual["outcome"] = "passed"
                    elif mode == "reason":
                        actual["assertions"]["second"]["reasonCode"] = "tool_order_mismatch"
                    elif mode == "missing":
                        del actual["assertions"]["second"]
                    elif mode == "hash":
                        row["mutatedSha256"] = "c" * 64
                    else:
                        row["status"] = "timeout"
                    return row
                self.worker.reset_mock()
                self.worker.side_effect = baseline
                report = self.check(mode, 2)
                self.worker.assert_called_once()
                self.assertEqual(report["status"], "baseline_failed")
                expected = {"missing": "error", "hash": "error", "timeout": "timeout"}.get(mode, "failed")
                self.assertEqual(report["baseline"]["status"], expected)
                for suite in report["suites"].values():
                    self.assertEqual((suite["not_run"], suite["denominator"], suite["score"]), (10, 0, None))

    def test_worker_failures_are_excluded_and_override_survivors_without_discarding_kills(self):
        def mixed(identity, samples):
            result = _worker(identity, samples)
            if identity == "M01":
                result.update(status="invalid", error="invalid_mutation")
            elif identity == "M02":
                result.update(status="timeout", error="worker_timeout")
            elif identity == "M03":
                result.update(status="error", error="worker_error")
            elif identity == "M04":
                raise RuntimeError("do not copy worker messages")
            elif identity == "M05":
                result["results"].clear()
            elif identity == "M06":
                result["mutatedSha256"] = result["sourceSha256"]
            elif identity == "M07":
                result["sourceSha256"] = "e" * 64
            return result

        self.worker.side_effect = mixed
        report = self.check("mixed", 2)
        self.assertEqual(report["status"], "incomplete")
        self.assertNotIn("do not copy", json.dumps(report))
        core, full = report["suites"]["core"], report["suites"]["full"]
        self.assertEqual((core["invalid"], core["timeout"], core["error"]), (1, 1, 5))
        self.assertEqual((core["killed"], core["survived"], core["score"], core["exitCode"]), (1, 2, 1 / 3, 2))
        self.assertEqual((full["denominator"], full["score"], full["exitCode"]), (3, 1, 2))

    def test_no_valid_mutants_gives_null_score_and_empty_survivor_list(self):
        def invalid(identity, samples):
            return _worker(identity, samples) if identity is None else {
                "status": "invalid", "sourceSha256": None, "mutatedSha256": None, "results": {}}

        self.worker.side_effect = invalid
        report = self.check("none", 2)
        stats = report["suites"]["full"]
        self.assertEqual((stats["invalid"], stats["score"], stats["survivors"]), (10, None, []))
        self.assertIn("无有效分母", (self.root / "none/summary.md").read_text(encoding="utf-8"))

    def test_unscored_inconsistent_or_unexpected_error_rows_cannot_kill_a_mutant(self):
        bad = {"M01": ("not_run", "execution_not_completed"),
               "M02": ("failed", "recording_not_complete"),
               "M03": ("failed", "matched"),
               "M04": ("insufficient_evidence", "evaluation_evidence_invalid"),
               "M05": ("not_run", "tool_order_mismatch")}

        def malformed(identity, samples):
            result = _worker(identity, samples)
            if identity in bad:
                status, code = bad[identity]
                result["results"]["core"]["assertions"]["second"].update(outcome=status, reasonCode=code)
            return result

        self.worker.side_effect = malformed
        report = self.check("malformed", 2)
        self.assertEqual(report["suites"]["full"]["denominator"], 5)
        for row in report["mutants"]:
            if row["id"] in bad:
                self.assertEqual(row["status"], "error")
                self.assertNotIn("killedBy", row)

    def test_detects_trace_plan_and_source_drift_and_revokes_prior_results(self):
        paths = ("dsh_eval/evaluate.py", "dsh_eval/ticket_recovery.py")
        self.enterContext(patch.object(gate, "ROOT", self.root))
        self.enterContext(patch.object(gate, "_SOURCES", paths))
        (self.root / "dsh_eval").mkdir()
        for path in paths:
            (self.root / path).write_bytes(b"original")
        for reason, target in (("inputs_changed", "inputs_changed/cases/trace"),
                               ("plan_changed", "plan_changed/plan.json"),
                               ("sources_changed", paths[0])):
            with self.subTest(reason):
                def drift(identity, samples):
                    row = _worker(identity, samples)
                    if identity == "M02":
                        (self.root / target).write_bytes(b"changed")
                    return row
                self.worker.side_effect = drift
                code, _, err = _invoke("--output-dir", self.root / reason)
                self.assertEqual(code, 2, err)
                report = load_json(self.root / reason / "report.json")
                self.assertEqual((report["status"], report["integrityError"]), ("integrity_error", reason))
                for stats in report["suites"].values():
                    self.assertEqual((stats["not_run"], stats["unverified"], stats["score"]), (8, 2, None))
                    self.assertEqual(stats["survivors"], [])
                self.assertEqual((self.root / target).read_bytes(), b"changed")

    def test_changed_source_during_case_generation_never_reaches_baseline(self):
        sources = gate._sources()
        first = next(iter(sources))
        with patch.object(gate, "_sources", side_effect=[sources, {**sources, first: "1" * 64}]):
            report = self.check("early", 2)
        self.worker.assert_not_called()
        self.assertEqual((report["integrityError"], report["baseline"]["status"]), ("sources_changed", "not_run"))

    def test_cli_rejects_existing_output_dangling_links_and_non_catalog_options(self):
        sentinel = self.root / "existing"
        sentinel.write_bytes(b"keep")
        link, target = self.root / "link", self.root / "missing"
        if os.name == "nt":
            import _winapi
            target.mkdir()
            _winapi.CreateJunction(str(target), str(link))
            target.rmdir()
        else:
            link.symlink_to(target, target_is_directory=True)
        for path in (self.root, sentinel, link, link / "sub"):
            self.assertEqual(_invoke("--output-dir", path)[0], 2)
        for option in ("--script", "--input-dir", "--suite", "--out"):
            self.assertEqual(_invoke(option, target)[0], 2)
        self.assertFalse(target.exists())
        self.assertEqual(sentinel.read_bytes(), b"keep")
        self.build.assert_not_called()
        self.worker.assert_not_called()

    def test_rejects_linked_generated_input_without_writing_a_plan(self):
        original = self.root / "original"
        original.write_bytes(b"kept")

        def linked(directory):
            samples = _cases(directory)
            (directory / "linked").hardlink_to(original)
            return samples

        self.build.side_effect = linked
        self.assertEqual(_invoke("--output-dir", self.root / "linked")[0], 2)
        self.assertFalse((self.root / "linked/plan.json").exists())
        self.assertEqual(original.read_bytes(), b"kept")
        self.worker.assert_not_called()

    def test_interruption_returns_130_without_a_success_report(self):
        self.worker.side_effect = KeyboardInterrupt
        self.assertEqual(_invoke("--output-dir", self.root / "interrupt")[0], 130)
        self.assertTrue((self.root / "interrupt/plan.json").exists())
        self.assertFalse((self.root / "interrupt/report.json").exists())
        self.build.side_effect = KeyboardInterrupt
        self.assertEqual(_invoke("--output-dir", self.root / "early")[0], 130)

    def test_default_location_uses_a_new_unique_directory_per_run(self):
        with patch.object(gate, "_sources", return_value=gate._sources()), patch.object(gate, "ROOT", self.root):
            locations = [_invoke() for _ in range(2)]
        self.assertEqual([code for code, _, _ in locations], [0, 0], locations)
        first, second = (Path(json.loads(out)["outputDirectory"]) for _, out, _ in locations)
        self.assertNotEqual(first, second)
        for path in (first, second):
            self.assertEqual(path.parent, self.root / "runs/grader-mutations")
            self.assertTrue((path / "summary.md").is_file())
