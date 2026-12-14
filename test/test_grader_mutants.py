import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from dsh_eval import grader_mutants as graders
from dsh_eval.formats import load_json


class MutationTests(unittest.TestCase):
    def test_fixed_catalogue_compiles_one_edit_in_both_checkout_formats(self):
        self.assertEqual([item["id"] for item in graders.MUTANTS], [f"M{i:02d}" for i in range(1, 11)])
        for item in graders.MUTANTS:
            self.assertEqual(set(item), {"id", "module", "name", "description"})
            self.assertIn(item["module"], ("dsh_eval/evaluate.py", "dsh_eval/ticket_recovery.py"))
            original = (graders.ROOT / item["module"]).read_bytes().replace(b"\r\n", b"\n")
            with self.subTest(mutant=item["id"]):
                changed = graders._mutate(item["id"], original)
                self.assertNotEqual(original, changed)
                self.assertEqual(graders._mutate(item["id"], original.replace(b"\n", b"\r\n")),
                                 changed.replace(b"\n", b"\r\n"))

    def test_unknown_mutant_or_malformed_samples_cannot_start_a_worker(self):
        with patch.object(graders, "_execute") as execute:
            for key in ("M11", "../../evaluate.py", {"id": "M01", "patch": "ignored"}):
                self.assertEqual(graders.run_variant(key, [])["error"], "unknown_mutant")
            for samples in ([], [{}], [{"id": "x", "casePath": "case.json", "evidencePath": "relative.json"}]):
                self.assertEqual(graders.run_variant(None, samples)["error"], "invalid_samples")
            execute.assert_not_called()

    def test_missing_ambiguous_partial_or_broken_source_is_invalid_before_launch(self):
        line = b"def check():\n    return actual == expected\n"
        with tempfile.TemporaryDirectory() as folder, patch.object(graders, "ROOT", Path(folder)), \
                patch.object(graders, "_execute") as execute:
            path = Path(folder) / "dsh_eval/evaluate.py"
            path.parent.mkdir()
            sample = {"id": "dummy", "casePath": path, "evidencePath": path}
            for data in (b"pass\n", line * 2, line.rstrip() + b".strip()\n", line + b"return ("):
                with self.subTest(source=data):
                    path.write_bytes(data)
                    result = graders.run_variant("M09", [sample])
                    self.assertEqual((result["status"], result["error"], result["results"]),
                                     ("invalid", "invalid_mutation", {}))
                    self.assertEqual(path.read_bytes(), data)
            execute.assert_not_called()


class VariantWorkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(prefix="dsh-mutant-")
        cls.addClassCleanup(folder.cleanup)
        cls.directory = Path(folder.name).resolve()
        script = """
import { readFile } from 'node:fs/promises';
import { recordExample } from './scripts/demo-eval.js';
const base = 'fixtures/evaluation/read-project';
const events = JSON.parse(await readFile(base + '.events.json', 'utf8'));
console.log((await recordExample(base + '.case.json', events, process.argv[1])).evidencePath);
"""
        process = subprocess.run(["node", "--input-type=module", "-e", script, str(cls.directory)],
                                 cwd=graders.ROOT, capture_output=True, text=True, encoding="utf-8", timeout=30, check=True)
        evidence = Path(process.stdout.strip())
        case = load_json(evidence.parent / "case.json")
        case["assertions"][0]["equals"] = "SYNTHETIC-PROJECT"
        path = cls.directory / "case.json"
        path.write_text(json.dumps(case), encoding="utf-8")
        cls.sample = {"id": "大小写", "casePath": str(path), "evidencePath": str(evidence)}

    def test_real_inspect_separate_processes_and_unchanged_checkout(self):
        source = graders.ROOT / "dsh_eval/evaluate.py"
        original = source.read_bytes()
        with patch.object(subprocess, "Popen", wraps=subprocess.Popen) as start:
            baseline = graders.run_variant(None, [self.sample])
            mutant = graders.run_variant("M09", [self.sample])
            restored = graders.run_variant(None, [self.sample])
        self.assertEqual(baseline, restored)
        self.assertEqual((baseline["status"], mutant["status"]), ("ok", "ok"))
        self.assertEqual(start.call_count, 3)
        directories = set()
        for call in start.call_args_list:
            self.assertTrue({"-I", "-B", "-S"}.issubset(call.args[0]))
            directories.add(call.kwargs["cwd"])
        self.assertEqual(len(directories), 3)
        self.assertTrue(all(not directory.exists() for directory in directories))
        self.assertEqual(source.read_bytes(), original)
        self.assertEqual(mutant["sourceSha256"], hashlib.sha256(original).hexdigest())
        self.assertEqual(mutant["mutatedSha256"], hashlib.sha256(graders._mutate("M09", original)).hexdigest())
        before, after = (item["results"][self.sample["id"]] for item in (baseline, mutant))
        self.assertEqual((before["outcome"], after["outcome"]), ("failed", "passed"))
        self.assertEqual(before["assertions"]["answer"], {"outcome": "failed", "reasonCode": "final_text_mismatch"})
        self.assertEqual(after["assertions"]["answer"], {"outcome": "passed", "reasonCode": "matched"})
        self.assertEqual(before["assertions"]["read-evidence"], after["assertions"]["read-evidence"])

    def test_timeout_reaps_worker_and_discards_partial_results(self):
        from dsh_eval.runner import stop_process_tree

        for denial in (None, ValueError("taskkill unavailable")):
            with self.subTest(denial=denial), patch.object(graders, "VARIANT_TIMEOUT", 0), \
                    patch("dsh_eval.runner.stop_process_tree", wraps=stop_process_tree, side_effect=denial) as stop:
                result = graders.run_variant("M09", [self.sample])
                self.assertEqual((result["status"], result["results"]), ("timeout", {}))
                stop.assert_called_once()
                self.assertIsNotNone(stop.call_args.args[0].poll())

    def test_unconfirmed_tree_cleanup_prevents_a_scored_or_normal_timeout_result(self):
        with patch.object(subprocess, "Popen") as launch, \
                patch("dsh_eval.runner.stop_process_tree", side_effect=ValueError("denied")):
            process = launch.return_value
            process.poll.return_value = None
            process.wait.side_effect = [subprocess.TimeoutExpired("worker", 60),
                                        subprocess.TimeoutExpired("worker", 32), -1]
            result = graders.run_variant("M09", [self.sample])
            process.kill.assert_called_once()
            self.assertEqual((result["status"], result["results"]), ("error", {}))

    def test_failed_stop_marker_still_reaps_and_preserves_interrupt(self):
        for interrupted in (False, True):
            with self.subTest(interrupted=interrupted), patch.object(subprocess, "Popen") as launch, \
                    patch("dsh_eval.runner.stop_process_tree", side_effect=ValueError("denied")), \
                    patch.object(Path, "touch", side_effect=OSError("cannot signal")):
                process = launch.return_value
                process.poll.return_value = None
                process.wait.side_effect = [KeyboardInterrupt if interrupted else subprocess.TimeoutExpired("worker", 60),
                                            subprocess.TimeoutExpired("worker", 32), -1]
                if interrupted:
                    with self.assertRaises(KeyboardInterrupt):
                        graders.run_variant("M09", [self.sample])
                else:
                    self.assertEqual(graders.run_variant("M09", [self.sample])["status"], "error")
                process.kill.assert_called_once()
                self.assertEqual(process.wait.call_count, 3)

    def test_worker_rejects_staged_source_digest_mismatch(self):
        launch = subprocess.Popen

        def corrupt_digest(*args, **kwargs):
            request = kwargs["cwd"] / "request.json"
            data = load_json(request)
            data["sha256"]["dsh_eval/ticket_recovery.py"] = "0" * 64
            request.write_text(json.dumps(data), encoding="utf-8")
            return launch(*args, **kwargs)

        with patch.object(subprocess, "Popen", side_effect=corrupt_digest):
            result = graders.run_variant("M08", [self.sample])
        self.assertEqual((result["status"], result["results"]), ("error", {}))

    def test_non_synthetic_unverified_and_scoring_errors_are_not_differences(self):
        original = load_json(self.sample["evidencePath"])
        path = Path(self.sample["evidencePath"]).with_name("invalid.json")
        bad = {**self.sample, "id": "bad", "evidencePath": str(path)}
        for change in ({"source": "live"}, {"runDir": "./missing"}, {"execution": {"status": "runtime_error"}},
                       {"configuration": {**original["configuration"], "model": "unexpected"}}):
            with self.subTest(change=change):
                path.write_text(json.dumps({**original, **change}), encoding="utf-8")
                result = graders.run_variant("M09", [self.sample, bad])
                self.assertEqual((result["status"], result["results"]), ("error", {}))
