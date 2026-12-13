"""Check the CI boundary without running another 60 synthetic subprocesses."""
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import UUID

from dsh_eval import strategy_ci as ci
from dsh_eval.strategy_report import build_report
from test_strategy_report import fixture


def snapshot(root):
    return {path.relative_to(root): (path.stat().st_mtime_ns, path.read_bytes() if path.is_file() else None)
            for path in root.rglob("*")}


class StrategyCITests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.base / "ci"
        self.source = self.root / "experiment"
        self.artifacts = self.root / "artifacts"
        self.plan, rows = fixture()
        self.report = build_report(self.plan, rows)
        self.checked = deepcopy(self.report)
        self.enterContext(patch("dsh_eval.runner.run_case", side_effect=AssertionError("live runner")))
        self.enterContext(patch.object(ci.experiment, "run_synthetic_case", side_effect=AssertionError("policy run")))
        self.generate = self.enterContext(patch.object(ci.experiment, "generate_experiment", side_effect=self.make_source))
        self.verify = self.enterContext(patch.object(ci.experiment, "verify_experiment", return_value=self.checked))

    def make_source(self, directory, *, repeats):
        directory.mkdir()
        (directory / "plan.json").write_bytes(ci.experiment._json(self.plan))
        (directory / "report.json").write_bytes(ci.experiment._json(self.report))
        return directory, self.report

    def command(self, code, *args):
        with redirect_stdout(io.StringIO()) as output, redirect_stderr(io.StringIO()) as errors:
            result = ci.main(list(map(str, args)))
        self.assertEqual(result, code, errors.getvalue())
        self.assertNotIn("private evidence", output.getvalue() + errors.getvalue())
        if code:
            self.assertEqual(output.getvalue(), "")
        return errors.getvalue() if code else output.getvalue()

    def readonly(self, code):
        before = snapshot(self.root)
        self.generate.reset_mock()
        self.verify.reset_mock()
        result = self.command(code, "--verify", self.root)
        self.generate.assert_not_called()
        self.assertEqual(snapshot(self.root), before)
        return result

    def test_publishes_only_rebuilt_files_and_rechecks_read_only(self):
        with patch.object(ci, "public_files", wraps=ci.public_files) as render:
            output = self.command(0, "--output-dir", self.root)
            self.assertIs(render.call_args.args[1], self.checked)
        self.generate.assert_called_once_with(self.source, repeats=2)
        self.verify.assert_called_once_with(self.source)
        self.assertIn("modelCalled=false samples=60 passed=32 failed=24 unevaluable=4", output)
        self.assertEqual({p.name for p in self.root.iterdir()}, {"experiment", "artifacts"})
        files = {p.name: p.read_bytes() for p in self.artifacts.iterdir()}
        self.assertEqual(set(files), {"strategy.json", "summary.md", "manifest.json"})
        self.assertEqual(files, ci.public_files(self.plan, self.checked))
        self.assertEqual(ci.read_summary(self.artifacts), files["summary.md"])
        self.readonly(0)
        self.verify.assert_called_once_with(self.source)
        self.verify.side_effect = ValueError("private evidence")
        self.assertIn("source verification failed", self.readonly(2))

    def test_default_uuid_and_rejected_generation_options(self):
        with patch.object(ci, "ROOT", self.base):
            self.command(0)
        output, = (self.base / "runs/strategy-ci").iterdir()
        self.assertEqual(UUID(output.name).version, 4)
        self.generate.reset_mock()
        self.verify.reset_mock()
        for options in (("--verify", output, "--output-dir", self.root), ("--repeats", "1"),
                        ("--output", self.root), ("--model", "live")):
            self.command(2, *options)
        self.generate.assert_not_called()
        self.verify.assert_not_called()
        self.assertFalse(self.root.exists())

    def test_step_output_is_opt_in_and_generation_only(self):
        step = self.base / "github-output"
        step.write_bytes(b"prior=1\n")
        with patch.dict(os.environ, GITHUB_OUTPUT=str(step)):
            self.command(0, "--output-dir", self.root)
            self.readonly(0)
            self.command(2, "--verify", self.root, "--github-output")
            self.assertEqual(step.read_bytes(), b"prior=1\n")
            second = self.base / "second"
            self.command(0, "--output-dir", second, "--github-output")
            digest = hashlib.sha256((second / "artifacts/manifest.json").read_bytes()).hexdigest()
            self.assertEqual(step.read_bytes(), f"prior=1\nmanifest_sha256={digest}\n".encode())

    def test_failed_verification_never_publishes_step_output(self):
        step = self.base / "github-output"
        step.write_bytes(b"")
        self.verify.side_effect = ValueError("private evidence")
        with patch.dict(os.environ, GITHUB_OUTPUT=str(step)):
            self.assertIn("source verification failed", self.command(2, "--output-dir", self.root, "--github-output"))
        self.assertEqual(step.read_bytes(), b"")

    def test_invalid_step_output_rejected_before_generation(self):
        for output in ("", str(self.artifacts / "summary.md")):
            with self.subTest(output=output), patch.dict(os.environ, GITHUB_OUTPUT=output):
                self.command(2, "--output-dir", self.root, "--github-output")
        self.generate.assert_not_called()
        self.assertFalse(self.root.exists())

    def test_existing_directory_and_dangling_link_are_never_used(self):
        self.root.mkdir()
        self.assertIn("invalid output", self.command(2, "--output-dir", self.root))
        self.assertEqual(list(self.root.iterdir()), [])
        link = self.base / "link"
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(self.root), str(link))
        else:
            link.symlink_to(self.root, target_is_directory=True)
        self.root.rmdir()
        for path in (link, link / "nested"):
            self.command(2, "--output-dir", path)
        self.assertTrue(link.is_symlink() or link.is_junction())
        self.assertFalse(self.root.exists())
        self.generate.assert_not_called()

    def test_failed_recheck_or_interrupt_preserves_source_without_publication(self):
        for error, code in ((ValueError("private evidence"), 2), (KeyboardInterrupt(), 130)):
            self.verify.side_effect = error
            root = self.base / str(code)
            self.command(code, "--output-dir", root)
            self.assertEqual(list(root.iterdir()), [root / "experiment"])
            self.assertEqual((root / "experiment/plan.json").read_bytes(), ci.experiment._json(self.plan))

    def test_generation_failure_preserves_partial_source_and_never_verifies(self):
        def fail(directory, *, repeats):
            directory.mkdir()
            (directory / "plan.json").write_bytes(ci.experiment._json(self.plan))
            raise OSError("private evidence")

        self.generate.side_effect = fail
        self.assertIn("generation failed", self.command(2, "--output-dir", self.root))
        self.verify.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [self.source])
        self.assertEqual((self.source / "plan.json").read_bytes(), ci.experiment._json(self.plan))

    def test_plan_change_and_report_drift_rejected_before_render(self):
        def change_plan(source):
            path = source / "plan.json"
            path.write_bytes(path.read_bytes() + b" ")
            return self.checked

        with patch.object(ci, "public_files", side_effect=AssertionError("unexpected export")):
            self.verify.side_effect = change_plan
            self.command(2, "--output-dir", self.root)
            self.verify.side_effect = None
            for name, value in (("strategyReportFormatVersion", True), ("modelCalled", True), ("repeats", 1),
                                ("source", "live"), ("planSha256", "0" * 64)):
                with self.subTest(field=name), patch.dict(self.checked, {name: value}):
                    self.command(2, "--output-dir", self.base / name)
        self.assertFalse(any(self.base.rglob("artifacts")))

    def test_rejects_invalid_manifest_before_publication(self):
        files = ci.public_files(self.plan, self.checked)
        for key, value in (("strategyManifestFormatVersion", True), ("includesRawEvidence", True),
                           ("files", {}), ("policySha256", "0" * 64)):
            manifest = {**json.loads(files["manifest.json"]), key: value}
            bad = {**files, "manifest.json": ci.experiment._json(manifest)}
            with self.subTest(key=key), patch.object(ci, "public_files", return_value=bad):
                self.command(2, "--output-dir", self.base / key)
        self.assertFalse(any(self.base.rglob("artifacts")))

    def test_failed_publication_cleans_staging_and_respects_competing_directory(self):
        publish = ci._publish

        def conflict(staging, target):
            target.mkdir()
            original = target.stat()
            try:
                publish(staging, target)
            finally:
                self.assertTrue(os.path.samestat(original, target.stat()))

        with patch.object(ci, "_publish", side_effect=conflict):
            self.assertIn("artifact publication failed", self.command(2, "--output-dir", self.root))
        self.assertEqual(list(self.artifacts.iterdir()), [])
        self.assertEqual(set(self.root.iterdir()), {self.source, self.artifacts})
        self.readonly(2)

    def test_rejects_modified_missing_linked_and_unlisted_files(self):
        self.command(0, "--output-dir", self.root)
        for name in ("strategy.json", "summary.md", "manifest.json"):
            path = self.artifacts / name
            original = path.read_bytes()
            path.write_bytes(original + b" ")
            self.assertIn("artifact verification failed", self.readonly(2))
            if name != "manifest.json":
                with self.assertRaises(ValueError):
                    ci.read_summary(self.artifacts)
            path.unlink()
            self.readonly(2)
            path.write_bytes(original)
        extra = self.base / "copy"
        extra.hardlink_to(self.artifacts / "summary.md")
        self.readonly(2)
        extra.unlink()
        for folder in (self.root, self.artifacts):
            unexpected = folder / "extra.log"
            unexpected.write_bytes(b"private evidence")
            self.readonly(2)
            unexpected.unlink()
        self.readonly(0)

    def test_matching_new_checksum_does_not_replace_rebuilding_from_evidence(self):
        self.command(0, "--output-dir", self.root)
        summary = self.artifacts / "summary.md"
        changed = summary.read_bytes() + b" "
        summary.write_bytes(changed)
        path = self.artifacts / "manifest.json"
        manifest = json.loads(path.read_bytes())
        manifest["files"]["summary.md"] = {"sha256": hashlib.sha256(changed).hexdigest(), "bytes": len(changed)}
        path.write_bytes(ci.experiment._json(manifest))
        self.assertEqual(ci.read_summary(self.artifacts), changed)
        self.assertIn("artifact verification failed", self.readonly(2))
