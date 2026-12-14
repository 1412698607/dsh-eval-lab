"""Independent checks for the two fixed repeats in each synthetic regression demo."""
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
import re
from typing import NamedTuple
from uuid import UUID

from .evaluate import _same
from .formats import load_json, nonempty, require
from .metrics import empty_metrics, number


SCENARIOS = (("no-regression", 0), ("regression", 1), ("incomplete", 2))
_OUTCOMES = {"baseline": ("passed", "passed"), "no-regression": ("passed", "passed"),
             "regression": ("failed", "passed"), "incomplete": ("failed", None)}
_COUNTS = ("regression", "improvement", "unchanged_passed", "unchanged_failed",
           "missing_in_baseline", "missing_in_candidate", "incompatible", "unavailable")
_IDENTITIES = ("caseRunId", "runId", "sessionId")
_REPORT_FIELDS = {"regressionComparisonFormatVersion", "generatedAt", "status", "modelCalled", "baseline", "candidate",
                  "allowedConfigurationChanges", "configurationChanges", "comparability", "counts", "samples",
                  "hasRegressions", "outcome", "exitCode", "limitations"}


class _Side(NamedTuple):
    directory: PurePath
    config: dict
    batch: str
    saved: dict | None


def _matches(row, **expected):
    return _same({key: row[key] for key in expected}, expected)


def _uuid(value):
    return isinstance(value, str) and str(UUID(value, version=4)) == value


def _side(meta, first, name, path):
    # A five-file download can contain another machine's paths. Only open the
    # experiment given by the caller, never a path supplied by a comparison.
    source = meta["sourceResult"]
    result_path = PureWindowsPath(source) if PureWindowsPath(source).drive else PurePosixPath(source)
    directory = result_path.parent
    batch = type(directory)(first["sourceEvidencePath"]).parts[-4]
    config = meta["configuration"]["configRef"]
    fingerprint = meta["planVerification"]["fingerprint"]
    digest = fingerprint["sha256"]
    require(result_path.is_absolute() and directory.parent.name == "experiments"
            and _uuid(directory.name) and _uuid(batch) and ".." not in directory.parts
            and nonempty(config["pluginVersion"])
            and config == {"provider": "synthetic", "model": "scripted", "profile": "headless",
                           "pluginVersion": config["pluginVersion"]}
            and re.fullmatch("[0-9a-f]{64}", digest)
            and _same(fingerprint, {"version": 1, "sha256": digest}),
            "Unexpected regression demo source, configuration or plan")
    configuration = {"configurationId": "scripted", "configRef": config}
    expected = {"sourceResult": str(directory / "experiment-result.json"), "experimentId": directory.name,
                "configuration": configuration, "plannedSamples": 2, "executionOrder": {"order": "repeat-case-configuration"},
                "planVerification": {"status": "verified", "fingerprint": fingerprint, "expectedPlanSha256": digest,
                                     "inputPath": "plan-input.json", "reason": None}}
    require(_same(meta, expected), "Unexpected regression demo experiment identity or plan")
    saved = None
    if path is not None:
        path = Path(path).resolve()
        require(source == str(path), "Regression demo compared the wrong experiment")
        saved = load_json(path)
        stopped = name == "incomplete"
        require(_matches(saved, experimentResultFormatVersion=1, executionMode="synthetic", modelCalled=False,
                         experimentId=directory.name, experimentDirectory=str(directory), repetitions=2,
                         configurations=[configuration], order="repeat-case-configuration", planFingerprint=fingerprint,
                         expectedPlanSha256=digest, status="stopped" if stopped else "completed",
                         outcome=_OUTCOMES[name][0], stopAfter=1 if stopped else None,
                         stopReason="stop_after" if stopped else None)
                and len(saved["samples"]) == 2 and saved["batchId"] == batch,
                "Unexpected regression demo source experiment")
    return _Side(directory, config, batch, saved)


def _diagnostics(outcome):
    if outcome is None:
        return None, {"assertionCausesFormatVersion": 1, "status": "unavailable", "reasonCode": "not_evaluated"}
    failed = outcome == "failed"
    summary = {"declaredAssertions": 1, "failedAssertionIds": ["answer-exact"] if failed else [],
               "insufficientAssertionIds": [], "notRunAssertionIds": [],
               "outcomes": {"passed": int(not failed), "failed": int(failed), "insufficient_evidence": 0, "not_run": 0}}
    roles = {}
    for role, count, identifier in (("required", 7, "answer"), ("diagnostic", 1, "answer-exact")):
        issues = [{"id": identifier, "reasonCode": "final_text_mismatch"}] if failed else []
        roles[role] = {"declaredAssertions": count, "rootIssues": issues, "blockedAssertions": [], "globalGates": []}
    return summary, {"assertionCausesFormatVersion": 1, "status": "available", "byRole": roles}


