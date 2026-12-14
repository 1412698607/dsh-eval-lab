"""Compare the two inspectors on real synthetic evidence and isolate each CLI recheck."""
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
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

from dsh_eval import evaluate, inspect_worker, strategy_ci as ci, strategy_drill as drill, strategy_experiment as experiment
from dsh_eval.evaluate import inspect_recording, inspection_session
from dsh_eval.inspect_worker import InspectWorkerError, InspectorWorker
from dsh_eval.strategy_report import build_report
from test_strategy_report import fixture


class InspectionScopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="检查 录制 ")
        cls.addClassCleanup(temp.cleanup)
        cls.base = Path(temp.name).resolve()
        result = subprocess.run(["node", str(evaluate.ROOT / "scripts/demo-eval.js")], cwd=cls.base,
                                capture_output=True, text=True, encoding="utf-8", timeout=30, check=True)
        cls.run_dir = Path(json.loads(result.stdout)["examples"][0]["evidencePath"]).parent
        cls.complete = inspect_recording(cls.run_dir)
        if cls.complete["outcome"] != "complete":
            raise AssertionError("Expected a sealed synthetic recording")

    def score(self):
        return evaluate.evaluate(self.run_dir / "case.json", self.run_dir / "evidence.json")

    def test_one_worker_matches_single_bytes_and_rereads_changed_evidence(self):
        copy = shutil.copytree(self.run_dir, self.base / "复验 副本")
        trace, = copy.glob("*.jsonl")
        original = trace.read_bytes()
        paths = (copy, self.base / "missing", copy)
        trace.write_bytes(original[:-1])
        expected = [inspect_recording(path) for path in paths[:2]]
        trace.write_bytes(original)
        expected.append(inspect_recording(copy))
        self.assertEqual([item["outcome"] for item in expected], ["invalid", "unverified", "complete"])
        with patch.object(evaluate, "datetime") as clock:
            clock.now.return_value = datetime.now(timezone.utc)
            score = self.score()
            with inspection_session() as worker, patch.object(subprocess, "run", side_effect=AssertionError("fallback")):
                trace.write_bytes(original[:-1])
                actual = [inspect_recording(path) for path in paths[:2]]
                trace.write_bytes(original)
                actual.append(inspect_recording(copy))
                self.assertEqual(experiment._json(actual), experiment._json(expected))
                self.assertEqual(experiment._json(self.score()), experiment._json(score))
                self.assertEqual(worker.starts, 1)

    def test_nested_scopes_restore_after_errors_and_single_has_no_worker_dependency(self):
        with patch.object(subprocess, "run", wraps=subprocess.run) as single:
            with inspection_session() as outer:
                with self.assertRaises(ValueError), inspection_session("unknown"):
                    self.fail("unexpected mode")
                with self.assertRaises(KeyboardInterrupt), inspection_session() as inner:
                    self.assertEqual(inspect_recording(self.run_dir), self.complete)
                    raise KeyboardInterrupt
                with patch.dict(sys.modules, {"dsh_eval.inspect_worker": None}), inspection_session("single") as off:
                    self.assertIsNone(off)
                    self.assertEqual(inspect_recording(self.run_dir), self.complete)
                self.assertEqual(inspect_recording(self.run_dir), self.complete)
                self.assertEqual((outer.starts, inner.starts, single.call_count), (1, 1, 1))
            with patch.dict(sys.modules, {"dsh_eval.inspect_worker": None}):
                self.assertEqual(inspect_recording(self.run_dir), self.complete)
            self.assertEqual(single.call_count, 2)
            self.assertEqual(single.call_args.args[0], ["node", str(evaluate.ROOT / "scripts/inspect.js"),
                                                       "--run", str(self.run_dir)])

    def test_worker_failure_does_not_retry_fallback_or_score_and_interrupt_escapes(self):
        with inspection_session() as worker, patch.object(subprocess, "run", side_effect=AssertionError("fallback")):
            with patch.object(worker, "inspect", side_effect=[InspectWorkerError("timeout"), KeyboardInterrupt]) as call:
                result = self.score()
                call.assert_called_once_with(self.run_dir)
                self.assertEqual(result["recording"], {"outcome": "unverified",
                                                        "reasons": ["Cannot inspect recording: timeout"]})
                self.assertEqual((result["outcome"], result["assertions"]["outcome"]), ("unevaluable", "not_run"))
                with self.assertRaises(KeyboardInterrupt):
                    self.score()
            self.assertEqual(self.score()["recording"], self.complete)

    def test_single_rejects_mismatched_process_or_report(self):
        report = self.complete["inspection"]
        session, = report["sessions"]
        for code, changes in [(1, {}), (None, {}), (False, {}), (0, {"exitCode": False}), (0, {"exitCode": 0.0}),
                              (0, {"outcome": "other"}), (0, {"sessions": [{**session, "state": "recording"}]}),
                              (0, {"runDir": str(self.base)}), (0, {"sessions": []}), (0, {"sessions": [None]}),
                              (0, {"reasons": "invalid"}), (0, {"reasons": ["inconsistent"]})]:
            process = subprocess.CompletedProcess([], code, stdout=json.dumps({**report, **changes}))
            with self.subTest(code=code, changes=changes), patch.object(subprocess, "run", return_value=process):
                self.assertEqual(inspect_recording(self.run_dir)["outcome"], "unverified")
        deep = subprocess.CompletedProcess([], 0, stdout="[" * 2000 + "]" * 2000)
        with patch.object(subprocess, "run", return_value=deep):
            self.assertEqual(inspect_recording(self.run_dir)["outcome"], "unverified")

    def test_legacy_and_damaged_manifests_retain_native_outcomes_in_both_modes(self):
        copy = shutil.copytree(self.run_dir, self.base / "清单")
        path = copy / "run.json"
        original = json.loads(path.read_bytes())
        legacy = {k: v for k, v in original.items() if k not in ("runManifestFormatVersion", "state", "sessions")}
        for manifest, outcome in (({**legacy, "formatVersion": 1}, "complete"),
                                  ({**original, "runManifestFormatVersion": {"malformed": True}}, "invalid"),
                                  ({**original, "runManifestFormatVersion": 2}, "unverified")):
            path.write_text(json.dumps(manifest), encoding="utf-8")
            native = subprocess.run(["node", str(evaluate.ROOT / "scripts/inspect.js"), "--run", str(copy)],
                                    capture_output=True, timeout=30)
            for mode in ("single", "worker"):
                with self.subTest(outcome=outcome, mode=mode), inspection_session(mode):
                    result = evaluate.evaluate(copy / "case.json", copy / "evidence.json")
                    self.assertEqual(result["recording"]["inspection"], json.loads(native.stdout))
                    self.assertEqual(result["recording"]["outcome"], outcome)
                    self.assertEqual(result["outcome"], "passed" if outcome == "complete" else "unevaluable")

    def test_inconsistent_success_reports_never_score(self):
        report = self.complete["inspection"]
        session, = report["sessions"]
        manifest = report["runManifest"]
        legacy = {"formatVersion": None, "state": None, "expectedSessionCount": None,
                  "outcome": "unverified", "reasons": ["legacy"]}
        bad = [{k: v for k, v in report.items() if k != "runManifest"}, {**report, "runManifest": legacy}]
        bad += [{**report, "runManifest": {**manifest, **changes}}
                for changes in ({"outcome": "invalid"}, {"expectedSessionCount": True}, {"expectedSessionCount": 0})]
        bad += [{**report, "sessions": [{**session, **changes}]}
                for changes in ({"traceFile": "0" * 64 + ".jsonl"}, {"sha256": None}, {"sha256": "0" * 64},
                                {"writtenCount": True}, {"writtenCount": 1}, {"writtenBytes": 1}, {"firstSeq": False},
                                {"firstSeq": session["firstSeq"] + 1, "lastSeq": session["lastSeq"] + 1},
                                {"gapCount": 1, "gaps": [{}]})]
        for index, value in enumerate(bad):
            for mode in ("single", "worker"):
                with self.subTest(index=index, mode=mode), inspection_session(mode):
                    if mode == "single":
                        process = subprocess.CompletedProcess([], 0, stdout=json.dumps(value))
                        corrupt = patch.object(subprocess, "run", return_value=process)
                    else:
                        corrupt = patch.object(inspect_worker, "parse_json",
                                               side_effect=lambda raw: {**json.loads(raw), "report": value})
                    with corrupt:
                        result = self.score()
                    self.assertEqual(result["recording"]["outcome"], "unverified")
                    self.assertEqual(result["assertions"]["outcome"], "not_run")

    def test_nonzero_start_and_more_than_a_hundred_gaps_before_task(self):
        source = """
import { recordExample } from "./scripts/demo-eval.js";
import { readFile } from "node:fs/promises";
const base = "fixtures/evaluation/read-project";
const events = JSON.parse(await readFile(base + ".events.json", "utf8"));
const prefix = Array.from({length: 104}, (_, i) => ({seq: 2 * i + 1, type: "future/opaque"}));
for (const event of events) event.seq += 208;
console.log(JSON.stringify(await recordExample(base + ".case.json", [...prefix, ...events], process.argv[1])));
"""
        recorded = subprocess.run(["node", "--input-type=module", "-e", source, str(self.base)],
                                  cwd=evaluate.ROOT, capture_output=True, timeout=30, check=True)
        evidence = Path(json.loads(recorded.stdout)["evidencePath"])
        for mode in ("single", "worker"):
            with self.subTest(mode=mode), inspection_session(mode):
                result = evaluate.evaluate(evidence.with_name("case.json"), evidence)
                self.assertEqual(result["outcome"], "passed")
                session, = result["recording"]["inspection"]["sessions"]
                self.assertEqual((session["firstSeq"], session["gapCount"], len(session["gaps"])), (1, 103, 100))
        session["gaps"][0]["after"] = True
        process = subprocess.CompletedProcess([], 0, stdout=json.dumps(result["recording"]["inspection"]))
        with patch.object(subprocess, "run", return_value=process):
            self.assertEqual(evaluate.evaluate(evidence.with_name("case.json"), evidence)["outcome"], "unevaluable")

    def command(self, module, *arguments, code=0):
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            self.assertEqual(module.main(list(map(str, arguments))), code, err.getvalue())
        self.assertIsNone(evaluate._inspector.get())
        return out.getvalue()

    def verify_scope(self, module, directory, result):
        def check(*args):
            self.assertEqual(isinstance(evaluate._inspector.get(), InspectorWorker), reuse)
            self.assertEqual(inspect_recording(self.run_dir), self.complete)
            return result

        target = "checked_files" if module is drill else "verify_experiment"
        with patch.object(drill if module is drill else experiment, target, side_effect=check) as verify:
            reuse = True
            if module is not experiment:
                self.command(module, "--output-dir", directory)
            output = self.command(module, "--verify", directory)
            reuse = False
            self.assertEqual(self.command(module, "--verify", directory, "--inspect-mode", "single"), output)
            self.assertEqual(verify.call_count, 2 if module is experiment else 3)
            verify.side_effect = KeyboardInterrupt
            self.command(module, "--verify", directory, "--inspect-mode", "worker", code=130)

    def test_drill_and_ci_scope_covers_recheck_only(self):
        plan, rows = fixture()
        report = build_report(plan, rows)

        def generate(directory, *, repeats):
            self.assertIsNone(evaluate._inspector.get())
            directory.mkdir()
            (directory / "plan.json").write_bytes(experiment._json(plan))
            return directory, report

        def run_drill(directory):
            self.assertIsNone(evaluate._inspector.get())
            for name in drill.EVIDENCE - {"exits.json"}:
                (directory / name).mkdir()
            return {"unchanged": 0}

        with patch.object(experiment, "generate_experiment", side_effect=generate), \
                patch.object(drill, "run_drill", side_effect=run_drill):
            for module, result in ((ci, report), (drill, {"summary.md": b"summary", "drill.json": b"{}"})):
                publish = module._artifacts

                def artifacts(*args, **kwargs):
                    self.assertIsNone(evaluate._inspector.get())
                    return publish(*args, **kwargs)

                with self.subTest(module=module.__name__), patch.object(module, "_artifacts", side_effect=artifacts):
                    self.verify_scope(module, self.base / module.__name__, result)

    def test_worker_import_and_shutdown_failures_prevent_publication(self):
        output = self.base / "step-output"
        output.write_bytes(b"prior=1\n")
        plan, rows = fixture()
        report = build_report(plan, rows)

        def generate(source, *, repeats):
            source.mkdir()
            return source, report

        def run_drill(directory):
            for name in drill.EVIDENCE - {"exits.json"}:
                (directory / name).mkdir()
            return {"unchanged": 0}

        with patch.object(experiment, "generate_experiment", side_effect=generate), \
                patch.object(drill, "run_drill", side_effect=run_drill), \
                patch.dict(os.environ, {"GITHUB_OUTPUT": str(output)}):
            for failure in ("import", "close"):
                fault = (patch.dict(sys.modules, {"dsh_eval.inspect_worker": None}) if failure == "import" else
                         patch.object(InspectorWorker, "close", side_effect=InspectWorkerError("failed shutdown")))
                with fault, patch.object(experiment, "verify_experiment", return_value=report) as verify:
                    self.command(experiment, "--verify", self.base, code=2)
                    self.assertEqual(verify.call_count, int(failure == "close"))
                    for module, name, result in ((ci, "_recheck", (plan, report)),
                                                 (drill, "checked_files", {"summary.md": b"ok", "drill.json": b"{}"})):
                        directory = self.base / f"{module.__name__}-{failure}"
                        with self.subTest(module=module.__name__, failure=failure), \
                                patch.object(module, name, return_value=result) as recheck, \
                                patch.object(module, "_artifacts") as publish:
                            self.command(module, "--output-dir", directory, "--github-output", code=2)
                            self.assertEqual(recheck.call_count, int(failure == "close"))
                            publish.assert_not_called()
                            self.assertFalse((directory / "artifacts").exists())
                            self.assertEqual(output.read_bytes(), b"prior=1\n")

    def test_experiment_accepts_mode_only_for_offline_verification(self):
        report = {"observations": [], "byPolicy": {}}
        self.verify_scope(experiment, self.base, report)
        with patch.object(experiment, "generate_experiment", return_value=(self.base, report)) as generate, \
                patch.object(experiment, "inspection_session", side_effect=AssertionError("unexpected session")):
            for mode in ("single", "worker"):
                self.command(experiment, "--inspect-mode", mode, code=2)
            generate.assert_not_called()
            self.command(experiment, "--output-dir", self.base)
            generate.assert_called_once()
        for module in (experiment, ci, drill):
            self.command(module, "--verify", self.base, "--inspect-mode", "unknown", code=2)


if __name__ == "__main__":
    unittest.main()
