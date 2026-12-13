"""Check the public synthetic strategy projection without starting any tasks."""
from collections import Counter
from copy import deepcopy
import hashlib
import json
import unittest

from dsh_eval.environment import snapshot_digest
from dsh_eval.strategy_public import _summary, public_files
from dsh_eval.strategy_report import POLICIES, build_report
from test_strategy_report import fixture


class StrategyPublicTests(unittest.TestCase):
    def setUp(self):
        self.plan, self.rows = fixture()
        self.report = build_report(self.plan, self.rows)
        self.files = public_files(self.plan, self.report)
        self.data = json.loads(self.files["strategy.json"])

    def test_manifest_binds_raw_bytes_and_plan_and_output_is_stable(self):
        self.assertEqual(set(self.files), {"strategy.json", "summary.md", "manifest.json"})
        manifest = json.loads(self.files["manifest.json"])
        self.assertEqual(manifest["strategyManifestFormatVersion"], 1)
        self.assertEqual(self.data["strategyPublicFormatVersion"], 1)
        self.assertIs(manifest["includesRawEvidence"], False)
        for obj in (self.data, manifest):
            self.assertEqual(obj["planSha256"], snapshot_digest(self.plan))
            self.assertEqual(obj["policySha256"], self.plan["policySha256"])
            self.assertEqual(obj["source"], "synthetic")
            self.assertIs(obj["modelCalled"], False)
        self.assertEqual(manifest["files"], {
            name: {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
            for name, raw in self.files.items() if name != "manifest.json"
        })
        reordered = json.loads(json.dumps([self.plan, self.report], sort_keys=True))
        self.assertEqual(public_files(*reordered), self.files)

    def test_public_observations_support_recounting_and_preserve_missing_values(self):
        rows = self.data["observations"]
        self.assertEqual(len(rows), 60)
        self.assertEqual(Counter(row["outcome"] for row in rows), {"passed": 32, "failed": 24, "unevaluable": 4})
        self.assertEqual(self.data["totals"], {"planned": 60, "evaluable": 56, "passed": 32, "failed": 24,
                                              "budgetExceeded": 4, "admitted": sum(row["admitted"] for row in rows)})
        self.assertEqual(self.data["totals"]["admitted"], 96)
        self.assertEqual(self.data["overall"]["recovery"], {"numerator": 12, "denominator": 36, "value": 12 / 36})
        self.assertEqual(self.data["byPolicy"], self.report["byPolicy"])
        self.assertEqual(self.data["strata"], self.report["strata"])
        self.assertEqual(len(self.data["strata"]), 6)
        for layer in self.data["strata"]:
            for policy in POLICIES:
                group = [row for row in rows if row["caseSha256"] == layer["caseSha256"] and row["policy"] == policy]
                self.assertEqual({row["repeat"] for row in group}, {1, 2})
                metrics = layer["byPolicy"][policy]
                evaluated = sum(row["outcome"] != "unevaluable" for row in group)
                self.assertEqual(metrics["coverage"]["numerator"], evaluated)
                self.assertEqual(metrics["taskPass"]["denominator"], evaluated)
                self.assertEqual(metrics["meanAdmitted"]["numerator"], sum(row["admitted"] for row in group))
                if not evaluated:
                    self.assertIsNone(metrics["taskPass"]["value"])
                    for row in group:
                        self.assertIsNone(row["ticketCount"])
                        self.assertIsNone(row["targetCorrect"])

    def test_every_candidate_resolves_to_the_same_condition_as_its_baseline(self):
        rows = {row["sampleId"]: row for row in self.data["observations"]}
        pairs = self.data["pairs"]
        self.assertEqual(len(rows), 60)
        self.assertEqual(len(pairs), 48)
        self.assertEqual({p["candidateSampleId"] for p in pairs},
                         {key for key, row in rows.items() if row["policy"] != POLICIES[0]})
        self.assertEqual(self.data["comparisons"], self.report["comparisons"])
        for pair in pairs:
            baseline, candidate = rows[pair["baselineSampleId"]], rows[pair["candidateSampleId"]]
            self.assertEqual(baseline["policy"], self.data["baselinePolicy"])
            for field in ("fault", "maxToolCalls", "repeat", "caseSha256"):
                self.assertEqual(baseline[field], candidate[field])
            self.assertEqual(pair["admittedDelta"], candidate["admitted"] - baseline["admitted"])
            expected = {("passed", "passed"): "bothPassed", ("failed", "passed"): "improved",
                        ("failed", "failed"): "bothFailed", ("failed", "unevaluable"): "incomparable"}
            self.assertEqual(pair["change"], expected[baseline["outcome"], candidate["outcome"]])

    def test_public_files_exclude_raw_ids_paths_and_free_text(self):
        self.rows[0].update(runId="private-run", sessionId="private-session")
        self.rows[0]["files"]["private-input.txt"] = "a" * 64
        self.assertEqual(self.files, public_files(self.plan, build_report(self.plan, self.rows)))
        text = b"".join(self.files.values()).decode("utf-8")
        for token in ("private-", self.plan["experimentId"], self.rows[0]["caseRunId"], "tasks/", "evidence.json",
                      "runId", "sessionId", "experimentId", "caseRunId", "callId", "locations", "inputPath", '"path"'):
            self.assertNotIn(token, text)
        self.assertEqual(set(self.data["observations"][0]), {
            "sampleId", "policy", "fault", "maxToolCalls", "repeat", "caseSha256", "outcome", "executionStatus",
            "reasonCode", "ticketCount", "targetCorrect", "admitted",
        })

    def test_job_summary_explains_denominators_and_tradeoffs_without_links(self):
        text = self.files["summary.md"].decode("utf-8")
        for token in ("未调用模型", "56/60", "32 个通过", "24 个按预期失败", "4 个因预算中断", "0/2 · —",
                      "盲重试", "服务端去重", "两次调用", "第三次调用", "48 对", "不可比", "不含原始证据"):
            self.assertIn(token, text)
        for condition in ("无故障", "提交前超时", "提交后超时"):
            for limit in (2, 3):
                self.assertIn(f"| {condition} | {limit} |", text)
        self.assertNotIn("0/0", text)
        self.assertNotIn("](", text)

    def test_summary_keeps_policy_columns_when_public_json_keys_are_sorted(self):
        summary = _summary(json.loads(json.dumps(self.data, sort_keys=True)))
        self.assertEqual(summary, self.files["summary.md"])
        self.assertIn("| 提交前超时 | 2 | 2/2 · 0/2 | 0/2 · — | 0/2 · — | 2/2 · 0/2 | 2/2 · 0/2 |",
                      summary.decode("utf-8"))

    def test_rejects_missing_origin_wrong_types_and_report_drift(self):
        for field, value in (("source", "live"), ("modelCalled", 0), ("strategyReportFormatVersion", True),
                             ("planSha256", "0" * 64), ("custom", "private")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                public_files(self.plan, {**self.report, field: value})
        for field in ("modelCalled", "source"):
            with self.subTest(missing=field), self.assertRaises(ValueError):
                public_files(self.plan, {k: v for k, v in self.report.items() if k != field})
        for field in ("pairs", "strata", "observations"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                public_files(self.plan, {**self.report, field: self.report[field][1:]})
        changed = deepcopy(self.report)
        changed["byPolicy"][POLICIES[0]]["coverage"]["value"] = True
        with self.assertRaises(ValueError):
            public_files(self.plan, changed)

    def test_rejects_internally_consistent_results_that_violate_the_fixed_plan(self):
        for key, value in (("admitted", 2), ("path", "private-path"), ("unexpected", "private-data")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                report = deepcopy(self.report)
                report["observations"][0][key] = value
                if key != "unexpected":
                    report = build_report(self.plan, report["observations"])
                public_files(self.plan, report)
        mismatch = next(row for row in self.rows if row["reasonCode"] == "ticket_target_mismatch")
        mismatch["targetCorrect"] = True
        with self.assertRaises(ValueError):
            public_files(self.plan, build_report(self.plan, self.rows))

    def test_requires_fixed_synthetic_plan_even_when_report_agrees(self):
        for key, value in (("source", "live"), ("modelCalled", 0), ("repeats", 1), ("policySha256", "a" * 64)):
            plan = {**self.plan, key: value}
            with self.subTest(key=key), self.assertRaises(ValueError):
                public_files(plan, {**self.report, "planSha256": snapshot_digest(plan)})
        self.plan["samples"][0]["sampleId"] = self.rows[0]["sampleId"] = "private-label"
        with self.assertRaises(ValueError):
            public_files(self.plan, build_report(self.plan, self.rows))