def _sample(row, repeat, outcome, side):
    directory, config, batch, saved = side
    finished = outcome is not None
    evidence = None
    metrics = empty_metrics()
    ids = dict.fromkeys(_IDENTITIES)
    if finished:
        case, run = row["caseRunId"], row["runId"]
        require(_uuid(case) and _uuid(run) and case != run, "Invalid regression demo execution identity")
        ids.update(caseRunId=case, runId=run, sessionId="synthetic-" + case)
        evidence = f"batches/{batch}/cases/{case}/evidence.json"
        elapsed = row["metrics"]["elapsedSeconds"]
        require(number(elapsed), "Invalid regression demo elapsed time")
        metrics.update(modelCalls=1, toolCalls=3, elapsedSeconds=elapsed)

    common = {"sampleId": f"sample-{repeat:06}", "caseEntryId": "confirmation", "caseId": "rename-confirmation",
              "configurationId": "scripted", "repeatIndex": repeat, "requestedConfiguration": config,
              "status": "finished" if finished else "skipped", **ids}
    original = {"source": "synthetic" if finished else None, "configuration": config if finished else None,
                "configurationMatch": "matched" if finished else "unknown",
                "executionStatus": "completed" if finished else None, "recordingOutcome": "complete" if finished else None,
                "assertionOutcome": outcome, "outcome": outcome, "metrics": metrics if finished else None}
    if saved is not None:
        sample = saved["samples"][repeat - 1]
        case_dir = f"batches/{batch}/cases/{ids['caseRunId']}" if finished else None
        require(_matches(sample, **common, **original, entryId=common["sampleId"], evidencePath=evidence,
                         caseDirectory=case_dir, evaluationPath=f"{case_dir}/evaluation.json" if finished else None,
                         runtimeReport=f"{case_dir}/runtime.json" if finished else None,
                         runDir=f"{case_dir}/traces/{ids['runId']}" if finished else None)
                and sample.get("skipReason") == (None if finished else "stop_after"),
                "Regression demo sample differs from its source experiment")
    summary, causes = _diagnostics(outcome)
    expected = {**common, **original, "metrics": metrics, "configurationReason": None, "reasons": [],
                "verification": "verified" if finished else "skipped",
                "sourceEvidencePath": str(directory / evidence) if finished else None, "evaluationPath": None,
                "diagnosticSummary": summary, "assertionCauses": causes, "saved": original,
                "changedFields": [] if finished else ["metrics"]}
    require(_same(row, expected), "Unexpected regression demo sample identity, verification or verdict")


def _independent(rows):
    finished = [row for row in rows if row["status"] == "finished"]
    for key in _IDENTITIES:
        require(len({row[key] for row in finished}) == len(finished), "Regression demo inputs share an execution identity")


def check_comparison(result, scenario, actual_code, *, baseline=None, candidate=None):
    """Check a report in memory, optionally binding both sides to trusted experiment paths."""
    try:
        _check(result, scenario, actual_code, baseline, candidate)
    except (OSError, LookupError, TypeError, AttributeError, RecursionError):
        raise ValueError("Malformed regression demo comparison or source experiment") from None


def _check(result, scenario, actual_code, baseline, candidate):
    expected_code = dict(SCENARIOS)[scenario]
    require(isinstance(result, dict) and _same(result.get("regressionComparisonFormatVersion"), 1)
            and result.get("status") == "compared" and result.get("modelCalled") is False,
            "Regression demo requires a normal, model-free comparison")
    require(type(actual_code) is type(result.get("exitCode")) is int
            and actual_code == result["exitCode"] == expected_code, f"Unexpected regression CLI exit code for {scenario}")
    require(result.keys() == _REPORT_FIELDS and nonempty(result["generatedAt"])
            and isinstance(result["limitations"], list) and result["limitations"] and all(map(nonempty, result["limitations"])),
            "Unexpected regression demo report fields")
    rows = result["samples"]
    require(isinstance(rows, list) and len(rows) == 2, "Regression demo lost its two planned pairs")
    left = _side(result["baseline"], rows[0]["baseline"], "baseline", baseline)
    right = _side(result["candidate"], rows[0]["candidate"], scenario, candidate)
    require(left.directory != right.directory and left.directory.parent == right.directory.parent
            and left.config == right.config and left.batch != right.batch
            and result["baseline"]["planVerification"] == result["candidate"]["planVerification"]
            and result["allowedConfigurationChanges"] == result["configurationChanges"] == [],
            "Regression demo requires independently recorded, matching plans")
    counts = dict.fromkeys(_COUNTS, 0)
    for repeat, row in enumerate(rows, 1):
        _sample(row["baseline"], repeat, "passed", left)
        _sample(row["candidate"], repeat, _OUTCOMES[scenario][repeat - 1], right)
        change = {"passed": "unchanged_passed", "failed": "regression", None: "unavailable"}[row["candidate"]["outcome"]]
        reasons = ["candidate_evidence_unavailable"] if change == "unavailable" else []
        require(row.keys() == {"caseEntryId", "repeatIndex", "change", "reasons", "taskChanges", "baseline", "candidate"}
                and _matches(row, caseEntryId="confirmation", repeatIndex=repeat, change=change, reasons=reasons, taskChanges=[]),
                "Unexpected regression demo pair key, change or reasons")
        counts[change] += 1
    _independent(row[key] for row in rows for key in ("baseline", "candidate"))
    counts.update(total=len(rows), compared=counts["regression"] + counts["unchanged_passed"])
    code = 2 if counts["compared"] != counts["total"] else int(bool(counts["regression"]))
    require(code == actual_code and result.get("outcome") == ("passed", "failed", "unevaluable")[code]
            and _same(result.get("counts"), counts) and result.get("hasRegressions") is bool(counts["regression"])
            and result.get("comparability") == {"status": "incomplete" if code == 2 else "comparable", "issues": []},
            f"Unexpected regression coverage or verdict for {scenario}")


def check_suite(reports):
    """Require one common baseline and three distinct candidates across the checked reports."""
    require(reports.keys() == _OUTCOMES.keys() - {"baseline"}, "Unexpected regression demo scenarios")
    first = reports["no-regression"]
    baseline = [row["baseline"] for row in first["samples"]]
    require(all(_same(report["baseline"], first["baseline"])
                and _same([row["baseline"] for row in report["samples"]], baseline) for report in reports.values())
            and len({report["candidate"]["experimentId"] for report in reports.values()}) == 3,
            "Regression demo lost the common baseline or independent candidates")
    _independent(baseline + [row["candidate"] for report in reports.values() for row in report["samples"]])
