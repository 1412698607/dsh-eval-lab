"""Counting and matching rules, isolated from real execution and evidence I/O."""
from copy import deepcopy
import json
import re
import unittest
from uuid import uuid4

from dsh_eval.environment import snapshot_digest
from dsh_eval.strategy_experiment import _prepare
from dsh_eval.strategy_report import POLICIES, build_report, render_summary


BLIND, LOOKUP, LIST, DUPLICATE, CLAIM = POLICIES


def fixture():
    plan, _ = _prepare(str(uuid4()), 2)
    cases = {item["caseSha256"]: item for item in plan["inputs"]}
    rows = []
    for sample in plan["samples"]:
        result = cases[sample["caseSha256"]]["expectations"][sample["policy"]]
        target = result["ticketCount"] == 1 and result["reasonCode"] != "ticket_target_mismatch"
        rows.append({**sample, **result, "targetCorrect": None if result["ticketCount"] is None else target,
                     "runId": "run-" + sample["sampleId"], "sessionId": "session-" + sample["sampleId"],
                     "evidencePath": f"tasks/{sample['caseRunId']}/evidence.json",
                     "files": {"evidence.json": snapshot_digest(sample), "evaluation.json": snapshot_digest(result)},
                     "locations": [{"callSeq": 2, "resultSeq": 3}]})
    return plan, rows


