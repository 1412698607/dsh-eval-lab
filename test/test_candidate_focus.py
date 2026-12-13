"""Verify candidate selection and scoring against two real synthetic recordings."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from dsh_eval.candidate_focus import build_focus, verify_focus
from dsh_eval.environment import snapshot_digest
from dsh_eval.evaluate import evaluate
from dsh_eval.runner import ROOT, run_synthetic_case, save_json


FIXTURES = ROOT / "fixtures/evaluation"


class CandidateFocusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(prefix="candidate-focus-")
        cls.addClassCleanup(tmp.cleanup)
        cls.directory = Path(tmp.name).resolve()
        cls.ticket = run_synthetic_case(FIXTURES / "ticket-after-commit.case.json", cls.directory,
                                        scenario="ticket-blind-retry", final_text="Done.")
        cls.files = run_synthetic_case(FIXTURES / "edit-delete.case.json", cls.directory)

    def rescore(self, original, case, name):
        path = self.directory / f"{self._testMethodName}-{name}.json"
        save_json(path, case)
        return evaluate(path, original["association"]["evidencePath"])

    def test_ticket_and_exact_text_keep_expected_values_and_only_sequence_locations(self):
        source = deepcopy(self.ticket)
        candidate, focus = build_focus(source)
        self.assertEqual(candidate, {**source["case"], "assertions": source["case"]["assertions"][:2]})
        self.assertEqual(candidate["assertions"][1]["equals"], "done")
        self.assertEqual(source["assertions"]["results"][1]["actual"], "Done.")
        self.assertEqual(focus, {
            "roots": [
                {"id": "recovery", "type": "ticket_recovery", "reasonCode": "ticket_blind_retry",
                 "locations": [{"callSeq": 2, "resultSeq": 3}, {"callSeq": 4, "resultSeq": 5}, {"answerSeq": 6}]},
                {"id": "answer", "type": "final_text", "reasonCode": "final_text_mismatch",
                 "locations": [{"answerSeq": 6}]},
            ],
            "prerequisiteIds": [], "omittedAssertionIds": ["end"], "blockedAssertionIds": [],
            "caseSha256": snapshot_digest(candidate),
        })
        focused = self.rescore(source, candidate, "focused")
        self.assertIsNone(verify_focus(source, focused, focus))
        candidate["assertions"][0]["key"] = "changed"
        candidate["budget"]["maxToolCalls"] = 0
        self.assertEqual(source, self.ticket)

    def test_shared_transitive_prerequisites_and_blocked_descendants(self):
        case = deepcopy(self.files["case"])
        edit, delete, read, count, _, _, answer, end = case["assertions"]
        read["result"]["textEquals"] = "mode=ready\nowner=评测"  # Exact trailing newline matters.
        read["role"] = "required"
        case["assertions"] = [
            edit, count, delete, read,
            {**read, "id": "blocked", "after": "readback"},
            {**read, "id": "next", "after": "blocked"},
            {**read, "id": "optional-block", "after": "blocked", "role": "diagnostic"},
            {**answer, "role": "diagnostic", "equals": "wrong"},
            {**edit, "id": "order", "after": "delete"}, end,
        ]
        original = self.rescore(self.files, case, "chain")
        candidate, focus = build_focus(original)
        self.assertEqual(candidate["assertions"], [edit, delete, read, case["assertions"][8]])
        self.assertEqual(focus["prerequisiteIds"], ["edit", "delete"])
        self.assertEqual(focus["blockedAssertionIds"], ["blocked", "next"])
        self.assertEqual(focus["omittedAssertionIds"],
                         ["eval_edit-count", "blocked", "next", "optional-block", "answer", "end"])
        self.assertEqual(focus["roots"], [
            {"id": "readback", "type": "tool_result", "reasonCode": "tool_result_mismatch",
             "locations": [{"callSeq": 6, "resultSeq": 7, "afterResultSeq": 5, "answerSeq": 8}]},
            {"id": "order", "type": "tool_result", "reasonCode": "tool_order_mismatch",
             "locations": [{"callSeq": 2, "resultSeq": 3, "afterResultSeq": 5, "answerSeq": 8}]},
        ])
        focused = self.rescore(original, candidate, "focused")
        verify_focus(original, focused, focus)
        focused["assertions"]["results"][0]["evidence"]["resultSeq"] += 1
        with self.assertRaises(ValueError):
            verify_focus(original, focused, focus)

    def test_missing_locations_stay_empty_and_sequence_fields_are_allowlisted(self):
        case = deepcopy(self.files["case"])
        case["assertions"] = [
            {"id": "state", "type": "environment_files", "equals": {}},
            {"id": "count", "type": "tool_call_count", "tool": "eval_list", "min": 1},
            {"id": "end", "type": "turn_end", "reason": {"kind": "other"}},
        ]
        original = self.rescore(self.files, case, "positions")
        candidate, focus = build_focus(original)
        self.assertEqual(candidate, case)
        self.assertEqual([root["locations"] for root in focus["roots"]], [[], [], [{"endSeq": 9}]])
        original["assertions"]["results"][2]["evidence"].update(
            seq=0, callSeq=True, resultSeq="1", answerSeq=-1, privateSeq=99, text="secret")
        self.assertEqual(build_focus(original)[1]["roots"][2]["locations"], [{"seq": 0, "endSeq": 9}])

    def test_diagnostic_failure_alone_is_not_eligible_even_with_forged_aggregate(self):
        case = deepcopy(self.ticket["case"])
        for rule in case["assertions"][:2]:
            rule["role"] = "diagnostic"
        original = self.rescore(self.ticket, case, "diagnostic")
        self.assertEqual(original["outcome"], "passed")
        with self.assertRaises(ValueError):
            build_focus(original)
        original["outcome"] = original["assertions"]["outcome"] = "failed"
        with self.assertRaises(ValueError):
            build_focus(original)

    def test_ineligible_status_or_unavailable_causes_rejected(self):
        for name, change in {
            "overall": lambda row: row.update(outcome="unevaluable"),
            "execution": lambda row: row["execution"].update(status="budget_exceeded"),
            "recording": lambda row: row["recording"].update(outcome="unverified"),
            "assertions": lambda row: row["assertions"].update(outcome="insufficient_evidence"),
            "missing": lambda row: row.pop("assertionDiagnostics"),
            "reason": lambda row: row["assertionDiagnostics"]["results"][0].update(reasonCode="matched"),
            "role": lambda row: row["case"]["assertions"][0].update(role="diagnostic"),
        }.items():
            original = deepcopy(self.ticket)
            change(original)
            with self.subTest(change=name), self.assertRaises(ValueError):
                build_focus(original)

    def test_changed_exact_text_is_rejected_even_if_both_roots_fail_identically(self):
        candidate, focus = build_focus(self.ticket)
        candidate["assertions"][1]["equals"] = "different"
        altered = self.rescore(self.ticket, candidate, "different")
        self.assertEqual(altered["assertions"]["results"], self.ticket["assertions"]["results"][:2])
        with self.assertRaises(ValueError):
            verify_focus(self.ticket, altered, focus)
        with self.assertRaises(ValueError):
            verify_focus(self.ticket, altered, {**focus, "caseSha256": snapshot_digest(candidate)})

    def test_verification_rejects_changed_source_rules_results_and_summary(self):
        candidate, focus = build_focus(self.ticket)
        focused = self.rescore(self.ticket, candidate, "focused")
        for name, change in {
            "identity": lambda row: row.update(caseRunId="other"),
            "outcome": lambda row: row.update(outcome="passed"),
            "session": lambda row: row["association"].update(sessionId="other"),
            "evidence": lambda row: row["association"].update(evidencePath="other"),
            "input": lambda row: row["case"].update(input="other"),
            "match": lambda row: row["case"]["assertions"][1].update(match="confirmation_token"),
            "integer": lambda row: row["assertions"]["results"][0]["actual"].update(ticketCount=True),
            "reason": lambda row: row["assertionDiagnostics"]["results"][0].update(reasonCode="ticket_duplicate_effect"),
        }.items():
            altered = deepcopy(focused)
            change(altered)
            with self.subTest(change=name), self.assertRaises(ValueError):
                verify_focus(self.ticket, altered, focus)
        focus["roots"].pop()
        with self.assertRaises(ValueError):
            verify_focus(self.ticket, focused, focus)
