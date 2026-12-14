"""Exercise scripted policy archives using only disposable synthetic runs."""
from collections import Counter
from copy import deepcopy
import hashlib
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from dsh_eval import runner, strategy_experiment as experiment, strategy_versions as versions
from dsh_eval.environment import snapshot_digest
from dsh_eval.formats import load_json
from dsh_eval.strategy_regression import compare_versions


POLICY = "ticket-reconcile"


def modified_checkout(parent):
    """Run a genuinely different implementation without touching the working checkout."""
    source = parent / "checkout"
    for directory in ("src", "scripts/lib"):
        shutil.copytree(runner.ROOT / directory, source / directory)
    for name in ("package.json", "scripts/case-host.js", "scripts/fixtures/mutation-adapter.js"):
        (source / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(runner.ROOT / name, source / name)
    script = source / "scripts/fixtures/ticket-policy.js"
    script.write_bytes(experiment.POLICY.read_bytes().replace(
        b"switch (scenario)", b'switch ("ticket-blind-retry")'))
    return script


class VersionCaptureTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="versions-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "capture"

    def test_boundaries_and_unique_preallocated_cells(self):
        for repeat in (0, 11, True, 1.0):
            with self.assertRaises(ValueError):
                versions.capture_version(self.root, POLICY, repeat)
        with self.assertRaises(ValueError):
            versions.capture_version(self.root, "ticket-direct")
        self.assertFalse(self.root.exists())
        with patch.object(versions, "run_synthetic_case", side_effect=OSError("runner failed")) as run:
            with self.assertRaisesRegex(ValueError, "Incomplete"):
                versions.capture_version(self.root, POLICY, 10)
        plan = load_json(self.root / "plan.json")
        self.assertEqual(len(plan["inputs"]), 6)
        self.assertTrue(all("expectations" not in row for row in plan["inputs"]))
        self.assertEqual(len(plan["samples"]), 60)
        self.assertEqual(len({item["caseRunId"] for item in plan["samples"]}), 60)
        self.assertEqual([item.kwargs["case_run_id"] for item in run.call_args_list],
                         [item["caseRunId"] for item in plan["samples"]])
        self.assertTrue(all(item.kwargs["scenario"] == POLICY and item.kwargs["batch_id"] == plan["experimentId"]
                            for item in run.call_args_list))
        version = versions.load_version(self.root)
        self.assertEqual([s["captureStatus"] for s in version["samples"]], ["error"] * 60)
        with self.assertRaises(FileExistsError):
            versions.capture_version(self.root, POLICY)
        versions.assert_unchanged(version)

    def test_interruption_preserves_prior_results_without_faking_unstarted_tasks(self):
        attempts = iter(("execute", "error", "interrupt"))

        def run(*args, **kwargs):
            self.assertTrue((self.root / "plan.json").is_file())
            self.assertFalse((self.root / "manifest.json").exists())
            action = next(attempts)
            if action == "error":
                task = self.root / "tasks" / kwargs["case_run_id"]
                task.mkdir()
                (task / "case.json").write_bytes(Path(args[0]).read_bytes())
                trace = task / "traces" / str(uuid4())
                trace.mkdir(parents=True)
                stem = hashlib.sha256(f"synthetic-{task.name}".encode()).hexdigest()
                for status in ("run.json", stem + ".status.json"):
                    (trace / f"{status}.{uuid4()}.tmp").write_bytes(b"partial")
                raise RuntimeError("failed before recording")
            if action == "interrupt":
                raise KeyboardInterrupt
            return runner.run_synthetic_case(*args, **kwargs)

        with patch.object(versions, "run_synthetic_case", side_effect=run), self.assertRaises(KeyboardInterrupt):
            versions.capture_version(self.root, POLICY)
        version = versions.load_version(self.root)
        samples = version["samples"]
        self.assertEqual([row["captureStatus"] for row in samples],
                         ["captured", "error", "interrupted", "not_started", "not_started", "not_started"])
        self.assertIn("evaluation.json", samples[0]["files"])
        self.assertTrue(all(not row["files"] for row in samples[1:]))
        files = version["archiveFiles"]["tasks"][samples[1]["caseRunId"]]["files"]
        self.assertIn("case.json", files)
        self.assertEqual(sum(name.endswith(".tmp") for name in files), 2)

    def test_real_script_exception_leaves_later_conditions_available(self):
        script = modified_checkout(self.root.parent)
        script.write_bytes(experiment.POLICY.read_bytes().replace(
            b"if (!found.isError)", b'if (found.isError) throw new Error("lookup failed"); if (!found.isError)'))
        with patch.object(runner, "SYNTHETIC_ADAPTER", script.with_name("mutation-adapter.js")), \
                patch.object(experiment, "POLICY", script), self.assertRaisesRegex(ValueError, "Incomplete"):
            versions.capture_version(self.root, POLICY)
        version = versions.load_version(self.root)
        self.assertEqual([s["captureStatus"] for s in version["samples"]],
                         ["captured", "captured", "error", "error", "captured", "captured"])
        self.assertTrue(version["samples"][-1]["files"])

    def test_different_script_can_fail_under_the_same_policy_name(self):
        script = modified_checkout(self.root.parent)
        digest = hashlib.sha256(script.read_bytes()).hexdigest()
        self.assertNotEqual(digest, hashlib.sha256(experiment.POLICY.read_bytes()).hexdigest())
        with patch.object(runner, "SYNTHETIC_ADAPTER", script.with_name("mutation-adapter.js")), \
                patch.object(experiment, "POLICY", script), patch.object(experiment, "_expected", return_value=None), \
                patch("dsh_eval.strategy_evidence._operations", side_effect=AssertionError("unexpected prediction")):
            version = versions.capture_version(self.root, POLICY)
        self.assertEqual((self.root / "policy.js.txt").read_bytes(), script.read_bytes())
        self.assertEqual(version["policySha256"], digest)
        self.assertEqual(version["versionSha256"], snapshot_digest({"policy": POLICY, "policySha256": digest}))
        results = [load_json(self.root / "tasks" / s["caseRunId"] / "evaluation.json") for s in version["samples"]]
        self.assertEqual(Counter(row["outcome"] for row in results), {"passed": 2, "failed": 4})
        with patch("subprocess.Popen", side_effect=AssertionError("offline loading must not spawn scripts")):
            self.assertEqual(versions.load_version(self.root), version)

    def test_policy_drift_is_not_published_as_a_single_version(self):
        script = modified_checkout(self.root.parent)

        def change(*args, **kwargs):
            script.write_bytes(script.read_bytes() + b" ")
            raise RuntimeError("runner failed")

        with patch.object(runner, "SYNTHETIC_ADAPTER", script.with_name("mutation-adapter.js")), \
                patch.object(experiment, "POLICY", script), patch.object(versions, "run_synthetic_case", change), \
                self.assertRaisesRegex(ValueError, "Policy changed"):
            versions.capture_version(self.root, POLICY)
        self.assertTrue((self.root / "plan.json").exists())
        self.assertFalse((self.root / "manifest.json").exists())

    def test_adapter_redirect_and_mid_capture_change_are_rejected(self):
        script = modified_checkout(self.root.parent)
        adapter = script.with_name("mutation-adapter.js")
        original = adapter.read_bytes()
        redirected = original.replace(b"./ticket-policy.js", b"./another-policy.js")
        script.rename(script.with_name("another-policy.js"))
        script.write_bytes(experiment.POLICY.read_bytes())

        def switch(*args, **kwargs):
            adapter.write_bytes(redirected)
            raise RuntimeError("runner failed")

        with patch.object(runner, "SYNTHETIC_ADAPTER", adapter), patch.object(experiment, "POLICY", script):
            adapter.write_bytes(redirected)
            with self.assertRaisesRegex(ValueError, "adapter"):
                versions.capture_version(self.root, POLICY)
            self.assertFalse(self.root.exists())
            adapter.write_bytes(original)
            with patch.object(versions, "run_synthetic_case", switch), self.assertRaisesRegex(ValueError, "adapter"):
                versions.capture_version(self.root, POLICY)
            self.assertTrue((self.root / "plan.json").exists())
            self.assertFalse((self.root / "manifest.json").exists())

    def test_two_selected_policies_reuse_one_complete_demo_verification(self):
        experiment.generate_experiment(self.root, repeats=1)
        with self.assertRaisesRegex(ValueError, "Select one policy"):
            versions.load_version(self.root)
        with patch.object(experiment, "verify_experiment", wraps=experiment.verify_experiment) as verify, \
                patch.object(experiment, "run_synthetic_case", side_effect=AssertionError("unexpected rerun")):
            report = compare_versions(self.root, self.root, self.root.with_name("report"),
                                      baseline_policy=POLICY, candidate_policy="ticket-blind-retry")
        verify.assert_called_once()
        self.assertEqual(report["exitCode"], 1, report["errors"])
        self.assertEqual(report["counts"]["regressed"], 2)
        self.assertEqual(report["baseline"]["archiveKind"], "experiment")
        self.assertEqual(report["baseline"]["archiveSha256"], report["candidate"]["archiveSha256"])
        self.assertNotEqual(report["baseline"]["versionSha256"], report["candidate"]["versionSha256"])
        self.assertEqual(report["pairs"][2]["firstDivergence"]["toolIndex"], 2)


class VersionReadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="versions-")
        cls.addClassCleanup(temp.cleanup)
        original = Path(temp.name).resolve() / "original"
        cls.version = versions.capture_version(original, POLICY)
        cls.source = original.rename(original.with_name("moved"))

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="versions-")
        self.addCleanup(temp.cleanup)
        self.root = shutil.copytree(self.source, Path(temp.name).resolve() / "copy")
        self.task = self.root / "tasks" / self.version["samples"][0]["caseRunId"]

    def test_move_recheck_and_budget_refusal(self):
        with patch.object(versions, "run_synthetic_case", side_effect=AssertionError("unexpected rerun")):
            result = versions.load_version(self.root, POLICY)
        self.assertEqual(result, {**self.version, "directory": str(self.root)})
        self.assertTrue(all(row["captureStatus"] == "captured" for row in result["samples"]))
        statuses = [load_json(self.root / "tasks" / row["caseRunId"] / "evidence.json")["execution"]["status"]
                    for row in result["samples"]]
        self.assertEqual(Counter(statuses), {"completed": 5, "budget_exceeded": 1})
        with self.assertRaises(ValueError):
            versions.load_version(self.root, "ticket-claim-success")

    def test_plan_and_manifest_must_cover_the_exact_matrix(self):
        for filename, key in (("plan.json", "samples"), ("manifest.json", "tasks")):
            path = self.root / filename
            original = load_json(path)
            for operation in ("omit", "duplicate", "replace", "reorder"):
                with self.subTest(filename=filename, operation=operation):
                    data = deepcopy(original)
                    rows = data[key]
                    if operation == "omit":
                        rows.pop()
                    if operation == "duplicate":
                        rows[2] = rows[0]
                    if operation == "replace":
                        rows[1]["caseRunId"] = str(uuid4())
                    if operation == "reorder":
                        rows.reverse()
                    path.write_bytes(experiment._json(data))
                    with self.assertRaises(ValueError):
                        versions.load_version(self.root)
            path.write_bytes(experiment._json(original))

    def test_missing_task_and_file_keep_all_cells_and_bind_the_remaining_bytes(self):
        self.task.rename(self.root.parent / "removed")
        second = self.root / "tasks" / self.version["samples"][1]["caseRunId"]
        (second / "evaluation.json").unlink()
        version = versions.load_version(self.root)
        self.assertEqual([row["captureStatus"] for row in version["samples"]], ["missing"] * 2 + ["captured"] * 4)
        self.assertNotEqual(version["archiveSha256"], self.version["archiveSha256"])
        path = second / "runtime.json"
        path.write_bytes(path.read_bytes() + b" ")
        with self.assertRaises(ValueError):
            versions.assert_unchanged(version)
        with self.assertRaises(ValueError):
            versions.load_version(self.root)

    def test_modified_sources_or_neutral_bytes_are_rejected(self):
        for path in (self.root / "policy.js.txt", next((self.root / "inputs").iterdir()),
                     self.task / "evaluation.json", self.task / "adapter.stderr.log"):
            with self.subTest(path=path.name):
                before = path.read_bytes()
                path.write_bytes(before + b" ")
                with self.assertRaises(ValueError):
                    versions.load_version(self.root)
                path.write_bytes(before)

    def test_manifest_cannot_redirect_or_replace_a_task(self):
        path = self.root / "manifest.json"
        manifest = load_json(path)
        files = manifest["tasks"][0]["files"]
        files["../external.txt"] = "0" * 64
        path.write_bytes(experiment._json(manifest))
        with self.assertRaises(ValueError):
            versions.load_version(self.root)
        del files["../external.txt"]
        target = self.task / "synthetic.json"
        target.write_bytes(experiment._json({**load_json(target), "scenario": "ticket-claim-success"}))
        files[target.name] = hashlib.sha256(target.read_bytes()).hexdigest()
        path.write_bytes(experiment._json(manifest))
        with self.assertRaisesRegex(ValueError, "scenario"):
            versions.load_version(self.root)

    def test_extra_directory_and_hard_link_rejected_at_final_check(self):
        version = versions.load_version(self.root)
        extra = self.root / "tasks" / str(uuid4())
        extra.mkdir()
        with self.assertRaises(ValueError):
            versions.assert_unchanged(version)
        extra.rmdir()
        (self.root.parent / "alias").hardlink_to(self.task / "case.json")
        with self.assertRaises(ValueError):
            versions.assert_unchanged(version)

    def test_pending_status_cannot_be_declared_complete(self):
        trace, = (self.task / "traces").iterdir()
        pending = trace / f"run.json.{uuid4()}.tmp"
        pending.write_bytes(b"pending")
        path = self.root / "manifest.json"
        manifest = load_json(path)
        manifest["tasks"][0]["files"][pending.relative_to(self.task).as_posix()] = hashlib.sha256(b"pending").hexdigest()
        path.write_bytes(experiment._json(manifest))
        with self.assertRaises(ValueError):
            versions.load_version(self.root)

    def test_omitted_workspace_is_harmless_but_empty_substitute_recording_is_not(self):
        (self.task / "workspace").rmdir()
        self.assertEqual(versions.load_version(self.root)["samples"][0]["captureStatus"], "captured")
        trace, = (self.task / "traces").iterdir()
        trace.rename(self.root.parent / "removed")
        (self.task / "traces" / str(uuid4())).mkdir()
        with self.assertRaises(ValueError):
            versions.load_version(self.root)
