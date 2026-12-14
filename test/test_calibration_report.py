import copy
import json
import unittest

from dsh_eval.calibration_report import build_report, render_report
from dsh_eval.environment import snapshot_digest
from dsh_eval.evaluate import check_assertions


def evaluation(outcome, key, source="live"):
    rule = {"id": "private-rule", "type": "final_text", "equals": "done"}
    result = {"id": rule["id"], "type": rule["type"],
              "outcome": "not_run" if outcome == "unevaluable" else outcome}
    code = {"passed": "matched", "failed": "final_text_mismatch", "unevaluable": "execution_not_completed"}
    return {"caseRunId": f"private-run-{key}", "source": source,
            "case": {"assertions": [rule], "input": "private-input"}, "outcome": outcome,
            "assertions": {"results": [{**result, "actual": "private-output", "evidence": {"answerSeq": 11}}]},
            "assertionDiagnostics": {"assertionDiagnosticsFormatVersion": 1,
                                     "results": [{**result, "reasonCode": code[outcome]}]}}


def reviewed(key, human, fresh, *, saved=None, source="live", recognized=False):
    return {"id": key, "source": source, "caseRunId": f"private-run-{key}",
            "judgment": {"label": human, "reason": "已核对事件", "recognized": recognized},
            "saved": evaluation(saved or fresh, key, source), "fresh": evaluation(fresh, key, source)}


