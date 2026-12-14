"""Failure candidates consume stable task inputs and fresh scores, offline."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from dsh_eval.candidate_source import IneligibleFailure, assert_source_unchanged, read_failure
from dsh_eval.evaluate import evaluate
from dsh_eval.formats import load_json
from dsh_eval.runner import ROOT, run_synthetic_case


CASE = ROOT / "fixtures/evaluation/ticket-before-commit.case.json"


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def hashes(root):
    return {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in root.rglob("*") if path.is_file()}


class CandidateSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name).resolve()
        cls.original = run_synthetic_case(CASE, cls.root, scenario="ticket-blind-retry", batch_id="batch")
        if cls.original["outcome"] != "failed":
            raise AssertionError(cls.original["outcome"])
        old = Path(cls.original["association"]["casePath"]).parent
        cls.archive = old.rename(cls.root / "moved")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = shutil.copytree(self.archive, Path(tmp.name).resolve() / "task")
        self.path = self.directory / "evidence.json"
        self.saved = self.directory / "evaluation.json"
        self.runtime = self.directory / "runtime.json"
        self.evidence = load_json(self.path)
        self.run = self.directory / self.evidence["runDir"]

    def test_relocated_failure_has_only_portable_input_hashes_and_keeps_all_bytes(self):
        before = hashes(self.directory)
        result, source = read_failure(self.path)
        self.assertEqual(result["outcome"], "failed")
        self.assertEqual(result["association"]["evidencePath"], str(self.path))
        self.assertFalse(Path(self.original["association"]["evidencePath"]).exists())
        self.assertEqual(result["assertionDiagnostics"], self.original["assertionDiagnostics"])
        files = {name: digest for name, digest in before.items()
                 if name in ("case.json", "evidence.json", "evaluation.json", "runtime.json")
                 or name.startswith("traces/")}
        self.assertEqual(len(files), 7)
        self.assertEqual(source, {**{key: self.evidence[key] for key in
                                      ("caseId", "caseRunId", "batchId", "runId", "sessionId", "source")},
                                  "savedEvaluation": True, "files": files})
        assert_source_unchanged(self.archive / "evidence.json", source)
        self.assertEqual(hashes(self.directory), before)

    def test_absent_evaluation_is_recomputed_and_later_appearance_is_detected(self):
        self.saved.unlink()
        result, source = read_failure(self.path)
        self.assertEqual(result["assertions"], self.original["assertions"])
        self.assertIs(source["savedEvaluation"], False)
        self.assertNotIn("evaluation.json", source["files"])
        self.assertFalse(self.saved.exists())
        save(self.saved, result)
        with self.assertRaisesRegex(ValueError, "changed"):
            assert_source_unchanged(self.path, source)

    def test_saved_conflicts_cannot_be_silently_replaced(self):
        for key, value in (("caseId", "other"), ("caseRunId", "other"), ("batchId", None),
                           ("source", "live"), ("case", {}), ("association", {"runId": "wrong"}),
                           ("assertions", {}), ("assertionDiagnostics", None), ("outcome", "passed"),
                           ("execution", {"status": "completed"}), ("recording", {"outcome": "complete"})):
            with self.subTest(key=key):
                save(self.saved, {**self.original, key: value})
                with self.assertRaisesRegex(ValueError, "evaluation"):
                    read_failure(self.path)
        changed = deepcopy(self.original)
        changed["recording"]["inspection"]["exitCode"] = False  # False == 0 in Python.
        save(self.saved, changed)
        with self.assertRaisesRegex(ValueError, "conflicts"):
            read_failure(self.path)
        save(self.saved, None)
        with self.assertRaisesRegex(ValueError, "evaluation"):
            read_failure(self.path)

    def test_saved_links_must_use_the_same_recording_and_runtime_as_the_evidence(self):
        for key in ("runDir", "evidencePath", "runtimeReport", "inspection"):
            with self.subTest(key=key):
                saved = deepcopy(self.original)
                if key == "inspection":
                    saved["recording"]["inspection"]["runDir"] = str(self.run)
                else:
                    saved["association"][key] = str(self.directory / key)
                save(self.saved, saved)
                with self.assertRaisesRegex(ValueError, "saved evaluation association"):
                    read_failure(self.path)

    def test_external_frozen_input_is_allowed_but_another_tasks_case_is_not(self):
        saved = deepcopy(self.original)
        links = saved["association"]
        other = str(uuid4())
        links["casePath"] = f"/old/inputs/{other}/case.json"
        save(self.saved, saved)
        self.assertEqual(read_failure(self.path)[0]["outcome"], "failed")
        for folder in ("tasks", "batches/batch/cases"):
            with self.subTest(folder=folder):
                links["casePath"] = f"/old/{folder}/{other}/case.json"
                save(self.saved, saved)
                with self.assertRaisesRegex(ValueError, "saved evaluation association"):
                    read_failure(self.path)

    def test_passed_incomplete_and_unconfirmed_tasks_are_rejected(self):
        passed = run_synthetic_case(CASE, self.root, scenario="ticket-reconcile")
        self.assertEqual(passed["outcome"], "passed")
        with self.assertRaisesRegex(IneligibleFailure, "failed assertions"):
            read_failure(passed["association"]["evidencePath"])
        self.saved.unlink()
        for override in ({"execution": {"status": "timed_out"}}, {"runDir": None},
                         {"sessionId": "wrong"}, {"runId": "wrong"}, {"environmentSnapshotSha256": "0" * 64}):
            with self.subTest(override=override):
                save(self.path, {**self.evidence, **override})
                with self.assertRaises(ValueError):
                    read_failure(self.path)
        save(self.path, self.evidence)
        next(self.run.glob("*.status.json")).unlink()
        with self.assertRaisesRegex(IneligibleFailure, "complete recording"):
            read_failure(self.path)

    def test_existing_live_label_is_rechecked_offline_with_synthetic_bytes(self):
        # Branch coverage only. No model or actual live archive is involved.
        runtime = load_json(self.runtime)
        save(self.path, {**self.evidence, "source": "live"})
        self.saved.unlink()
        for marker in ("source", "syntheticOptions", "modelCalled"):
            save(self.runtime, runtime)
            with self.assertRaisesRegex(ValueError, "runtime"):
                read_failure(self.path)
            runtime.pop(marker)
        save(self.runtime, runtime)
        result, source = read_failure(self.path)
        self.assertEqual((result["outcome"], source["source"]), ("failed", "live"))

    def test_stateful_text_failure_needs_bound_snapshot_completion_and_route_without_call_limit(self):
        original = load_json(ROOT / "fixtures/evaluation/edit-delete.case.json")
        case = {**original, "assertions": [item for item in original["assertions"] if item["type"] == "final_text"]}
        self.assertNotIn("maxToolCalls", case["budget"])
        fixture = self.directory / "text-only.json"
        save(fixture, case)
        result = run_synthetic_case(fixture, self.directory, final_text="wrong")
        path = Path(result["association"]["evidencePath"])
        evidence = load_json(path)
        report = path.parent / evidence["runtimeReport"]
        runtime = load_json(report)
        self.assertEqual(read_failure(path)[0]["outcome"], "failed")
        for section, changes in (
            ("supervisor", {"intervention": "tool_budget"}), ("supervisor", {"adapterExitCode": False}),
            ("host", {"exitCode": 9}), ("host", {"forceStopped": True}), ("host", {"requests": []}),
            ("host", {"requests": [{"sessionId": evidence["sessionId"]}]}),
            ("host", {"protocol": {**runtime["host"]["protocol"], "valid": False}}),
        ):
            with self.subTest(changes=changes):
                save(report, {**runtime, section: {**runtime[section], **changes}})
                with self.assertRaisesRegex(ValueError, "runtime"):
                    read_failure(path)
        save(report, runtime)
        evidence.pop("environmentSnapshotSha256")
        save(path, evidence)
        with self.assertRaisesRegex(ValueError, "snapshot"):
            read_failure(path)

    def test_non_stateful_version_two_needs_no_runtime(self):
        self.saved.unlink()
        case = load_json(self.directory / "case.json")
        case.update(budget={"timeoutSeconds": 120}, environment={"files": {}},
                    assertions=[{"id": "answer", "type": "final_text", "equals": "Done"}])
        save(self.directory / "case.json", case)
        for key in ("environmentSnapshotSha256", "runtimeReport"):
            self.evidence.pop(key)
        save(self.path, {**self.evidence, "budgetEnforcement": {"timeoutSeconds": True}})
        result, source = read_failure(self.path)
        self.assertEqual((result["evaluationFormatVersion"], result["outcome"]), (2, "failed"))
        self.assertNotIn("runtime.json", source["files"])

    def test_flat_legacy_recording_needs_no_runtime_or_batch(self):
        flat = self.run
        case = load_json(self.directory / "case.json")
        case.update(caseFormatVersion=1, budget={"timeoutSeconds": 120}, environment={"files": {}},
                    assertions=[{"id": "answer", "type": "final_text", "equals": "Done"}])
        save(flat / "case.json", case)
        for key in ("batchId", "environmentSnapshotSha256", "runtimeReport"):
            self.evidence.pop(key)
        self.evidence.update(runDir=".", evidenceFormatVersion=1, budgetEnforcement={"timeoutSeconds": False})
        save(flat / "evidence.json", self.evidence)
        result, source = read_failure(flat / "evidence.json")
        self.assertEqual(result["assertionDiagnostics"]["results"][0]["reasonCode"], "final_text_mismatch")
        self.assertNotIn("batchId", source)
        self.assertNotIn("runtime.json", source["files"])
        self.assertIn("run.json", source["files"])
        # A historical score can use an independent frozen case and a flat v1 run.
        frozen = self.directory / "frozen.case.json"
        save(frozen, case)
        historical = evaluate(frozen, flat / "evidence.json")
        save(flat / "evaluation.json", historical)
        frozen.unlink()
        fresh, source = read_failure(flat / "evidence.json")
        self.assertIs(source["savedEvaluation"], True)
        self.assertEqual(fresh["outcome"], "failed")
        self.assertEqual(fresh["association"]["casePath"], str(flat / "case.json"))

    def test_untrusted_paths_and_nonfiles_are_rejected_before_evaluation(self):
        with patch("dsh_eval.candidate_source.evaluate") as scorer:
            for override in ({"runDir": "../other"}, {"runtimeReport": "../outside.json"},
                             {"runtimeReport": "home/runtime.json"}, {"runtimeReport": self.evidence["runDir"]},
                             {"runDir": str(self.archive)}, {"runtimeReport": str(self.archive / "runtime.json")},
                             {"runDir": str(self.run)}, {"runtimeReport": str(self.runtime)}):
                with self.subTest(override=override):
                    save(self.path, {**self.evidence, **override})
                    with self.assertRaises(ValueError):
                        read_failure(self.path)
            save(self.path, self.evidence)
            (self.run / "pending.tmp").mkdir()
            with self.assertRaises(ValueError):
                read_failure(self.path)
            (self.run / "pending.tmp").rmdir()
            self.saved.unlink()
            self.saved.mkdir()
            with self.assertRaises(ValueError):
                read_failure(self.path)
            scorer.assert_not_called()

    def test_linked_recording_cannot_escape(self):
        external = self.run.rename(self.directory.parent / "outside")
        if os.name == "nt":
            subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(self.run), str(external)],
                           capture_output=True, check=True)
        else:
            self.run.symlink_to(external, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "links"):
            read_failure(self.path)

    def test_runtime_identity_and_raw_byte_changes(self):
        _, source = read_failure(self.path)
        for name in source["files"]:
            with self.subTest(name=name):
                path = self.directory / name
                data = path.read_bytes()
                path.write_bytes(data + b" ")
                with self.assertRaisesRegex(ValueError, "changed"):
                    assert_source_unchanged(self.path, source)
                path.write_bytes(data)
        runtime = load_json(self.runtime)
        for override in ({"caseRunId": "wrong"}, {"source": "live"}, {"host": {"sessionId": "wrong"}},
                         {"host": {"protocol": {"sessionId": "wrong"}}}, {"host": {"requests": [{"sessionId": "wrong"}]}},
                         {"modelCalled": True}, {"modelCalled": 0}, {"syntheticOptions": {"source": "live"}},
                         {"syntheticOptions": {"modelCalled": True}}, {"host": {"requests": [{"model": "wrong"}]}}):
            with self.subTest(override=override):
                save(self.runtime, {**runtime, **override})
                with self.assertRaisesRegex(ValueError, "runtime"):
                    read_failure(self.path)
        self.runtime.unlink()
        with self.assertRaises(ValueError):
            read_failure(self.path)

    def test_new_recording_member_during_recheck_invalidates_result(self):
        def interrupted(*args):
            result = evaluate(*args)
            (self.run / "pending.tmp").touch()
            return result

        with patch("dsh_eval.candidate_source.evaluate", side_effect=interrupted):
            with self.assertRaisesRegex(ValueError, "changed"):
                read_failure(self.path)
