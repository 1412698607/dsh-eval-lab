"""Check local strategy demo selection and startup without launching any synthetic tasks."""
from contextlib import redirect_stderr, redirect_stdout
import io
from itertools import product
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from dsh_eval import strategy_showcase as showcase
from dsh_eval.strategy_versions import load_version


def invoke(*args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = showcase.main(list(map(str, args)))
    return code, out.getvalue(), err.getvalue()


class StrategyShowcaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="show-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "demo #1"
        self.create = self.enterContext(patch.object(showcase.browser, "create_server"))
        self.run = self.enterContext(patch.object(showcase.strategy_regression, "run_demo",
                                                  side_effect=AssertionError("unexpected demo generation")))

    def demo(self):
        # Use real path, JSON and artifact kind handling. Stand in for the 18 archived tasks.
        versions = {}
        for name, policy in (("baseline", "ticket-reconcile"), ("candidate", "ticket-blind-retry"),
                             ("fixed", "ticket-reconcile-list")):
            folder = self.root / name
            (folder / "inputs").mkdir(parents=True)
            (folder / "tasks").mkdir()
            for filename in ("policy.js.txt", "manifest.json", "plan.json"):
                (folder / filename).write_text("{}", encoding="utf-8")
            versions[name] = {"directory": str(folder), "policy": policy, "policySha256": "same",
                              "archiveKind": "version", "repeats": 1, "experimentId": name,
                              "versionSha256": name, "archiveSha256": name}
        def observation(name, fault, budget):
            stopped = fault == "before_commit" and budget == 2 and name == "baseline"
            blind = fault != "none" and name == "candidate"
            row = {"sampleId": f"{name}-{fault}-{budget}", "caseSha256": fault, "captureStatus": "captured",
                   "tracePath": "events.jsonl", "evaluationPath": "evaluation.json", "evidencePath": "evidence.json",
                   "admitted": 2, "ticketCount": None if stopped else 1,
                   "outcome": "unevaluable" if stopped else "failed" if blind else "passed",
                   "reasonCode": "execution_not_completed" if stopped else "ticket_blind_retry" if blind else "matched"}
            tool = "create" if fault == "none" else name
            return row, [{"type": "tool/call", "name": tool, "arguments": {}, "callSeq": 4, "resultSeq": 5}]

        for name, left, right, budget in (("regression", "baseline", "candidate", "3"),
                                          ("equivalent", "baseline", "fixed", "3"),
                                          ("incomplete", "baseline", "candidate", "all"),
                                          ("fixed-check", "candidate", "fixed", "3")):
            folder = self.root / name
            folder.mkdir()
            keys = list(product(("none", "before_commit", "after_commit"), (2, 3) if budget == "all" else (3,), (1,)))
            sources = {"baseline": left, "candidate": right}
            rows = {side: {key: observation(source, *key[:2]) for key in keys} for side, source in sources.items()}
            report = showcase.strategy_regression._report({s: versions[k] for s, k in sources.items()},
                                                          rows, [], budget, keys, folder)
            (folder / "summary.md").write_bytes(showcase.strategy_regression.render_summary(report).encode())
            (folder / "report.json").write_text(json.dumps(report), encoding="utf-8")
        self.entry = self.root / "regression/report.json"
        self.report = json.loads(self.entry.read_text(encoding="utf-8"))
        self.evidence = [{"consistent": True} for _ in range(3)]
        self.enterContext(patch("dsh_eval.strategy_browser.strategy_evidence",
                                side_effect=lambda _viewer, _id, _path, data, _valid:
                                self.evidence * (2 if data.get("budget") == "all" else 1)))
        return self.enterContext(patch.object(showcase, "load_version", side_effect=lambda path: {
            **versions[path.name], "samples": [{"captureStatus": "captured"}]}))

    def test_new_demo_prints_one_json_record_and_does_not_serve_when_generate_only(self):
        def generate(target):
            print("gate results")
            self.demo()
            return target
        self.run.side_effect = generate
        code, out, err = invoke("--output-dir", self.root, "--generate-only")
        self.assertEqual((code, err.strip()), (0, "gate results"))
        self.run.assert_called_once_with(self.root)
        info = json.loads(out)
        self.assertEqual(info["outputDirectory"], str(self.root))
        self.assertIs(info["modelCalled"], False)
        self.assertNotIn("url", info)
        self.create.assert_not_called()

    def test_existing_demo_is_scoped_and_closes_on_interrupt(self):
        self.demo()
        saved = self.entry.read_bytes()
        context = self.create.return_value
        server = context.__enter__.return_value
        server.browser_url = "http://127.0.0.1:12345/#token=sample"
        server.serve_forever.side_effect = KeyboardInterrupt
        code, out, err = invoke("--existing", self.root, "--port", 0)
        self.assertEqual(code, 0, err)
        info = json.loads(out)
        self.assertEqual(info["url"], server.browser_url + "&strategy=runs%3Aregression%2Freport.json")
        self.assertIs(info["readOnly"], True)
        self.create.assert_called_once_with(cases_root=self.root / "baseline/inputs", runs_root=self.root, port=0)
        context.__exit__.assert_called_once_with(None, None, None)
        self.assertEqual(self.entry.read_bytes(), saved)
        self.run.assert_not_called()

    def test_invalid_arguments_and_interrupted_generation_never_bind(self):
        for args in (("--existing", self.root, "--output-dir", self.root), ("--port", -1), ("--port", 65536)):
            self.assertEqual(invoke(*args)[0], 2)
        self.run.assert_not_called()
        self.run.side_effect = KeyboardInterrupt
        self.assertEqual(invoke()[0], 130)
        self.run.assert_called_once_with(None)
        self.create.assert_not_called()
        self.assertFalse(self.root.exists())

    def test_existing_rejects_missing_or_unrelated_artifacts_before_serving(self):
        self.assertEqual(invoke("--existing", self.root)[0], 2)
        self.demo()
        for data in ("{", "{}", '{"strategyRegressionFormatVersion":true}', '{"evaluationFormatVersion":1}',
                     json.dumps({**self.report, "modelCalled": True}),
                     json.dumps({**self.report, "counts": {**self.report["counts"], "regressed": 0}}),
                     json.dumps({**self.report, "baseline": self.report["candidate"]})):
            self.entry.write_text(data, encoding="utf-8")
            self.assertEqual(invoke("--existing", self.root)[0], 2)
        self.entry.write_text(json.dumps(self.report), encoding="utf-8")
        self.evidence[-1]["consistent"] = False
        self.assertEqual(invoke("--existing", self.root, "--generate-only")[0], 2)
        self.evidence[-1]["consistent"] = True
        (self.root / "unrelated").mkdir()
        self.assertEqual(invoke("--existing", self.root)[0], 2)
        self.create.assert_not_called()

    def test_substituted_plan_cannot_invoke_matrix_verification(self):
        loader = self.demo()
        loader.side_effect = load_version
        (self.root / "baseline/plan.json").write_text('{"strategyPlanFormatVersion":1}', encoding="utf-8")
        with patch("dsh_eval.strategy_experiment.verify_experiment", side_effect=AssertionError("reverified")):
            self.assertEqual(invoke("--existing", self.root)[0], 2)
        loader.assert_called_once_with(self.root / "baseline")
        self.create.assert_not_called()

    def test_existing_rejects_substituted_secondary_reports_and_stale_summaries(self):
        self.demo()
        for name in ("equivalent", "incomplete", "fixed-check"):
            for filename in ("report.json", "summary.md"):
                with self.subTest(name=name, filename=filename):
                    path = self.root / name / filename
                    original = path.read_bytes()
                    path.write_bytes(self.entry.with_name(filename).read_bytes())
                    try:
                        self.assertEqual(invoke("--existing", self.root, "--generate-only")[0], 2)
                    finally:
                        path.write_bytes(original)
        self.assertEqual(invoke("--existing", self.root, "--generate-only")[0], 0)
        self.create.assert_not_called()


if __name__ == "__main__":
    unittest.main()
