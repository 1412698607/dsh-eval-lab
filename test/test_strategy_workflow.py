"""Exercise the strategy publication step without running an experiment or requiring a YAML package."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from textwrap import dedent
import unittest

from dsh_eval.strategy_public import public_files
from dsh_eval.strategy_report import build_report
from test_strategy_report import fixture


ROOT = Path(__file__).resolve().parents[1]
PUBLIC = "runs/ci-strategy/artifacts"


def block(text, key):
    """Extract a single indented mapping or literal block from this workflow."""
    match = re.search(rf"^( *){key}: *\|? *\n((?:\1 +[^\n]*\n|\n)+)", text + "\n", re.M)
    if not match:
        raise AssertionError(f"Missing block {key}")
    return dedent(match[2])


def field(text, key):
    values = re.findall(rf"^ *{key}: *([^#\n]+)", text, re.M)
    if len(values) != 1:
        raise AssertionError(f"Expected one {key}, found {values}")
    return values[0].strip().strip("'\"")


class StrategyWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        workflow = (ROOT / ".github/workflows/deterministic.yml").read_text(encoding="utf-8")
        cls.permissions = block(workflow, "permissions")
        cls.legacy = block(workflow, "deterministic")
        cls.job = block(workflow, "strategy-reliability")
        cls.steps = re.split(r"^- +", block(cls.job, "steps"), flags=re.M)[1:]

    def test_independent_windows_job_and_success_only_publication(self):
        self.assertEqual(self.permissions.strip(), "contents: read")
        self.assertEqual(field(self.job, "runs-on"), "windows-latest")
        self.assertNotRegex(self.job, r"\b(?:needs|permissions|continue-on-error):|secrets\.")
        checkout, node, python, generate, publish, upload = self.steps
        for step, action in ((checkout, "checkout"), (node, "setup-node"), (python, "setup-python")):
            self.assertTrue(field(step, "uses").startswith(f"actions/{action}@"))
        self.assertEqual(field(checkout, "persist-credentials"), "false")
        self.assertEqual(field(node, "package-manager-cache"), "false")
        self.assertEqual(field(node, "node-version"), "24")
        self.assertEqual(field(python, "python-version"), "3.12")
        self.assertEqual(field(generate, "id"), "generate")
        self.assertEqual(field(publish, "STRATEGY_MANIFEST_SHA256"), "${{ steps.generate.outputs.manifest_sha256 }}")
        self.assertEqual(field(generate, "run").split(),
                         "npm.cmd run check:strategy-ci -- --output-dir runs/ci-strategy --github-output".split())
        for step in (publish, upload):
            self.assertEqual(field(step, "if").replace(" ", ""), "${{success()}}")

    def test_separate_upload_allowlists(self):
        self.assertNotIn("ci-strategy", self.legacy)
        self.assertCountEqual(block(self.legacy, "path").splitlines(), [
            f"runs/ci-regression-demo/artifacts/{name}" for name in
            ("no-regression.json", "regression.json", "incomplete.json", "summary.md", "index.json")])
        upload = self.steps[-1]
        self.assertRegex(field(upload, "uses"), r"^actions/upload-artifact@[a-f0-9]{40}$")
        self.assertIn(field(upload, "uses"), self.legacy)
        options = block(upload, "with")
        self.assertEqual(field(options, "name"),
                         "synthetic-strategy-reliability-${{ github.run_id }}-${{ github.run_attempt }}")
        self.assertCountEqual(block(options, "path").splitlines(),
                              [f"{PUBLIC}/{name}" for name in ("strategy.json", "summary.md", "manifest.json")])
        self.assertEqual(field(options, "retention-days"), "7")
        self.assertEqual(field(options, "if-no-files-found"), "error")
        self.assertEqual(field(options, "include-hidden-files"), "false")

    def test_real_summary_step_requires_a_complete_verified_bundle(self):
        publish = self.steps[-2]
        self.assertEqual(field(publish, "shell"), "python")
        self.assertEqual(field(publish, "PYTHONPATH"), "${{ github.workspace }}")
        plan, rows = fixture()
        files = public_files(plan, build_report(plan, rows))
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            script = root / "step.py"
            script.write_text(block(publish, "run"), encoding="utf-8")
            summary = root / "step-summary.md"
            summary.write_bytes(b"prior\n")
            env = dict(os.environ, GITHUB_STEP_SUMMARY=str(summary), PYTHONPATH=str(ROOT))
            env["STRATEGY_MANIFEST_SHA256"] = hashlib.sha256(files["manifest.json"]).hexdigest()
            artifacts = root / PUBLIC
            artifacts.mkdir(parents=True)
            for name, data in files.items():
                (artifacts / name).write_bytes(data)

            def run_step():
                return subprocess.run([sys.executable, script], cwd=root, env=env, capture_output=True, timeout=15)

            for name, data in files.items():
                with self.subTest(missing=name):
                    (artifacts / name).unlink()
                    self.assertNotEqual(run_step().returncode, 0)
                    self.assertEqual(summary.read_bytes(), b"prior\n")
                    (artifacts / name).write_bytes(data)
            for name in ("strategy.json", "summary.md"):
                with self.subTest(tampered=name):
                    (artifacts / name).write_bytes(files[name][:-1] + b" ")
                    self.assertNotEqual(run_step().returncode, 0)
                    self.assertEqual(summary.read_bytes(), b"prior\n")
                    (artifacts / name).write_bytes(files[name])
            for name in ("manifest.json", "summary.md"):
                with self.subTest(replaced=name):
                    manifest = json.loads(files["manifest.json"])
                    if name == "summary.md":
                        changed = b"unverified\n"
                        (artifacts / name).write_bytes(changed)
                        manifest["files"][name] = {"sha256": hashlib.sha256(changed).hexdigest(), "bytes": len(changed)}
                    else:
                        manifest["extra"] = "unverified"
                    (artifacts / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
                    self.assertNotEqual(run_step().returncode, 0)
                    self.assertEqual(summary.read_bytes(), b"prior\n")
                    (artifacts / "manifest.json").write_bytes(files["manifest.json"])
                    (artifacts / name).write_bytes(files[name])
            digest = env["STRATEGY_MANIFEST_SHA256"]
            env["STRATEGY_MANIFEST_SHA256"] = ""
            self.assertNotEqual(run_step().returncode, 0)
            self.assertEqual(summary.read_bytes(), b"prior\n")
            env["STRATEGY_MANIFEST_SHA256"] = digest
            result = run_step()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(summary.read_bytes(), b"prior\n" + files["summary.md"])
