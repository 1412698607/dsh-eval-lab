"""Check the drill CLI and the actual Actions summary step without rerunning the policies."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import UUID

from dsh_eval import strategy_drill as drill
from dsh_eval.environment import snapshot_digest
from test_strategy_ci import snapshot
from test_strategy_workflow import block, field


OUTPUT = "runs/ci-strategy-drill"
EXITS = {"unchanged": 0, "regression": 1, "equivalent": 0, "incomplete": 2, "improvement": 0}
FILES = {"drill.json": b'{"source":"synthetic"}\n', "summary.md": "# 合成演习\n".encode()}


class StrategyDrillTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.base / OUTPUT
        self.artifacts = self.root / "artifacts"
        self.step = self.base / "step-output"
        self.step.write_bytes(b"prior=1\n")
        self.enterContext(patch.dict(os.environ, GITHUB_OUTPUT=str(self.step)))
        self.run_drill = self.enterContext(patch.object(drill, "run_drill", side_effect=self.make_drill))
        self.check = self.enterContext(patch.object(drill, "checked_files", return_value=FILES))

    def make_drill(self, root):
        self.assertEqual(list(root.iterdir()), [])
        for name in ("baseline", "broken", "equivalent", "restored", "incomplete", "comparisons"):
            (root / name).mkdir()
        return EXITS.copy()

    def command(self, code, *args):
        with redirect_stdout(io.StringIO()) as output, redirect_stderr(io.StringIO()) as errors:
            actual = drill.main(list(map(str, args)))
        self.assertEqual(actual, code, errors.getvalue())
        self.stderr = errors.getvalue()
        self.assertNotIn("private evidence", output.getvalue() + errors.getvalue())
        if code:
            self.assertEqual(output.getvalue(), "")
        return output.getvalue()

    def verify(self, code):
        before = snapshot(self.root)
        self.run_drill.reset_mock()
        self.command(code, "--verify", self.root)
        self.run_drill.assert_not_called()
        self.assertEqual(snapshot(self.root), before)

    def test_publishes_rebuilt_files_and_verifies_read_only(self):
        output = self.command(0, "--output-dir", self.root)
        self.assertIn("modelCalled=false unchanged=0 regression=1 equivalent=0 incomplete=2 improvement=0", output)
        self.run_drill.assert_called_once_with(self.root)
        self.assertEqual(json.loads((self.root / "exits.json").read_bytes()), EXITS)
        self.assertEqual({p.name: p.read_bytes() for p in self.artifacts.iterdir()}, FILES)
        self.verify(0)
        self.assertEqual(self.check.call_count, 2)
        self.check.assert_called_with(self.root, EXITS)
        self.check.return_value = {**FILES, "summary.md": b"other\n"}
        self.verify(2)
        self.assertEqual(self.step.read_bytes(), b"prior=1\n")

    def test_uuid_default_and_invalid_options(self):
        with patch.object(drill, "ROOT", self.base):
            self.command(0)
        directory, = (self.base / "runs/strategy-drill").iterdir()
        self.assertEqual(UUID(directory.name).version, 4)
        self.run_drill.reset_mock()
        for args in (("--output-dir", directory), ("--output-dir", self.root, "--verify", directory),
                     ("--verify", directory, "--github-output"), ("--output", self.root), ("--model", "live")):
            self.command(2, *args)
        for value in ("", "   ", str(self.base), str(self.artifacts / "summary.md")):
            with patch.dict(os.environ, GITHUB_OUTPUT=value):
                self.command(2, "--output-dir", self.root, "--github-output")
        self.run_drill.assert_not_called()
        self.assertFalse(self.root.exists())
        self.assertEqual(self.step.read_bytes(), b"prior=1\n")

    def test_dangling_parent_never_used(self):
        self.root.mkdir(parents=True)
        link = self.base / "link"
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(self.root), str(link))
        else:
            link.symlink_to(self.root, target_is_directory=True)
        self.root.rmdir()
        self.command(2, "--output-dir", link / "nested")
        self.assertFalse(self.root.exists())
        self.run_drill.assert_not_called()

    def test_step_output_requires_a_separate_file_before_generation(self):
        linked = self.base / "alias"
        linked.hardlink_to(self.step)
        invalid = [linked, self.root.parent, self.base / "missing/step"]
        if os.name == "nt":
            invalid += [self.base / "NUL", self.base / "step:stream"]
        for target in invalid:
            with self.subTest(target=target), patch.dict(os.environ, GITHUB_OUTPUT=str(target)):
                self.command(2, "--output-dir", self.root, "--github-output")
        self.run_drill.assert_not_called()
        self.assertFalse(self.root.exists())
        self.assertEqual(self.step.read_bytes(), b"prior=1\n")

    def test_new_and_unterminated_step_output_and_recheck_before_append(self):
        self.step.unlink()
        self.command(0, "--output-dir", self.root, "--github-output")
        record = self.step.read_bytes()
        self.assertRegex(record, rb"^bundle_sha256=[0-9a-f]{64}\n$")
        self.step.write_bytes(b"prior=1")
        self.command(0, "--output-dir", self.base / "another", "--github-output")
        self.assertEqual(self.step.read_bytes(), b"prior=1\n" + record)

        def link_after_generation(root, exits):
            (self.base / "alias").hardlink_to(self.step)
            return FILES

        self.check.side_effect = link_after_generation
        self.command(2, "--output-dir", self.base / "changed", "--github-output")
        self.assertIn("step output failed", self.stderr)
        self.assertEqual(self.step.read_bytes(), b"prior=1\n" + record)

    def test_reports_only_bounded_runner_diagnostics(self):
        error = drill.DrillProcessError("compare", "regression", 1, "stderr")
        self.run_drill.side_effect = error
        self.command(2, "--output-dir", self.root, "--github-output")
        self.assertEqual(self.stderr.strip(), str(error))
        self.assertIn("regression", self.stderr)
        self.assertIn("stderr", self.stderr)
        self.assertIn("1", self.stderr)
        self.assertFalse(self.artifacts.exists())
        self.assertEqual(self.step.read_bytes(), b"prior=1\n")

    def test_preserves_returned_exits_when_checks_fail(self):
        observed = {**EXITS, "incomplete": 1}
        self.run_drill.side_effect = lambda root: {**self.make_drill(root), **observed}
        self.check.side_effect = ValueError("private evidence")
        self.command(2, "--output-dir", self.root, "--github-output")
        self.check.assert_called_once_with(self.root, observed)
        self.assertEqual(json.loads((self.root / "exits.json").read_bytes()), observed)
        self.assertFalse(self.artifacts.exists())
        self.assertEqual(self.step.read_bytes(), b"prior=1\n")

    def test_interruption_or_generation_error_does_not_publish(self):
        for code, error in ((130, KeyboardInterrupt()), (2, OSError("private evidence"))):
            self.run_drill.side_effect = error
            root = self.base / str(code)
            self.command(code, "--output-dir", root, "--github-output")
            self.assertFalse((root / "artifacts").exists())
        self.check.assert_not_called()
        self.assertEqual(self.step.read_bytes(), b"prior=1\n")

    def test_allowlist_checked_before_staging_and_rename_failure_cleaned_up(self):
        self.check.return_value = {**FILES, "../leak": b"private evidence"}
        self.command(2, "--output-dir", self.base / "bad")
        self.assertFalse((self.base / "bad/leak").exists())
        self.assertFalse((self.base / "bad/artifacts").exists())
        self.check.return_value = FILES
        with patch.object(drill, "_publish", side_effect=OSError("private evidence")):
            self.command(2, "--output-dir", self.root, "--github-output")
        self.assertEqual({p.name for p in self.root.iterdir()}, drill.EVIDENCE)
        self.assertEqual(self.step.read_bytes(), b"prior=1\n")

    def test_rejects_unlisted_modified_missing_and_linked_files(self):
        self.command(0, "--output-dir", self.root)
        for directory in (self.root, self.artifacts):
            extra = directory / "extra"
            extra.write_bytes(b"private evidence")
            self.verify(2)
            extra.unlink()
        for path in (self.root / "exits.json", *self.artifacts.iterdir()):
            original = path.read_bytes()
            path.write_bytes(original + b" ")
            self.verify(2)
            path.unlink()
            self.verify(2)
            path.write_bytes(original)
            link = self.base / "link"
            link.hardlink_to(path)
            self.verify(2)
            link.unlink()
        self.verify(0)

    def test_workflow_limits_publication_to_verified_success(self):
        workflow = (drill.ROOT / ".github/workflows/deterministic.yml").read_text(encoding="utf-8")
        self.assertEqual(block(workflow, "permissions").strip(), "contents: read")
        job = block(workflow, "strategy-regression-drill")
        self.assertEqual(field(job, "runs-on"), "windows-latest")
        self.assertNotRegex(job, r"\b(?:needs|permissions|continue-on-error):|secrets\.")
        steps = re.split(r"^- +", block(job, "steps"), flags=re.M)[1:]
        previous = re.split(r"^- +", block(block(workflow, "strategy-reliability"), "steps"), flags=re.M)[1:]
        self.assertEqual(steps[:3], previous[:3])
        generate, publish, upload = steps[3:]
        self.assertEqual(field(generate, "id"), "generate")
        self.assertEqual(field(generate, "shell"), "pwsh")
        package = json.loads((drill.ROOT / "package.json").read_bytes())
        self.assertEqual(package["scripts"]["check:strategy-drill"], "python -m dsh_eval.strategy_drill")
        self.assertEqual(field(generate, "run"),
                         f"npm.cmd run check:strategy-drill -- --output-dir {OUTPUT} --github-output")
        for step in (publish, upload):
            self.assertEqual(field(step, "if"), "${{ success() }}")
        self.assertEqual(field(publish, "DRILL_BUNDLE_SHA256"), "${{ steps.generate.outputs.bundle_sha256 }}")
        self.assertEqual(field(publish, "PYTHONPATH"), "${{ github.workspace }}")
        self.assertEqual(field(publish, "shell"), "python")
        self.assertEqual(field(upload, "uses"), field(previous[-1], "uses"))
        options = block(upload, "with")
        self.assertEqual(field(options, "name"),
                         "synthetic-strategy-drill-${{ github.run_id }}-${{ github.run_attempt }}")
        self.assertCountEqual(block(options, "path").splitlines(), [f"{OUTPUT}/artifacts/{name}" for name in FILES])
        self.assertEqual(field(options, "retention-days"), "7")
        self.assertEqual(field(options, "if-no-files-found"), "error")
        self.assertEqual(field(options, "include-hidden-files"), "false")

    def test_summary_step_rechecks_both_files_against_generation(self):
        self.command(0, "--output-dir", self.root, "--github-output")
        digest = snapshot_digest({name: hashlib.sha256(data).hexdigest() for name, data in FILES.items()})
        self.assertEqual(self.step.read_bytes(), f"prior=1\nbundle_sha256={digest}\n".encode())
        workflow = (drill.ROOT / ".github/workflows/deterministic.yml").read_text(encoding="utf-8")
        script = self.base / "publish.py"
        script.write_text(block(block(workflow, "strategy-regression-drill"), "run"), encoding="utf-8")
        summary = self.base / "summary"
        summary.write_bytes(b"prior\n")

        def publish(expected, target=summary):
            env = dict(os.environ, DRILL_BUNDLE_SHA256=expected, PYTHONPATH=str(drill.ROOT),
                       GITHUB_STEP_SUMMARY=str(target))
            return subprocess.run([sys.executable, script], env=env, cwd=self.base, capture_output=True, timeout=15)

        self.assertNotEqual(publish("").returncode, 0)
        before = snapshot(self.root)
        for target in (*self.artifacts.iterdir(), self.root / "exits.json", self.root / "extra"):
            result = publish(digest, target)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn(b"Traceback", result.stderr)
        self.assertEqual(snapshot(self.root), before)
        for name, data in FILES.items():
            path = self.artifacts / name
            path.write_bytes(data + b" ")
            self.assertNotEqual(publish(digest).returncode, 0)
            path.unlink()
            self.assertNotEqual(publish(digest).returncode, 0)
            path.write_bytes(data)
        self.assertEqual(summary.read_bytes(), b"prior\n")
        result = publish(digest)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(summary.read_bytes(), b"prior\n" + FILES["summary.md"])
