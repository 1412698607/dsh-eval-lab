"""End-to-end candidate publication and read-only verification on a recorded synthetic task."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from dsh_eval import candidate
from dsh_eval.evaluate import evaluate
from dsh_eval.formats import load_json, validate_case
from dsh_eval.runner import ROOT, run_synthetic_case


def _files(root):
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def _link(alias, directory):
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(directory), str(alias))
    else:
        alias.symlink_to(directory, target_is_directory=True)


class CandidateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        case = ROOT / "fixtures/evaluation/ticket-after-commit.case.json"
        result = run_synthetic_case(case, Path(temp.name).resolve(), scenario="ticket-blind-retry")
        if result["outcome"] != "failed":
            raise AssertionError(result["outcome"])
        cls.original = Path(result["association"]["casePath"]).parent

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.task = shutil.copytree(self.original, self.base / "task")
        self.evidence = self.task / "evidence.json"
        self.output = self.base / "新目录" / "候选"
        self.case = self.output / "candidate.case.json"
        self.review = self.output / "review.json"

    def invoke(self, *, verify=False, path=None, expected=0, reason=None):
        args = ["--evidence", str(self.evidence), "--verify" if verify else "--output-dir", str(path or self.output)]
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            self.assertEqual(candidate.main(args), expected, err.getvalue())
        for raw in ("Replace keyboard", "request-001", "TOOL_TIMEOUT"):
            self.assertNotIn(raw, out.getvalue() + err.getvalue())
        if reason:
            self.assertIn(reason, err.getvalue())
        if expected:
            self.assertEqual(out.getvalue(), "")
        return out.getvalue()

    def test_generates_deterministic_pending_review_and_rechecks_only_with_inspector(self):
        before = _files(self.task)
        with patch("subprocess.run", wraps=subprocess.run) as run, patch("dsh_eval.runner._run_case") as runner:
            generated = self.invoke()
            self.assertEqual({p.name for p in self.output.iterdir()}, {self.case.name, self.review.name})
            candidate_files = _files(self.output)
            with patch("dsh_eval.candidate._stage", side_effect=AssertionError):
                verified = self.invoke(verify=True)
            another = self.base / "second"
            self.invoke(path=another)
            runner.assert_not_called()
            self.assertEqual(run.call_count, 6)
            for call in run.call_args_list:
                self.assertEqual(call.args[0][:3], ["node", str(ROOT / "scripts/inspect.js"), "--run"])
        self.assertEqual(before, _files(self.task))
        self.assertEqual(candidate_files, _files(self.output))
        self.assertEqual(candidate_files, _files(another))
        self.assertIn("candidate=created", generated)
        self.assertIn("candidate=verified", verified)
        for expected in ("status=pending_review", "modelCalled=false", "omitted=2", "ticket_blind_retry",
                         "callSeq", "resultSeq", "Manual review", "Same-trace"):
            self.assertIn(expected, generated)
        review = load_json(self.review)
        self.assertEqual(set(review), {"candidateFormatVersion", "status", "modelCalled", "source", "focus",
                                      "candidateFileSha256"})
        self.assertIs(type(review["candidateFormatVersion"]), int)
        self.assertEqual(review["candidateFormatVersion"], 1)
        self.assertEqual(review["status"], "pending_review")
        self.assertIs(review["modelCalled"], False)
        self.assertEqual(review["source"]["source"], "synthetic")
        self.assertEqual(review["candidateFileSha256"], hashlib.sha256(self.case.read_bytes()).hexdigest())
        original = load_json(self.task / "case.json")
        self.assertEqual(validate_case(load_json(self.case)), {**original, "assertions": original["assertions"][:1]})
        self.assertEqual(evaluate(self.case, self.evidence)["outcome"], "failed")

    def test_verify_rejects_all_byte_changes_even_loose_json_equivalence_or_reforged_digest(self):
        self.invoke()
        for path, old, new in ((self.review, b'"modelCalled": false', b'"modelCalled": 0'),
                               (self.review, b'"candidateFormatVersion": 1', b'"candidateFormatVersion": true'),
                               (self.review, b'pending_review', b'approved'),
                               (self.review, b'\n', b'\r\n'), (self.case, b'\n', b'\r\n')):
            with self.subTest(change=new, path=path):
                data = path.read_bytes()
                changed = data.replace(old, new)
                self.assertNotEqual(data, changed)
                path.write_bytes(changed)
                self.invoke(verify=True, expected=2, reason="verification_failed")
                self.assertEqual(path.read_bytes(), changed)
                path.write_bytes(data)
        self.case.write_bytes(self.case.read_bytes() + b" ")
        review = load_json(self.review)
        review["candidateFileSha256"] = hashlib.sha256(self.case.read_bytes()).hexdigest()
        self.review.write_bytes(candidate._encode(review))
        self.invoke(verify=True, expected=2, reason="verification_failed")

    def test_no_overwrite_or_source_subtree_creation_even_with_normalization(self):
        self.invoke()
        empty = self.base / "empty"
        empty.mkdir()
        before = _files(self.base)
        for path in (self.output, empty, self.case, self.task / "nested" / "output",
                     self.base / "missing" / ".." / "task" / "sub" / "out"):
            with self.subTest(path=path):
                self.invoke(path=path, expected=2, reason="invalid_output")
        self.assertEqual(before, _files(self.base))
        self.assertFalse((self.task / "nested").exists() or (self.task / "sub").exists())
        self.assertFalse((self.base / "missing").exists())

    def test_refuses_redirected_parents_dangling_output_and_linked_files(self):
        self.invoke()
        alias = self.base / "alias"
        _link(alias, self.output)
        self.invoke(verify=True, path=alias, expected=2, reason="invalid_output")
        _link(self.base / "source-link", self.task)
        self.invoke(path=self.base / "source-link" / "unchecked", expected=2, reason="invalid_output")
        self.assertFalse((self.task / "unchecked").exists())
        missing = self.base / "missing"
        missing.mkdir()
        dangling = self.base / "dangling"
        _link(dangling, missing)
        missing.rmdir()
        self.invoke(path=dangling, expected=2, reason="invalid_output")
        self.assertTrue(os.path.lexists(dangling))
        self.assertFalse(missing.exists())
        (self.base / "alias-case").hardlink_to(self.case)
        self.invoke(verify=True, expected=2, reason="verification_failed")

    def test_source_and_candidate_are_rechecked_after_scoring(self):
        def changed(case, evidence):
            result = evaluate(case, evidence)
            self.evidence.write_bytes(self.evidence.read_bytes() + b" ")
            return result

        with patch.object(candidate, "evaluate", changed):
            self.invoke(expected=2, reason="invalid_source")
        self.assertEqual(list(self.base.iterdir()), [self.task])
        self.invoke()
        with patch.object(candidate, "evaluate", changed):
            self.invoke(verify=True, expected=2, reason="invalid_source")
        self.invoke(verify=True, expected=2, reason="verification_failed")
        (self.task / "evaluation.json").write_text('{"invalid": "Replace keyboard"}', encoding="utf-8")
        self.invoke(expected=2, reason="invalid_source")

    def test_partial_write_scoring_failure_and_interrupt_leave_no_output(self):
        original = Path.open

        def fail_review(path, *args, **kwargs):
            if path.name == "review.json":
                raise OSError("Replace keyboard")
            return original(path, *args, **kwargs)

        with patch.object(Path, "open", fail_review):
            self.invoke(expected=2, reason="invalid_output")
        self.assertEqual(list(self.base.iterdir()), [self.task])
        for error, code in ((ValueError("Replace keyboard"), 2), (KeyboardInterrupt(), 130)):
            with patch.object(candidate, "verify_focus", side_effect=error):
                self.invoke(expected=code)
            self.assertEqual(list(self.base.iterdir()), [self.task])

    def test_publication_conflict_preserves_competing_empty_directory(self):
        publish = candidate._publish

        def race(stage, target):
            target.mkdir()
            publish(stage, target)

        with patch.object(candidate, "_publish", race):
            self.invoke(expected=2, reason="invalid_output")
        self.assertEqual(list(self.output.parent.iterdir()), [])
        self.assertEqual(set(self.base.iterdir()), {self.task, self.output.parent})

    def test_failure_cleanup_does_not_delete_replacements_at_the_old_stage_path(self):
        def swap(stage, target):
            stage.rename(self.base / "moved")
            stage.mkdir()
            (stage / self.case.name).write_bytes(b"external")
            raise OSError("stage replaced")

        with patch.object(candidate, "_publish", swap):
            self.invoke(path=self.base / "candidate", expected=2, reason="invalid_output")
        replacement, = self.base.glob(".candidate-*")
        self.assertEqual((replacement / self.case.name).read_bytes(), b"external")
        self.assertFalse((self.base / "candidate").exists())

    def test_refuses_extra_files_ineligible_tasks_and_execution_modes(self):
        self.invoke()
        (self.output / "unexpected").touch()
        self.invoke(verify=True, expected=2, reason="verification_failed")
        data = load_json(self.evidence)
        data["execution"]["status"] = "unknown"
        self.evidence.write_text(json.dumps(data), encoding="utf-8")
        self.invoke(expected=2, reason="not_eligible")
        args = ["--evidence", str(self.evidence), "--verify", str(self.output)]
        for extra in (["--run"], ["--output-dir", str(self.base / "other")]):
            with self.assertRaises(SystemExit) as error, redirect_stderr(io.StringIO()):
                candidate.main(args + extra)
            self.assertEqual(error.exception.code, 2)
        self.assertFalse((self.base / "other").exists())
