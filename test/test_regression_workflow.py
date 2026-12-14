"""Run the regression demo and its actual Actions summary script on synthetic outputs."""
from contextlib import redirect_stdout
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

from dsh_eval import regression_demo as demo
from dsh_eval.environment import snapshot_digest
from test_strategy_ci import snapshot
from test_strategy_workflow import block, field


OUTPUT = "runs/ci-regression-demo"
NAMES = {"no-regression.json", "regression.json", "incomplete.json", "summary.md", "index.json"}


class RegressionWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        workflow = (demo.ROOT / ".github/workflows/deterministic.yml").read_text(encoding="utf-8")
        cls.job = block(workflow, "deterministic")
        steps = re.split(r"^- +", block(cls.job, "steps"), flags=re.M)[1:]
        cls.generate, _, cls.publish, cls.upload = steps[-4:]

    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root, self.step = self.base / OUTPUT, self.base / "step-output"
        self.step.write_bytes(b"prior=1")
        self.enterContext(patch.dict(os.environ, GITHUB_OUTPUT=str(self.step)))

    def test_only_successful_checks_can_publish_exactly_five_files(self):
        self.assertNotRegex(self.job, r"\b(?:always\(|continue-on-error:)")
        self.assertEqual(field(self.generate, "id"), "generate")
        self.assertEqual(field(self.generate, "run"), f"npm.cmd run demo:regression -- --output-dir {OUTPUT} --github-output")
        package = json.loads((demo.ROOT / "package.json").read_bytes())
        self.assertEqual(package["scripts"]["demo:regression"], "python -m dsh_eval.regression_demo")
        for step in (self.publish, self.upload):
            self.assertEqual(field(step, "if"), "${{ success() }}")
        self.assertEqual(field(self.publish, "shell"), "python")
        self.assertEqual(field(self.publish, "PYTHONPATH"), "${{ github.workspace }}")
        self.assertEqual(field(self.publish, "REGRESSION_BUNDLE_SHA256"), "${{ steps.generate.outputs.bundle_sha256 }}")
        self.assertRegex(field(self.upload, "uses"), r"^actions/upload-artifact@[a-f0-9]{40}$")
        options = block(self.upload, "with")
        self.assertEqual(field(options, "name"), "synthetic-regression-gates-${{ github.run_id }}-${{ github.run_attempt }}")
        self.assertCountEqual(block(options, "path").splitlines(), [f"{OUTPUT}/artifacts/{name}" for name in NAMES])
        self.assertEqual(field(options, "retention-days"), "7")
        self.assertEqual(field(options, "if-no-files-found"), "error")
        self.assertEqual(field(options, "include-hidden-files"), "false")

    def test_invalid_output_never_starts_generation_or_pollutes_the_demo(self):
        alias = self.base / "alias"
        alias.hardlink_to(self.step)
        with patch.object(demo, "generate_regression_demo") as generate:
            for target in ("", " ", self.root / "step", self.root.parent, self.base, alias):
                with self.subTest(target=target), patch.dict(os.environ, GITHUB_OUTPUT=str(target)), redirect_stdout(io.StringIO()):
                    self.assertEqual(demo.main(["--github-output", "--output-dir", str(self.root)]), 2)
            generate.assert_not_called()
        self.assertFalse(self.root.exists())
        self.assertEqual(self.step.read_bytes(), b"prior=1")

    def test_output_requires_one_verification_and_successful_return(self):
        def generate(root, *, on_verified):
            self.assertEqual(root.parent, self.base / "runs/regression-demo")
            self.assertEqual(UUID(root.name).version, 4)
            files = {name: b"data" for name in NAMES}
            if mode != "missing":
                on_verified(files)
            if mode == "failed":
                raise ValueError("private evidence")
            if mode == "duplicate":
                on_verified(files)
            if mode == "linked":
                (self.base / "alias").hardlink_to(self.step)
            return {}

        with patch.object(demo, "ROOT", self.base), patch.object(demo, "generate_regression_demo", generate):
            for mode in ("missing", "duplicate", "failed", "linked"):
                with self.subTest(mode=mode), redirect_stdout(io.StringIO()) as log:
                    self.assertEqual(demo.main(["--github-output"]), 2)
                    self.assertNotIn("private evidence", log.getvalue())
                    self.assertEqual(self.step.read_bytes(), b"prior=1")

    def test_summary_step_checks_every_file_against_the_cli_generation(self):
        args = field(self.generate, "run").split()[4:]
        env = dict(os.environ, PYTHONPATH=str(demo.ROOT))
        generated = subprocess.run([sys.executable, "-m", "dsh_eval.regression_demo", *args], cwd=self.base,
                                   env=env, capture_output=True, timeout=90)
        self.assertEqual(generated.returncode, 0, generated.stderr + generated.stdout)
        artifacts = self.root / "artifacts"
        files = {p.name: p.read_bytes() for p in artifacts.iterdir()}
        self.assertEqual(files.keys(), NAMES)
        digest = snapshot_digest({name: hashlib.sha256(data).hexdigest() for name, data in files.items()})
        self.assertEqual(self.step.read_bytes(), f"prior=1\nbundle_sha256={digest}\n".encode())
        script, summary = self.base / "publish.py", self.base / "step-summary"
        script.write_text(block(self.publish, "run"), encoding="utf-8")
        summary.write_bytes(b"prior")

        def publish(expected=digest, target=summary, *, valid=False):
            environ = dict(env, REGRESSION_BUNDLE_SHA256=expected, GITHUB_STEP_SUMMARY=str(target))
            result = subprocess.run([sys.executable, script], cwd=self.base, env=environ, capture_output=True, timeout=15)
            self.assertEqual(result.returncode == 0, valid, result.stderr)
            self.assertNotIn(b"Traceback", result.stderr)
            self.assertEqual(summary.read_bytes(), b"prior\n" + files["summary.md"] if valid else b"prior")

        before = snapshot(self.root)
        publish("")
        publish("0" * 64)
        publish(target=self.root / "extra")
        publish(target=artifacts / "summary.md")
        self.assertEqual(snapshot(self.root), before)
        for name, data in files.items():
            with self.subTest(name=name):
                path = artifacts / name
                path.write_bytes(data + b" ")
                publish()
                path.unlink()
                publish()
                path.write_bytes(data)
        extra = artifacts / "extra"
        extra.write_bytes(b"unlisted")
        publish()
        extra.unlink()
        link = self.base / "alias"
        link.hardlink_to(artifacts / "index.json")
        publish()
        link.unlink()
        publish(valid=True)
