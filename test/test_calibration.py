"""Integration checks with local synthetic evidence. No external task or human records required."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from dsh_eval import calibration
from dsh_eval.formats import load_json
from dsh_eval.runner import ROOT, run_synthetic_case


def _files(directory):
    return {p.relative_to(directory): p.read_bytes() for p in directory.rglob("*") if p.is_file()}


def _link(alias, target):
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target), str(alias))
    else:
        alias.symlink_to(target, target_is_directory=True)


class CalibrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        case = ROOT / "fixtures/evaluation/ticket-after-commit.case.json"
        cls.originals = []
        for scenario in ("ticket-blind-retry", "ticket-reconcile"):
            result = run_synthetic_case(case, Path(temp.name).resolve(), scenario=scenario)
            cls.originals.append(Path(result["association"]["casePath"]).parent)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.first, self.second = [shutil.copytree(original, self.root / str(i)) / "evidence.json"
                                   for i, original in enumerate(self.originals)]
        self.deck = self.root / "复核" / "cards-deck"
        self.output = self.root / "report"
        self.judgment = self.deck / "judgments/01.json"
        self.card = self.deck / "cards/01.json"
        self.prepare = ("prepare", "--evidence", self.first, "--output-dir", self.deck)
        self.show = ("show", "--deck", self.deck)
        self.judge = ("judge", "--deck", self.deck, "--id", "01", "--label", "passed", "--reason", "单张工单")
        self.report = ("report", "--deck", self.deck, "--output-dir", self.output)

    def invoke(self, *args, expected=0):
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            code = calibration.main(list(map(str, args)))
        self.assertEqual(code, expected, err.getvalue())
        if expected:
            self.assertEqual(out.getvalue(), "")
            for value in (str(self.root), "ticket_blind_retry", "Replace keyboard", "synthetic"):
                self.assertNotIn(value, err.getvalue())
            return
        self.assertEqual(err.getvalue(), "")
        return json.loads(out.getvalue())

    def test_blind_progress_prior_and_partial_report(self):
        before = _files(self.root)
        with patch("dsh_eval.runner._run_case") as runner:
            self.assertEqual(self.invoke(*self.prepare, "--evidence", self.second), {"total": 2, "ids": ["01", "02"]})
            card = self.invoke(*self.show)
            self.assertEqual(card, load_json(self.card))
            self.assertEqual(card["id"], "01")
            self.assertIn("Replace keyboard", card["input"])
            for hidden in ("ticket-after-commit", "ticket_blind_retry", "synthetic", "assertions", "outcome",
                           "evaluation", "source", "failed", "passed", "runId", "caseRunId"):
                self.assertNotIn(hidden, json.dumps(card))
            verdict = self.invoke(*self.judge, "--prior", "--recognized")
            self.assertEqual(verdict, {"id": "01", "saved": "failed", "fresh": "failed",
                                       "judgment": {"label": "passed", "recognized": True, "reason": "单张工单",
                                                    "prior": True}})
            self.assertEqual(load_json(self.judgment)["judgment"], verdict["judgment"])
            self.assertEqual(self.invoke(*self.show)["id"], "02")
            self.assertEqual(self.invoke(*self.show, "--id", "01"), card)
            self.assertEqual(self.invoke(*self.report), {"total": 2, "judged": 1, "pending": 1})
            report = load_json(self.output / "report.json")
            self.assertEqual(report["pendingIds"], ["02"])
            self.assertEqual([r["id"] for r in report["samples"]], ["01"])
            self.assertEqual(report["fresh"]["overall"]["humanPassedProgramFailed"]["numerator"], 1)
            self.assertIn("单张工单", (self.output / "report.md").read_text(encoding="utf-8"))
            self.assertNotIn(load_json(self.second)["caseRunId"], json.dumps(report))
            verdict = self.invoke("judge", "--deck", self.deck, "--id", "02", "--label", "unevaluable",
                                  "--reason", "缺少判断依据")
            self.assertEqual(verdict["fresh"], "passed")
            self.assertIs(verdict["judgment"]["prior"], False)
            self.assertIs(verdict["judgment"]["recognized"], False)
            self.assertEqual(self.invoke(*self.show)["pending"], 0)
            runner.assert_not_called()
        self.assertEqual(before, {key: (self.root / key).read_bytes() for key in before})

    def test_index_preserves_ids_and_freezes_sources_without_needing_original_index(self):
        evidence = load_json(self.first)
        index = self.root / "index.json"
        files = {f"0/{path.as_posix()}": hashlib.sha256(data).hexdigest()
                 for path, data in _files(self.first.parent).items()
                 if path.as_posix() in ("case.json", "evidence.json", "evaluation.json", evidence["runtimeReport"])
                 or path.name.endswith((".jsonl", ".status.json")) and path.parent == Path(evidence["runDir"])}
        args = ("prepare", "--index", index, "--root", self.root, "--output-dir", self.deck)
        for key in ("../01", "1", "１２", "07"):
            index.write_text(json.dumps([{"id": key, "caseRunId": evidence["caseRunId"], "source": "synthetic",
                                          "sourceFiles": files}]), encoding="utf-8")
            if key != "07":
                self.invoke(*args, expected=2)
                self.assertFalse(self.deck.exists())
        self.assertEqual(self.invoke(*args)["ids"], ["07"])
        index.unlink()
        self.assertEqual(self.invoke(*self.show)["id"], "07")

    def test_unjudged_report_withholds_source_and_rejects_candidates(self):
        self.invoke(*self.prepare)
        self.invoke(*self.report, "--candidate", "01", self.first, expected=2)
        self.assertFalse(self.output.exists())
        self.assertEqual(self.invoke(*self.report)["judged"], 0)
        report = load_json(self.output / "report.json")
        self.assertEqual(report["fresh"]["bySource"], {})
        self.assertNotIn("synthetic", json.dumps(report))
        self.assertEqual(report["samples"], [])

    def test_only_changed_assertions_on_a_judged_task(self):
        self.invoke(*self.prepare)
        self.invoke(*self.judge)
        candidate = self.root / "new.case.json"
        case = load_json(self.first.with_name("case.json"))
        args = ("--candidate", "01", candidate)
        changed = {**case, "assertions": case["assertions"][1:]}
        candidate.write_text(json.dumps({**changed, "input": "different"}), encoding="utf-8")
        self.invoke(*self.report, *args, expected=2)
        candidate.write_text(json.dumps(changed), encoding="utf-8")
        self.invoke(*self.report, *args, *args, expected=2)
        self.invoke(*self.report, "--candidate", "01", self.first.with_name("case.json"), expected=2)
        self.invoke(*self.report)
        self.assertEqual(load_json(self.output / "report.json")["ruleChanges"], [])
        self.output = self.root / "with-change"
        self.invoke("report", "--deck", self.deck, "--output-dir", self.output, *args)
        change, = load_json(self.output / "report.json")["ruleChanges"]
        self.assertEqual((change["before"], change["after"], change["agreement"]), ("failed", "passed", "toward"))

    def test_rejects_duplicates_invalid_id_and_blank_reason(self):
        self.invoke(*self.prepare, "--evidence", self.first, expected=2)
        self.assertFalse(self.deck.exists())
        self.invoke(*self.prepare)
        self.invoke(*self.show, "--id", "../../01", expected=2)
        self.invoke(*self.judge[:-1], " \t", expected=2)
        self.invoke(*self.judge, "--label", "failed", expected=2)
        self.invoke(*self.judge, "--id", "02", expected=2)
        self.assertFalse(self.judgment.exists())
        self.invoke(*self.judge)
        before = _files(self.root)
        self.invoke(*self.judge, expected=2)
        self.invoke(*self.prepare, expected=2)
        self.assertEqual(before, _files(self.root))

    def test_competing_judges_cannot_overwrite_or_remove_each_others_records(self):
        self.invoke(*self.prepare)
        command = [sys.executable, "-m", "dsh_eval.calibration", *self.judge[:-1]]
        with subprocess.Popen([*command, "first"], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as a, \
                subprocess.Popen([*command, "second"], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as b:
            results = [proc.communicate(timeout=30) for proc in (a, b)]
            codes = [a.returncode, b.returncode]
        self.assertCountEqual(codes, [0, 2])
        winner = codes.index(0)
        self.assertEqual(results[1 - winner][0], b"")
        self.assertEqual(json.loads(results[winner][0])["judgment"]["reason"], ("first", "second")[winner])
        self.invoke(*self.report)
        self.assertEqual(load_json(self.output / "report.json")["samples"][0]["judgment"]["reason"],
                         ("first", "second")[winner])

    def test_changed_candidate_during_report_prevents_publication(self):
        self.invoke(*self.prepare)
        self.invoke(*self.judge)
        candidate = self.root / "candidate.json"
        shutil.copyfile(self.first.with_name("case.json"), candidate)
        original = calibration.render_report

        def change_candidate(report):
            candidate.write_bytes(candidate.read_bytes() + b" ")
            return original(report)

        before = set(self.root.iterdir())
        with patch.object(calibration, "render_report", side_effect=change_candidate):
            self.invoke(*self.report, "--candidate", "01", candidate, expected=2)
        self.assertEqual(before, set(self.root.iterdir()))

    def test_rejects_mutations_of_card_task_judgment_inventory_and_manifest(self):
        self.invoke(*self.prepare)
        self.invoke(*self.judge)
        for path in (self.card, self.first.with_name("evaluation.json"), self.judgment,
                     self.judgment.with_suffix(".sha256"), self.deck / "manifest.json"):
            with self.subTest(name=path.name):
                data = path.read_bytes()
                path.write_bytes(data + b" ")
                self.invoke(*self.report, expected=2)
                path.unlink()
                self.invoke(*self.show, expected=2)
                path.write_bytes(data)
        (self.deck / "judgments/02.json").write_bytes(b"{}")
        self.invoke(*self.report, expected=2)
        self.assertFalse(self.output.exists())

    def test_output_protection_for_deck_sources_and_existing_report(self):
        self.invoke(*self.prepare[:-1], self.first.parent / "deck", expected=2)
        self.invoke(*self.prepare)
        self.invoke(*self.report)
        before = _files(self.root)
        for path in (self.output, self.deck / "export", self.first.parent / "nested" / "report"):
            self.invoke(*self.report[:-1], path, expected=2)
        self.assertEqual(before, _files(self.root))
        self.assertFalse((self.first.parent / "nested").exists())

    def test_junctions_hardlinks_and_moved_deck_are_rejected(self):
        self.invoke(*self.prepare)
        alias = self.root / "alias"
        _link(alias, self.first.parent)
        self.invoke(*self.report[:-1], alias / "out", expected=2)
        self.assertFalse((self.first.parent / "out").exists())
        moved = self.root / "moved"
        self.card.parent.rename(moved)
        _link(self.card.parent, moved)
        self.invoke(*self.judge, expected=2)
        if os.name == "nt":
            self.card.parent.rmdir()
        else:
            self.card.parent.unlink()
        moved.rename(self.card.parent)
        copy = self.root / "copy"
        os.link(self.card, copy)
        self.invoke(*self.show, expected=2)
        copy.unlink()
        inside = self.first.parent / "deck"
        self.deck.rename(inside)
        self.invoke("judge", "--deck", inside, *self.judge[3:], expected=2)
        self.assertFalse((inside / "judgments/01.json").exists())

    def test_interrupted_publication_and_interrupted_judgment_reveal_nothing(self):
        with patch.object(calibration, "_publish", side_effect=KeyboardInterrupt):
            self.invoke(*self.prepare, expected=130)
        self.assertFalse(self.deck.parent.exists())
        self.invoke(*self.prepare)
        initial = _files(self.root)
        original = calibration._load
        with patch.object(calibration, "_load", side_effect=[original(self.deck), KeyboardInterrupt]):
            self.invoke(*self.judge, expected=130)
        self.assertEqual(initial, _files(self.root))
        self.invoke(*self.judge)
