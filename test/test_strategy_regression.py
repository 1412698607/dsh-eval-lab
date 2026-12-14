"""Exercise the public strategy gates on fixed synthetic archives only."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import os
from pathlib import Path
import re
import shutil
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import unquote

from dsh_eval import strategy_regression as gate
from dsh_eval.formats import load_json


def invoke(*args):
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        return gate.main(list(map(str, args)))


class StrategyGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="gate-")
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name).resolve()
        cls.left, cls.right = cls.root / "get #1", cls.root / "retry (2)"
        with patch("dsh_eval.runner.run_case", side_effect=AssertionError("live runner")):
            for directory, policy in ((cls.left, "ticket-reconcile"), (cls.right, "ticket-blind-retry")):
                if invoke("capture", "--policy", policy, "--output-dir", directory) != 0:
                    raise AssertionError(f"Could not capture {policy}")

    def compare(self, left, right, name, code, *options):
        target = self.root / name
        with patch("dsh_eval.strategy_versions.run_synthetic_case", side_effect=AssertionError("executed a strategy")):
            actual = invoke("compare", "--baseline", left, "--candidate", right, "--output-dir", target, *options)
        report = load_json(target / "report.json")
        self.assertEqual((actual, report["exitCode"]), (code, code), report["errors"])
        self.assertEqual(report["outcome"], ("passed", "failed", "unevaluable")[code])
        self.assertIs(report["modelCalled"], False)
        self.assertEqual((target / "summary.md").read_text(encoding="utf-8"), gate.render_summary(report))
        return report

    def test_real_gate_reverses_direction_and_links_both_traces(self):
        before = [gate.load_version(path) for path in (self.left, self.right)]
        report = self.compare(self.left, self.right, "new/regression", 1)
        self.assertEqual(report["counts"], {"total": 3, "comparable": 3, "regressed": 2, "improved": 0,
                                           "bothPassed": 1, "bothFailed": 0, "incomparable": 0, "diverged": 2})
        self.assertIs(report["hasRegressions"], True)
        self.assertEqual(report["baseline"]["policySha256"], report["candidate"]["policySha256"])
        self.assertNotEqual(report["baseline"]["versionSha256"], report["candidate"]["versionSha256"])
        direct, pre, post = report["pairs"]
        self.assertIsNone(direct["firstDivergence"])
        self.assertEqual((pre["baseline"]["admitted"], pre["candidate"]["admitted"]), (3, 2))
        self.assertEqual(post["candidate"]["reasonCode"], "ticket_blind_retry")
        directory = self.root / "new/regression"
        for side, operation in (("baseline", "eval_get_ticket"), ("candidate", "eval_create_ticket")):
            sample, diff = post[side], post["firstDivergence"][side]
            self.assertEqual((sample["ticketCount"], sample["targetCorrect"]), (1, True))
            self.assertEqual(sample["caseSha256"], post["caseSha256"])
            self.assertEqual((diff["name"], diff["callSeq"], diff["resultSeq"]), (operation, 4, 5))
            for field in ("evidencePath", "evaluationPath", "tracePath"):
                self.assertFalse(Path(sample[field]).is_absolute())
                self.assertTrue((directory / sample[field]).is_file())
        summary = gate.render_summary(report)
        self.assertIn("第 2 次工具调用，工具不同", summary)
        self.assertIn("盲重试", summary)
        for link in re.findall(r"\]\(([^)]+)\)", summary):
            self.assertTrue((directory / unquote(link)).is_file(), link)
        reverse = self.compare(self.right, self.left, "reverse", 0)
        self.assertEqual(reverse["counts"]["improved"], 2)
        self.assertIs(reverse["hasRegressions"], False)
        for version in before:
            gate.assert_unchanged(version)

    def test_budget_stop_wins_without_erasing_confirmed_regressions(self):
        report = self.compare(self.left, self.right, "mixed", 2, "--budget", "all")
        self.assertEqual(report["counts"], {"total": 6, "comparable": 5, "regressed": 3, "improved": 0,
                                           "bothPassed": 2, "bothFailed": 0, "incomparable": 1, "diverged": 4})
        self.assertIs(report["hasRegressions"], True)
        stop, = (pair for pair in report["pairs"] if pair["gaps"])
        self.assertEqual(stop["gaps"], ["baseline_execution_not_completed"])
        self.assertIsNone(stop["baseline"]["ticketCount"])
        self.assertEqual(stop["firstDivergence"]["toolIndex"], 2)

    def test_missing_and_invalid_evidence_are_local_to_their_pairs(self):
        right = shutil.copytree(self.right, self.root / "damaged")
        missing = next(row for row in load_json(right / "plan.json")["samples"]
                       if row["maxToolCalls"] == 3 and row["fault"] == "none")
        (right / "tasks" / missing["caseRunId"] / "evaluation.json").unlink()
        inspect = gate.inspect_behavior

        def reject_one(task, sample):
            if task.parent.parent == right and sample["fault"] == "after_commit":
                raise ValueError("private score content\ud800")
            return inspect(task, sample)

        with patch.object(gate, "inspect_behavior", side_effect=reject_one):
            report = self.compare(self.left, right, "partial", 2)
        self.assertEqual(report["errors"], [])
        self.assertEqual([row["gaps"] for row in report["pairs"]],
                         [["candidate_missing_evidence"], [], ["candidate_invalid_evidence"]])
        self.assertEqual(report["counts"]["regressed"], 1)
        self.assertIs(report["hasRegressions"], True)
        for pair in (report["pairs"][0], report["pairs"][2]):
            self.assertFalse({"evidencePath", "evaluationPath", "tracePath"} & pair["candidate"].keys())
        self.assertEqual(report["pairs"][2]["candidate"]["error"], "ValueError")

    def test_resealed_inspection_redirect_only_invalidates_one_pair_and_keeps_a_regression(self):
        right = shutil.copytree(self.right, self.root / "redirected")
        manifest = load_json(right / "manifest.json")
        key, = (row["caseRunId"] for row in load_json(right / "plan.json")["samples"]
                if row["maxToolCalls"] == 3 and row["fault"] == "before_commit")
        row, = (item for item in manifest["tasks"] if item["caseRunId"] == key)
        path = right / "tasks" / key / "evaluation.json"
        saved = load_json(path)
        saved["recording"]["inspection"]["runDir"] = str(self.left / "traces")
        path.write_bytes(gate._json(saved))
        row["files"]["evaluation.json"] = hashlib.sha256(path.read_bytes()).hexdigest()
        (right / "manifest.json").write_bytes(gate._json(manifest))
        report = self.compare(self.left, right, "inspection", 2)
        self.assertEqual(report["errors"], [])
        self.assertEqual([r["change"] for r in report["pairs"]], ["bothPassed", "incomparable", "regressed"])
        self.assertEqual((report["counts"]["comparable"], report["counts"]["regressed"]), (2, 1))
        self.assertIs(report["hasRegressions"], True)
        pair = report["pairs"][1]
        self.assertEqual(pair["gaps"], ["candidate_invalid_evidence"])
        self.assertIsNone(pair["firstDivergence"])
        for field in ("tracePath", "evaluationPath", "evidencePath"):
            self.assertIn(field, pair["baseline"])
            self.assertNotIn(field, pair["candidate"])
        self.assertNotIn(key, gate.render_summary(report))

    def test_longer_plan_keeps_capture_error_interruption_and_unstarted_slots(self):
        source = self.root / "stopped"
        with patch("dsh_eval.strategy_versions._run", side_effect=["error", "interrupted"]):
            self.assertEqual(invoke("capture", "--policy", "ticket-blind-retry", "--output-dir", source,
                                    "--repeats", 2), 130)
        report = self.compare(self.left, source, "missing-round", 2, "--budget", "all")
        self.assertEqual(report["counts"]["incomparable"], 12)
        self.assertEqual({pair["candidate"]["reasonCode"] for pair in report["pairs"]},
                         {"capture_error", "capture_interrupted", "not_started"})
        self.assertEqual(sum("baseline_missing_sample" in pair["gaps"] for pair in report["pairs"]), 6)
        for pair in report["pairs"]:
            self.assertFalse({"evidencePath", "evaluationPath", "tracePath"} & pair["candidate"].keys())

    def test_change_after_staging_discards_claims_and_stale_evidence_links(self):
        source = shutil.copytree(self.left, self.root / "changed")
        stage = gate._stage

        def change_archive(*args):
            result = stage(*args)
            with (source / "plan.json").open("ab") as stream:
                stream.write(b" ")
            return result

        with patch.object(gate, "_stage", side_effect=change_archive):
            report = self.compare(source, self.right, "late/output", 2)
        self.assertEqual(report["errors"][0]["code"], "source_changed")
        self.assertEqual(report["errors"][0]["directory"], "../../changed")
        self.assertIsNone(report["baseline"])
        self.assertIs(report["hasRegressions"], False)
        self.assertTrue(all(pair["baseline"] is None and pair["change"] == "incomparable" for pair in report["pairs"]))
        self.assertFalse(list(self.root.glob(".candidate-*")))

    def test_cannot_compare_archive_to_its_own_relocated_copy(self):
        copied = shutil.copytree(self.left, self.root / "relocated")
        report = self.compare(self.left, copied, "self", 2)
        self.assertTrue(all(pair["gaps"] == ["shared_task_identity"] for pair in report["pairs"]))

    def test_invalid_selection_and_unreadable_archives_produce_diagnostics(self):
        report = self.compare(self.left, self.root / "absent", "unverified", 2,
                              "--baseline-policy", "ticket-duplicate")
        self.assertEqual(report["status"], "invalid_source")
        self.assertEqual({error["side"] for error in report["errors"]}, {"baseline", "candidate"})
        self.assertEqual(report["pairs"], [])

    def test_malformed_input_cannot_break_or_leak_into_diagnostics(self):
        damaged = self.root / "malformed"
        damaged.mkdir()
        # The duplicate key appears verbatim in the parser's exception, including a lone surrogate.
        (damaged / "plan.json").write_bytes(br'{"private\ud800":1,"private\ud800":2}')
        report = self.compare(self.left, damaged, "diagnostic", 2, "--candidate-policy", "ticket-duplicate")
        self.assertEqual(report["errors"], [{"side": "candidate", "code": "invalid_source",
                                            "directory": "../malformed", "policy": "ticket-duplicate",
                                            "detail": "ValueError"}])
        self.assertEqual(report["counts"]["incomparable"], 3)
        self.assertTrue(all(pair["baseline"] and pair["candidate"] is None for pair in report["pairs"]))

    def test_unsafe_destinations_and_invalid_arguments_write_nothing(self):
        command = ("compare", "--baseline", self.left, "--candidate", self.right, "--output-dir")
        output = self.root / "existing"
        output.write_text("keep", encoding="utf-8")
        link = self.root / "dangling"
        target = self.root / "absent-target"
        if os.name == "nt":
            import _winapi
            target.mkdir()
            _winapi.CreateJunction(str(target), str(link))
            target.rmdir()
        else:
            link.symlink_to(target, target_is_directory=True)
        with patch.object(gate, "load_version", side_effect=AssertionError("unsafe output reached scoring")):
            for path in (output, link, link / "nested", self.left / "reports/a", self.right / "reports/b"):
                self.assertEqual(invoke(*command, path), 2)
            self.assertEqual(invoke(*command, target, "--budget", 4), 2)
            self.assertEqual(invoke("capture", "--policy", "ticket-reconcile", "--repeats", 11,
                                    "--output-dir", target), 2)
        self.assertEqual(output.read_text(encoding="utf-8"), "keep")
        self.assertFalse((self.left / "reports").exists() or (self.right / "reports").exists() or target.exists())
        self.assertTrue(link.is_symlink() or link.is_junction())


class PairTests(unittest.TestCase):
    def test_an_improvement_cannot_cancel_a_regression_and_a_diff_error_is_local(self):
        keys = [(fault, 3, 1) for fault in gate.FAULTS]
        good = {"caseSha256": "a" * 64, "outcome": "passed"}
        bad = {**good, "outcome": "failed"}
        rows = {"baseline": dict(zip(keys, [(good, []), (bad, []), (good, [])])),
                "candidate": dict(zip(keys, [(good, []), (good, []), (bad, [])]))}
        report = gate._report({}, rows, [], "3", keys, Path.cwd())
        self.assertEqual(report["exitCode"], 1)
        self.assertEqual((report["counts"]["improved"], report["counts"]["regressed"]), (1, 1))
        with patch.object(gate, "first_divergence", side_effect=[ValueError("invalid step"), None, None]):
            incomplete = gate._report({}, rows, [], "3", keys, Path.cwd())
        self.assertEqual(incomplete["exitCode"], 2)
        self.assertEqual(incomplete["pairs"][0]["gaps"], ["invalid_divergence"])
        self.assertIs(incomplete["hasRegressions"], True)

    def test_full_hash_and_distinct_verdict_required_for_regression(self):
        key = ("after_commit", 3, 1)
        row = {"caseSha256": "a" * 64, "outcome": "failed", "reasonCode": "ticket_blind_retry"}
        left = {key: (row, [])}
        right = {key: ({**row, "reasonCode": "ticket_duplicate_effect"}, [])}
        self.assertEqual(gate._pair(key, left, right)["change"], "bothFailed")
        right[key][0]["caseSha256"] = "a" * 63 + "b"
        pair = gate._pair(key, left, right)
        self.assertEqual(pair["gaps"], ["case_sha256_mismatch"])
        self.assertEqual(pair["change"], "incomparable")
        self.assertIsNone(pair["firstDivergence"])

    def test_argument_difference_is_readable_without_extra_table_cells_or_links(self):
        step = {"type": "tool/call", "name": "eval_create_ticket", "seq": 2, "callSeq": 2, "resultSeq": 3}
        left = {**step, "arguments": {"key": "request-001"}}
        right = {**step, "arguments": {"key": "request-002", "title": "a|b [link](other) <b>"}}
        detail = gate._divergence_text({"firstDivergence": gate.first_divergence([left], [right]),
                                        "baseline": {"tracePath": "a.jsonl"}, "candidate": {"tracePath": "b.jsonl"}})
        self.assertIn("第 1 次工具调用，工具参数不同", detail)
        for expected in ("request-001", "request-002", "a.jsonl", "b.jsonl"):
            self.assertIn(expected, detail)
        for unsafe in ("|", "[link]", "<b>"):
            self.assertNotIn(unsafe, detail)
