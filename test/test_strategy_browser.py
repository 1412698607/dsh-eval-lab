"""Exercise strategy browsing with four real synthetic tasks and no matrix execution."""
from copy import deepcopy
import hashlib
import http.client
import json
from pathlib import Path
import shutil
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from dsh_eval import strategy_versions as versions
from dsh_eval.browser import ArtifactBrowser, create_server
from dsh_eval.formats import load_json
from dsh_eval.strategy_regression import compare_versions


class StrategyBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="views-")
        cls.addClassCleanup(temp.cleanup)
        cls.base = Path(temp.name).resolve()
        cls.original = cls.base / "original"
        execute = versions._run

        def selected(root, plan, sample, case):
            if (sample["fault"], sample["maxToolCalls"]) in (("after_commit", 3), ("before_commit", 2)):
                return execute(root, plan, sample, case)
            return "error"

        left, right = cls.original / "left", cls.original / "right"
        with patch.object(versions, "_run", side_effect=selected):
            for folder, policy in ((left, "ticket-reconcile"), (right, "ticket-blind-retry")):
                with cls().assertRaisesRegex(ValueError, "Incomplete strategy capture"):
                    versions.capture_version(folder, policy)
        cls.report = compare_versions(left, right, cls.original / "comparison", budget="all")
        cls.identifier = "runs:comparison/report.json"

    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=self.base, prefix="copy-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        shutil.copytree(self.original, self.root, dirs_exist_ok=True)
        self.browser = ArtifactBrowser(self.original, self.root)
        self.path = self.root / "comparison/report.json"
        for target in ("subprocess.Popen", "dsh_eval.strategy_divergence.evaluate",
                       "dsh_eval.strategy_divergence.inspect_behavior", "dsh_eval.strategy_versions.run_synthetic_case"):
            self.enterContext(patch(target, side_effect=AssertionError("executed while browsing")))

    def read(self, report=None):
        if report is not None:
            self.path.write_text(json.dumps(report), encoding="utf-8")
        return self.browser.document(self.identifier)["strategyEvidence"]

    def test_http_serves_catalog_and_relocated_pairs_with_unchanged_source_bytes(self):
        def digests():
            return {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in self.root.rglob("*") if p.is_file()}

        before = digests()
        with create_server(self.root / "left/inputs", self.root) as server:
            thread = threading.Thread(target=server.serve_forever, args=(0.02,))
            thread.start()

            def request(route):
                connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
                self.addCleanup(connection.close)
                token = urlsplit(server.browser_url).fragment.split("=", 1)[1]
                connection.request("GET", "/api/" + route, headers={"Authorization": "Bearer " + token})
                response = connection.getresponse()
                self.assertEqual(response.status, 200)
                return json.loads(response.read())

            try:
                item, = (row for row in request("catalog")["items"] if row["kind"] == "strategy_regression")
                self.assertEqual((item["title"], item["strategyCounts"], item["exitCode"]),
                                 ("ticket-reconcile → ticket-blind-retry", self.report["counts"], 2))
                doc = request("document?id=" + item["id"])
            finally:
                server.shutdown()
                thread.join(timeout=5)
        self.assertEqual((doc["kind"], doc["data"], doc["links"]), ("strategy_regression", self.report, []))
        self.assertIs(doc["strategyReportConsistent"], True)
        rows = doc["strategyEvidence"]
        self.assertEqual([row["consistent"] for row in rows], [False, False, True, False, False, True])
        self.assertIsNone(rows[2]["baseline"]["tickets"])
        self.assertEqual(rows[2]["baseline"]["steps"][-1]["reason"]["kind"], "aborted")
        self.assertEqual(rows[5]["baseline"]["tickets"], rows[5]["candidate"]["tickets"])
        for side, name in (("baseline", "eval_get_ticket"), ("candidate", "eval_create_ticket")):
            result = rows[5][side]
            self.assertEqual(result["steps"][2]["name"], name)
            self.assertEqual([step["seq"] for step in result["steps"]], list(range(2, 8)))
            self.assertEqual(self.browser.document(result["evidenceId"])["kind"], "evidence")
            trace = result["trace"]
            moved = self.browser.document(result["evaluationId"])
            self.assertEqual((moved["kind"], moved["links"]), ("evaluation", []))
            original = ArtifactBrowser(runs_root=self.original).document(result["evaluationId"])
            self.assertEqual(original["assertionTrace"], trace)
            focus = self.browser.document(trace["id"], seq=4, run_id=trace["runId"], session_id=trace["sessionId"])
            self.assertEqual(focus["focus"]["line"], 5)
        self.assertEqual(digests(), before)

    def test_missing_or_changed_file_only_disables_the_affected_side(self):
        row = self.report["pairs"][-1]["candidate"]
        path = self.path.parent / row["tracePath"]
        raw = path.read_bytes()
        for modified in (None, raw + b"\n"):
            if modified is None:
                path.unlink()
            else:
                path.write_bytes(modified)
            evidence = self.read()
            self.assertTrue(evidence[2]["consistent"])
            self.assertIsNone(evidence[-1]["candidate"])
            self.assertIsNotNone(evidence[-1]["baseline"])
            self.assertFalse(evidence[-1]["consistent"])

    def test_resealed_immediate_query_timeout_disables_only_the_affected_side(self):
        manifest = self.root / "left/manifest.json"
        for index in (2, 5):  # budget stop and completed task
            with self.subTest(index=index):
                row = self.report["pairs"][index]["baseline"]
                trace = (self.path.parent / row["tracePath"]).resolve()
                status = trace.with_suffix(".status.json")
                evaluation = trace.parents[2] / "evaluation.json"
                lines = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
                reply = lines[5]["event"]["data"]["message"]
                reply["isError"] = True
                reply["content"][0]["text"] = "Error: TOOL_TIMEOUT: request-001"
                raw = "".join(json.dumps(line) + "\n" for line in lines).encode()
                trace.write_bytes(raw)
                seal = {"sha256": hashlib.sha256(raw).hexdigest(), "writtenBytes": len(raw)}
                status.write_text(json.dumps({**load_json(status), **seal}), encoding="utf-8")
                saved = load_json(evaluation)
                saved["recording"]["inspection"]["sessions"][0].update(seal)
                evaluation.write_text(json.dumps(saved), encoding="utf-8")
                data = load_json(manifest)
                task = next(item for item in data["tasks"] if item["caseRunId"] == row["caseRunId"])
                for path in (trace, status, evaluation):
                    task["files"][path.relative_to(evaluation.parent).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
                manifest.write_text(json.dumps(data), encoding="utf-8")
                rows = self.read()
                shutil.copytree(self.original / "left", self.root / "left", dirs_exist_ok=True)
                self.assertIsNone(rows[index]["baseline"])
                self.assertIsNotNone(rows[index]["candidate"])
                self.assertFalse(rows[index]["consistent"])
                self.assertTrue(rows[5 if index == 2 else 2]["consistent"])

    def test_ordinary_ticket_evaluation_keeps_local_relative_links(self):
        row = self.report["pairs"][-1]["candidate"]
        path = (self.path.parent / row["evaluationPath"]).resolve()
        data = load_json(path)
        data["caseId"] = "ticket-custom"
        data["association"].update(casePath="case.json", evidencePath="evidence.json",
                                   runtimeReport="runtime.json", runDir="traces/" + row["runId"])
        path.write_text(json.dumps(data), encoding="utf-8")
        doc = self.browser.document(self.browser.reference(path))
        self.assertEqual(doc["assertionTrace"]["id"], self.browser.reference(self.path.parent / row["tracePath"]))

    def test_untrusted_links_and_swapped_identities_do_not_yield_navigation(self):
        side = self.report["pairs"][-1]["candidate"]
        for key, value in (("tracePath", side["tracePath"].replace("tasks/", "tasks/../tasks/")),
                           ("evaluationPath", self.report["pairs"][2]["candidate"]["evaluationPath"]),
                           ("evidencePath", str(self.original / "comparison" / side["evidencePath"])),
                           ("caseRunId", ".."), ("runId", "other"), ("sessionId", "other"),
                           ("policy", "ticket-reconcile"), ("sampleId", "sample-000001"),
                           ("reasonCode", "matched"), ("ticketCount", True), ("targetCorrect", False),
                           ("targetCorrect", 1)):
            with self.subTest(key=key):
                report = deepcopy(self.report)
                report["pairs"][-1]["candidate"][key] = value
                result = self.read(report)[-1]
                self.assertIsNone(result["candidate"])
                self.assertIsNotNone(result["baseline"])
                self.assertFalse(result["consistent"])
        for directory in ("../../original/right", "../private-notes", "../right/../right", "//host/share", "C:/right"):
            report = deepcopy(self.report)
            report["candidate"]["directory"] = directory
            self.assertIsNone(self.read(report)[-1]["candidate"])

    def test_conflicting_divergence_retains_independent_steps_without_confirmation(self):
        report = deepcopy(self.report)
        report["pairs"][-1]["firstDivergence"]["candidate"]["seq"] = 4.0
        result = self.read(report)[-1]
        self.assertFalse(result["consistent"])
        self.assertEqual(result["candidate"]["steps"][2]["seq"], 4)
        report["pairs"][0] = report["pairs"][-1]
        self.assertIsNone(self.read(report)[-1]["candidate"])

    def test_mismatched_summary_or_gate_disables_highlighting_without_rewriting_verdicts(self):
        for location, field, value in (("pair", "change", "improved"), ("pair", "gaps", ["unknown"]),
                                       ("counts", "regressed", 0), ("counts", "diverged", 1),
                                       ("counts", "comparable", True), ("gate", "exitCode", 1),
                                       ("gate", "outcome", "passed"), ("gate", "hasRegressions", False)):
            with self.subTest(location=location, field=field):
                report = deepcopy(self.report)
                target = {"gate": report, "pair": report["pairs"][-1], "counts": report["counts"]}[location]
                target[field] = value
                self.path.write_text(json.dumps(report), encoding="utf-8")
                doc = self.browser.document(self.identifier)
                self.assertEqual(doc["data"], report)
                self.assertIs(doc["strategyReportConsistent"], False)
                self.assertIsNotNone(doc["strategyEvidence"][-1]["candidate"])
                self.assertFalse(any(row["consistent"] for row in doc["strategyEvidence"]))

    def test_saved_outcome_direction_is_checked_even_if_counts_match_the_wrong_change(self):
        report = deepcopy(self.report)
        report["pairs"][-1]["change"] = "improved"
        report["counts"].update(improved=1, regressed=0)
        report["hasRegressions"] = False
        self.assertFalse(self.read(report)[-1]["consistent"])
        self.assertFalse(self.browser.document(self.identifier)["strategyReportConsistent"])

    def test_saved_divergence_error_does_not_disable_other_rows(self):
        report = deepcopy(self.report)
        report["pairs"][-1].update(change="incomparable", gaps=["invalid_divergence"], firstDivergence=None)
        report["counts"].update(regressed=0, comparable=0, incomparable=6, diverged=1)
        report["hasRegressions"] = False
        rows = self.read(report)
        self.assertTrue(rows[2]["consistent"])
        self.assertFalse(rows[-1]["consistent"])

    def test_absent_trajectories_cannot_contribute_to_divergence_count(self):
        report = deepcopy(self.report)
        report["pairs"][0]["firstDivergence"] = report["pairs"][-1]["firstDivergence"]
        report["counts"]["diverged"] += 1
        rows = self.read(report)
        self.assertFalse(self.browser.document(self.identifier)["strategyReportConsistent"])
        self.assertFalse(any(row["consistent"] for row in rows))
        self.assertIsNotNone(rows[-1]["candidate"])

    def test_late_source_changes_keep_the_original_grid_visible(self):
        report = deepcopy(self.report)
        report.update(status="invalid_source", baseline=None, candidate=None, hasRegressions=False,
                      errors=[{"side": side, "code": "source_changed"} for side in ("baseline", "candidate")])
        report["counts"].update(regressed=0, comparable=0, incomparable=6, diverged=0)
        for pair in report["pairs"]:
            pair.update(baseline=None, candidate=None, change="incomparable", firstDivergence=None,
                        caseSha256=None, gaps=["baseline_missing_sample", "candidate_missing_sample"])
        self.assertFalse(any(item["consistent"] for item in self.read(report)))
        self.assertTrue(self.browser.document(self.identifier)["strategyReportConsistent"])

    def test_unsupported_or_oversized_material_does_not_hide_saved_outcome(self):
        with patch("dsh_eval.strategy_browser.TRACE_LINE_BYTES", 60):
            self.assertIsNone(self.read()[-1]["candidate"])
        with patch("dsh_eval.strategy_browser.MAX_DOCUMENT_BYTES", 1024):
            self.assertIsNone(self.read()[-1]["candidate"])
        report = deepcopy(self.report)
        report["pairs"][0] = {"fault": []}
        report["pairs"][-1]["repeat"] = True
        rows = self.read(report)
        self.assertEqual(len(rows), 6)
        self.assertFalse(rows[2]["consistent"])
        self.assertIsNotNone(rows[2]["baseline"])
        self.assertIsNotNone(rows[2]["candidate"])
        self.assertIsNone(rows[-1]["candidate"])
        with self.assertRaisesRegex(ValueError, "Unsupported strategyRegressionFormatVersion"):
            self.read({**report, "strategyRegressionFormatVersion": True})

    def replace_task_file(self, name, transform):
        row = self.report["pairs"][-1]["candidate"]
        path = (self.path.parent / row["evidencePath"]).parent / name
        data = load_json(path)
        transform(data)
        path.write_text(json.dumps(data), encoding="utf-8")
        manifest = self.root / "right/manifest.json"
        values = load_json(manifest)
        record = next(item for item in values["tasks"] if item["caseRunId"] == row["caseRunId"])
        record["files"][name] = hashlib.sha256(path.read_bytes()).hexdigest()
        manifest.write_text(json.dumps(values), encoding="utf-8")

    def test_runtime_snapshot_is_bound_even_if_task_digest_is_updated(self):
        self.replace_task_file("runtime.json", lambda data: data["environmentSnapshot"]["ticketState"]
                               ["tickets"][0].update(title="changed"))
        self.assertIsNone(self.read()[-1]["candidate"])

    def test_conflicting_saved_fields_disable_only_the_affected_side(self):
        for name, fields, value in (
            ("runtime.json", ("host", "protocol", "sessionId"), "other"),
            ("runtime.json", ("host", "requests", 0, "sessionId"), "other"),
            ("runtime.json", ("supervisor", "toolCallBudget", "admitted"), 1),
            ("evaluation.json", ("assertions", "outcome"), "passed"),
            ("evaluation.json", ("assertions", "results", 0, "outcome"), "passed"),
            ("evaluation.json", ("configuration", "provider"), "other"),
            ("evaluation.json", ("execution", "reportedStatus"), "cancelled"),
            ("evaluation.json", ("recording", "inspection", "outcome"), "incomplete"),
        ):
            def change(data):
                for field in fields[:-1]:
                    data = data[field]
                data[fields[-1]] = value

            with self.subTest(name=name, fields=fields):
                self.replace_task_file(name, change)
                rows = self.read()
                shutil.copytree(self.original / "right", self.root / "right", dirs_exist_ok=True)
                self.assertTrue(rows[2]["consistent"])
                self.assertIsNotNone(rows[-1]["baseline"])
                self.assertIsNone(rows[-1]["candidate"])
                self.assertFalse(rows[-1]["consistent"])

    def test_saved_evaluation_redirect_cannot_switch_to_another_task(self):
        other = self.report["pairs"][2]["candidate"]
        self.replace_task_file("evaluation.json", lambda data: data["association"].update(
            evidencePath=str(self.path.parent / other["evidencePath"])))
        self.assertIsNone(self.read()[-1]["candidate"])

    def test_wrong_recording_manifest_disables_only_the_affected_side(self):
        row = self.report["pairs"][-1]["candidate"]
        self.replace_task_file("traces/" + row["runId"] + "/run.json",
                               lambda data: data["sessions"][0].update(sessionId="other"))
        self.assertIsNone(self.read()[-1]["candidate"])
        self.assertIsNotNone(self.read()[-1]["baseline"])

    def test_in_root_symbolic_link_is_not_a_valid_archive_source(self):
        folder = self.root / "right"
        moved = folder.rename(self.root / "other")
        try:
            folder.symlink_to(moved, target_is_directory=True)
        except (OSError, NotImplementedError) as error:
            self.skipTest(str(error))
        self.assertIsNone(self.read()[-1]["candidate"])


if __name__ == "__main__":
    unittest.main()