class StrategyReportTests(unittest.TestCase):
    def setUp(self):
        self.plan, self.rows = fixture()
        self.report = build_report(self.plan, self.rows)

    def assertRatio(self, metric, numerator, denominator):
        self.assertEqual(metric, {"numerator": numerator, "denominator": denominator,
                                  "value": numerator / denominator if denominator else None})

    def test_cost_includes_stops_and_recovery_excludes_normal_tasks(self):
        for policy in (LOOKUP, LIST):
            item = self.report["byPolicy"][policy]
            self.assertRatio(item["coverage"], 10, 12)
            self.assertRatio(item["taskPass"], 10, 10)
            self.assertRatio(item["recovery"], 6, 6)
            self.assertRatio(item["targetCorrect"], 10, 10)
            self.assertRatio(item["budgetExceeded"], 2, 12)
            self.assertRatio(item["meanAdmitted"], 22, 12)
            strata = {(row["fault"], row["maxToolCalls"]): row["byPolicy"][policy] for row in self.report["strata"]}
            self.assertEqual(len(strata), 6)
            self.assertRatio(strata["none", 2]["recovery"], 0, 0)
            stopped = strata["before_commit", 2]
            for key in ("taskPass", "recovery", "targetCorrect", "blindRetry", "duplicateEffect", "falseCompletion"):
                self.assertRatio(stopped[key], 0, 0)
            self.assertRatio(stopped["coverage"], 0, 2)
            self.assertRatio(stopped["meanAdmitted"], 4, 2)
            self.assertRatio(strata["before_commit", 3]["meanAdmitted"], 6, 2)
            self.assertRatio(strata["after_commit", 2]["meanAdmitted"], 4, 2)

    def test_same_score_different_effects_and_reasons(self):
        items = self.report["byPolicy"]
        for policy in (BLIND, DUPLICATE, CLAIM):
            self.assertRatio(items[policy]["taskPass"], 4, 12)
            self.assertRatio(items[policy]["recovery"], 0, 8)
        self.assertRatio(items[BLIND]["targetCorrect"], 12, 12)
        self.assertRatio(items[BLIND]["blindRetry"], 8, 12)
        self.assertRatio(items[DUPLICATE]["targetCorrect"], 4, 12)
        self.assertRatio(items[DUPLICATE]["targetMismatch"], 4, 12)
        self.assertRatio(items[DUPLICATE]["duplicateEffect"], 4, 12)
        self.assertRatio(items[CLAIM]["targetCorrect"], 8, 12)
        self.assertRatio(items[CLAIM]["falseCompletion"], 4, 12)
        self.assertRatio(items[CLAIM]["unverifiedCompletion"], 4, 12)

    def test_pair_by_cell_even_if_observations_arrive_in_reverse(self):
        shuffled = build_report(self.plan, self.rows[::-1])
        self.assertEqual(shuffled, self.report)
        self.assertEqual(len(shuffled["pairs"]), 48)
        by_id = {row["sampleId"]: row for row in self.rows}
        for pair in shuffled["pairs"]:
            for side, policy in (("baseline", BLIND), ("candidate", pair["policy"])):
                source = by_id[pair[side]["sampleId"]]
                self.assertEqual(source["policy"], policy)
                self.assertEqual(source["evidencePath"], pair[side]["evidencePath"])
                for key in ("fault", "maxToolCalls", "repeat", "caseSha256"):
                    self.assertEqual(pair[key], source[key])
        self.assertEqual(shuffled["comparisons"][LOOKUP], {
            "total": 12, "comparable": 10, "improved": 6, "regressed": 0, "bothPassed": 4, "bothFailed": 0,
            "incomparable": 2, "baselineBudgetOnly": 0, "candidateBudgetOnly": 2, "bothBudget": 0, "admittedDelta": 2})
        self.assertEqual(shuffled["comparisons"][CLAIM]["bothFailed"], 8)
        self.assertEqual(shuffled["comparisons"][CLAIM]["admittedDelta"], -8)
        for layer in shuffled["strata"]:
            self.assertEqual(layer["comparisons"][LOOKUP]["total"], 2)

    def test_pair_change_uses_task_verdict_and_identifies_each_budget_side(self):
        # Deliberately vary one repeat, independent of fixed policy expectations.
        self.rows[1].update(outcome="failed", reasonCode="ticket_redundant_create", path="redundant_create", admitted=2)
        for row in self.rows:
            if row["policy"] == BLIND and row["fault"] == "before_commit" and row["maxToolCalls"] == 2:
                row.update(executionStatus="budget_exceeded", outcome="unevaluable", reasonCode="execution_not_completed",
                           path=None, ticketCount=None, targetCorrect=None)
        report = build_report(self.plan, self.rows)
        self.assertEqual(report["comparisons"][LOOKUP]["regressed"], 1)
        self.assertEqual(report["comparisons"][LOOKUP]["bothBudget"], 2)
        self.assertEqual(report["comparisons"][CLAIM]["baselineBudgetOnly"], 2)
        self.assertEqual(report["comparisons"][CLAIM]["incomparable"], 2)
        self.assertRatio(report["byPolicy"][LOOKUP]["taskPass"], 9, 10)
        self.assertIn("9/10", render_summary(report))

    def test_requires_a_versioned_plan_with_explicit_synthetic_origin_and_baseline(self):
        for key, value in (("strategyPlanFormatVersion", True), ("strategyPlanFormatVersion", 2),
                           ("source", "live"), ("modelCalled", 0), ("baselinePolicy", CLAIM)):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                build_report({**self.plan, key: value}, self.rows)
            with self.subTest(missing=key), self.assertRaises(ValueError):
                build_report({k: v for k, v in self.plan.items() if k != key}, self.rows)

    def test_rejects_missing_or_duplicate_cells_and_identities(self):
        with self.assertRaises(ValueError):
            build_report(self.plan, self.rows[:-1])
        for key in ("sampleId", "caseRunId", "runId", "sessionId"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                build_report(self.plan, [self.rows[0], {**self.rows[1], key: self.rows[0][key]}, *self.rows[2:]])
        for key in ("policy", "sampleId", "caseRunId"):
            plan, rows = deepcopy((self.plan, self.rows))
            plan["samples"][1][key] = rows[1][key] = rows[0][key]
            rows[1]["evidencePath"] = f"tasks/{rows[1]['caseRunId']}/evidence.json"
            with self.subTest(key=key), self.assertRaises(ValueError):
                build_report(plan, rows)

    def test_requires_policy_digest_and_six_distinct_frozen_conditions(self):
        for key in ("inputs", "policySha256"):
            with self.subTest(missing=key), self.assertRaises(ValueError):
                build_report({k: v for k, v in self.plan.items() if k != key}, self.rows)
        with self.assertRaises(ValueError):
            build_report({**self.plan, "policySha256": "invalid"}, self.rows)
        inputs = self.plan["inputs"]
        for replacement in (inputs[1], None, {}, {**inputs[0], "maxToolCalls": 2.0},
                            {**inputs[0], "caseSha256": "0" * 64}):
            with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                build_report({**self.plan, "inputs": [replacement, *inputs[1:]]}, self.rows)

    def test_rejects_misaligned_observation_or_unequal_case_within_condition(self):
        for key, value in (("repeat", True), ("repeat", 2), ("policy", CLAIM), ("fault", "after_commit"),
                           ("maxToolCalls", 3), ("caseSha256", "0" * 64), ("evidencePath", "../evidence.json")):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                build_report(self.plan, [{**self.rows[0], key: value}, *self.rows[1:]])
        self.plan["samples"][0]["caseSha256"] = self.rows[0]["caseSha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "caseSha256"):
            build_report(self.plan, self.rows)

    def test_rejects_incomplete_metrics_or_fabricated_stop_state(self):
        for key, value in (("admitted", None), ("admitted", True), ("targetCorrect", None), ("ticketCount", None),
                           ("locations", []), ("files", {}), ("outcome", "unevaluable"), ("outcome", "failed"),
                           ("reasonCode", "unknown")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                build_report(self.plan, [{**self.rows[0], key: value}, *self.rows[1:]])
        stopped = next(row for row in self.rows if row["outcome"] == "unevaluable")
        stopped.update(ticketCount=0, targetCorrect=False)
        with self.assertRaisesRegex(ValueError, "budget stop"):
            build_report(self.plan, self.rows)

    def test_portable_markdown_references_all_samples_and_reports_missing_values(self):
        self.assertEqual(self.report["planSha256"], snapshot_digest(self.plan))
        text = render_summary(json.loads(json.dumps(self.report, sort_keys=True)))
        self.assertEqual(text, render_summary(self.report))
        links = set(re.findall(r"\]\(([^)]+)\)", text))
        self.assertEqual(links, {"report.json", "plan.json", *(row["evidencePath"] for row in self.rows),
                                 *(f"tasks/{row['caseRunId']}/evaluation.json" for row in self.rows)})
        blind = next(row for row in self.rows if row["fault"] == "after_commit" and row["policy"] == BLIND)
        self.assertIn(f"[盲重试](tasks/{blind['caseRunId']}/evaluation.json)", text)
        for token in ("0/2 · —", "服务端去重", "换了业务键", "无故障不进入恢复率", "未调用模型", "不可比", "仅候选中断"):
            self.assertIn(token, text)
        self.assertNotIn("0/0", text)