class CalibrationReportTests(unittest.TestCase):
    def test_empty_has_no_rates(self):
        report = build_report([])
        self.assertEqual(report["calibrationReportFormatVersion"], 1)
        self.assertIs(report["modelCalled"], False)
        self.assertEqual([report[name] for name in ("total", "judged", "pending")], [0, 0, 0])
        for side in ("saved", "fresh"):
            overall = report[side]["overall"]
            self.assertEqual([list(row.values()) for row in overall["matrix"].values()], [[0, 0, 0]] * 3)
            self.assertIsNone(overall["humanFailedProgramPassed"]["value"])
            self.assertIsNone(overall["humanPassedProgramFailed"]["value"])
        markdown = render_report(report)
        self.assertIn("—（无分母）", markdown)
        self.assertNotIn("0/0", markdown)
        self.assertIn("分歧比例不代表总体", markdown)
        self.assertIn("未经仲裁不能称误判或准确率", markdown)

    def test_pending_only_contributes_id_and_counts(self):
        judged = reviewed("01", "passed", "passed")
        pending = reviewed("02", "failed", "failed", saved="unevaluable", source="synthetic")
        pending.update(judgment=None, candidate=evaluation("passed", "02"))
        actual = build_report([judged, pending])
        self.assertEqual(actual, build_report([judged, {"id": "02", "judgment": None}]))
        self.assertEqual([actual[name] for name in ("total", "judged", "pending")], [2, 1, 1])
        self.assertEqual(actual["pendingIds"], ["02"])
        self.assertNotIn("synthetic", json.dumps(actual))
        self.assertNotIn("合成来源", render_report(actual))
        self.assertNotIn("private-", json.dumps(actual) + render_report(actual))
        unreviewed = build_report([pending])
        self.assertEqual(unreviewed["fresh"], build_report([])["fresh"])
        self.assertIn("暂无已判样本", render_report(unreviewed))

    def test_denominators_and_unevaluable_strata(self):
        rows = [reviewed("01", "failed", "failed", saved="passed", recognized=True),
                reviewed("02", "failed", "passed", saved="failed", source="synthetic"),
                reviewed("03", "passed", "failed", saved="passed"),
                reviewed("04", "failed", "unevaluable"),
                reviewed("05", "unevaluable", "passed"),
                reviewed("06", "unevaluable", "unevaluable")]
        report = build_report(rows)
        overall = report["fresh"]["overall"]
        self.assertEqual(overall["comparable"], 3)
        self.assertEqual(overall["humanFailedProgramPassed"], {"numerator": 1, "denominator": 2, "value": 0.5})
        self.assertEqual(overall["humanPassedProgramFailed"], {"numerator": 1, "denominator": 1, "value": 1})
        self.assertEqual(overall["unevaluable"], {"humanOnly": 1, "programOnly": 1, "both": 1})
        self.assertEqual(overall["matrix"]["failed"], {"passed": 1, "failed": 1, "unevaluable": 1})
        self.assertEqual(report["saved"]["overall"]["humanPassedProgramFailed"]["value"], 0)
        self.assertEqual(report["saved"]["byRecognized"]["true"]["humanFailedProgramPassed"]["value"], 1)
        self.assertEqual(report["fresh"]["byRecognized"]["false"]["count"], 5)
        self.assertEqual(report["fresh"]["bySource"]["synthetic"]["matrix"]["failed"]["passed"], 1)
        self.assertIsNone(report["fresh"]["bySource"]["synthetic"]["humanPassedProgramFailed"]["value"])
        self.assertEqual(report["samples"][3]["diagnostics"]["globalGates"][0]["reasonCode"],
                         "execution_not_completed")
        self.assertIn("1/2（50.0%）", render_report(report))

    def test_legacy_metadata_and_inert_prior_judgment(self):
        row = reviewed("01", "failed", "failed")
        for side in ("saved", "fresh"):
            del row[side]["assertionDiagnostics"]
        reason = "理由\n# heading\r\n```\n<img src=x>\u2028![link](external)"
        row["judgment"].update(reason=reason, prior=True, extra="private-extra")
        report = build_report([row, reviewed("02", "passed", "passed")])
        diagnostics = report["samples"][0]["diagnostics"]
        self.assertEqual(diagnostics["rootIssues"], [])
        self.assertEqual(diagnostics["reasonCode"], "missing_metadata")
        self.assertEqual(diagnostics["unclassified"][0]["locations"], [{"answerSeq": 11}])
        self.assertNotIn("private-", json.dumps(report))
        markdown = render_report(report)
        self.assertIn("既有判读转录", markdown)
        self.assertIn("本轮录入", markdown)
        self.assertIn("未标记认出不保证独立盲评", markdown)
        self.assertIn("保存结果的断言诊断不可用", markdown)
        self.assertNotIn("<img", markdown)
        self.assertEqual(json.loads(next(line for line in markdown.splitlines() if "heading" in line)), reason)

    def test_root_and_blocked_events_are_distinct(self):
        row = reviewed("01", "failed", "failed")
        tool = {"type": "tool_result", "tool": "private-tool", "arguments": {}, "result": {"isError": False}}
        rules = [{**tool, "id": "private-first", "result": {"isError": True}},
                 {**tool, "id": "private-second", "after": "private-first"},
                 {"id": "private-last", "type": "final_text", "equals": "done", "role": "diagnostic"}]
        message = {"content": [{"type": "text", "text": "private-text"}], "isError": False}
        view = {"calls": {"private-call": ({"seq": 2, "data": {"name": "private-tool"}}, {})},
                "results": {"private-call": {"seq": 3, "data": {"message": message}}},
                "final": {"seq": 4, "data": {"message": message}}}
        fresh = row["fresh"]
        fresh["case"]["assertions"] = rules
        metadata = fresh["assertionDiagnostics"]["results"] = []
        fresh["assertions"]["results"] = check_assertions(rules, view, diagnostics=metadata)
        report = build_report([row])
        diagnostics = report["samples"][0]["diagnostics"]
        self.assertEqual([(item["position"], item["role"], item["reasonCode"]) for item in diagnostics["rootIssues"]],
                         [(1, "required", "tool_result_mismatch"), (3, "diagnostic", "final_text_mismatch")])
        blocked, = diagnostics["blockedAssertions"]
        self.assertEqual(blocked["blockedBy"], [1])
        self.assertEqual(blocked["locations"], [])
        self.assertEqual(blocked["observedLocations"], [{"callSeq": 2, "resultSeq": 3, "answerSeq": 4}])
        self.assertNotIn("private-", json.dumps(report) + render_report(report))
        self.assertIn("受阻于规则 1", render_report(report))

    def test_candidate_effects_are_separate_from_original_statistics(self):
        rows = [reviewed("01", "passed", "failed", saved="passed"), reviewed("02", "failed", "failed"),
                reviewed("03", "failed", "passed"), reviewed("04", "passed", "passed"),
                reviewed("05", "unevaluable", "failed"), reviewed("06", "failed", "unevaluable")]
        baseline = build_report(rows)
        for row in rows:
            row["candidate"] = evaluation("passed", row["id"])
            row["candidate"]["case"]["assertions"][0]["match"] = "confirmation_token"
        original = copy.deepcopy(rows)
        report = build_report(rows)
        self.assertEqual(rows, original)
        changes = report["ruleChanges"]
        self.assertEqual({**report, "ruleChanges": []}, baseline)
        self.assertEqual([item["agreement"] for item in changes],
                         ["toward", "away", "stillDisagree", "stillAgree", "incomparable", "incomparable"])
        self.assertEqual(changes[0]["before"], "failed")
        self.assertEqual(changes[0]["afterAssertionsSha256"], snapshot_digest(rows[0]["candidate"]["case"]["assertions"]))
        self.assertNotEqual(changes[0]["beforeAssertionsSha256"], changes[0]["afterAssertionsSha256"])
        self.assertEqual(changes[0]["rules"], [{"beforePosition": 1, "afterPosition": 1, "changedFields": ["match"]}])
        self.assertIn("仍有分歧", render_report(report))
        self.assertNotIn("private-", json.dumps(report))

    def test_duplicate_or_invalid_judgment_cannot_be_counted(self):
        row = reviewed("01", "passed", "passed")
        with self.assertRaises(ValueError):
            build_report([row, row])
        for invalid in ({"reason": "  "}, {"recognized": 1}, {"label": "unsure"}, {"prior": "false"}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                build_report([{**row, "judgment": {**row["judgment"], **invalid}}])

    def test_rule_edits_do_not_expose_assertion_ids_or_values(self):
        row = reviewed("01", "passed", "passed")
        row["candidate"] = evaluation("passed", "01")
        for side, order in (("fresh", "abc"), ("saved", "abc"), ("candidate", "bad")):
            result = row[side]
            rules = result["case"]["assertions"] = [
                {"id": f"private-{letter}", "type": "final_text", "equals": "private-value"}
                for letter in order]
            result["assertions"]["results"] = [
                {"id": rule["id"], "type": rule["type"], "outcome": "passed"} for rule in rules]
            del result["assertionDiagnostics"]
        report = build_report([row])
        changed = report["ruleChanges"][0]["rules"]
        self.assertEqual([(item["beforePosition"], item["afterPosition"], item["changedFields"]) for item in changed],
                         [(1, 2, []), (2, 1, []), (3, None, ["equals", "type"]), (None, 3, ["equals", "type"])])
        self.assertNotIn("private-", json.dumps(report) + render_report(report))

    def test_relabelled_task_and_mixed_identities_rejected(self):
        row = reviewed("01", "passed", "passed")
        with self.assertRaises(ValueError):
            build_report([row, {**row, "id": "02"}])
        for side in ("saved", "fresh", "candidate"):
            for evaluation_row in (evaluation("passed", "02"), evaluation("passed", "01", "synthetic")):
                with self.subTest(side=side), self.assertRaises(ValueError):
                    build_report([{**row, side: evaluation_row}])
