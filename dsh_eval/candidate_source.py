"""Read a failed task archive without invoking the task runner or changing its files."""
from pathlib import Path, PureWindowsPath

from .archive_paths import _is_link, _member
from .assertion_comparison import _file_digest, _read_input
from .diagnostics import assertion_causes
from .environment import snapshot_digest
from .evaluate import evaluate
from .formats import require, validate_case, validate_evidence
from .runner import classify_execution


class IneligibleFailure(ValueError):
    """Execution, recording or required assertions do not qualify this task."""


def _dependency(root, name):
    path = root / name
    require(path.is_relative_to(root), "Candidate input escapes the evidence directory")
    relative = path.relative_to(root)
    if relative.parts:
        _member(relative.as_posix())
    current = root
    for part in relative.parts:
        current /= part
        require(not _is_link(current), "Candidate inputs cannot contain links or junctions")
    require(path.resolve().is_relative_to(root), "Candidate input escapes the evidence directory")
    return path


def _check_runtime(runtime, evidence, *, stateful):
    require(isinstance(runtime, dict) and type(runtime.get("runtimeFormatVersion")) is int
            and runtime["runtimeFormatVersion"] == 1 and runtime.get("caseRunId") == evidence["caseRunId"],
            "Candidate runtime identity mismatch")
    live = evidence["source"] == "live"
    require(not live or "syntheticOptions" not in runtime, "Live runtime declares synthetic options")
    host = runtime.get("host", {})
    require(isinstance(host, dict) and isinstance(host.get("requests", []), list), "Invalid runtime host")
    for item in (runtime, runtime.get("syntheticOptions", {}), host, host.get("protocol", {}),
                 *host.get("requests", [])):
        require(isinstance(item, dict) and item.get("modelCalled", live) is live
                and all(item[key] == evidence.get(key) for key in
                        ("source", "caseId", "caseRunId", "sessionId", "runId", "batchId") if key in item),
                "Candidate runtime identity mismatch")
    for request in host.get("requests", []):
        require(all(request[key] == (evidence["configuration"] or {}).get(key)
                    for key in ("provider", "model") if key in request), "Candidate runtime request mismatch")
    if stateful:
        # A text-only failure can score without the stateful runner's completion evidence.
        # Reuse its execution classifier even when maxToolCalls was not configured.
        supervisor = runtime.get("supervisor")
        protocol = host.get("protocol", {})
        require(isinstance(supervisor, dict) and runtime.get("error") is None
                and runtime.get("adapterProcessStarted", True) is True
                and type(supervisor.get("adapterExitCode")) is int and type(host.get("exitCode")) is int
                and host.get("childClosed") is True and host.get("forceStopped") is False
                and protocol.get("valid") is True and classify_execution(host, supervisor)["status"] == "completed",
                "Candidate runtime does not confirm completed execution")
        require(host.get("sessionId") == protocol.get("sessionId") == evidence["sessionId"]
                and host.get("requests") and all(request.get("sessionId") == evidence["sessionId"]
                    and all(key in request for key in ("provider", "model")) for request in host["requests"]),
                "Candidate runtime lacks a confirmed request route")


def _capture(evidence_path, *, verify_only=False):
    path = Path(evidence_path).absolute()
    require(path.name == "evidence.json" and not any(_is_link(item) for item in path.parents),
            "Expected evidence.json in a task directory without links")
    root = path.parent.resolve()
    hashes = {}

    def capture(name, *, parse=False):
        target = _dependency(root, name)
        require(target.is_file(), "Missing or non-file candidate input")
        if parse:
            return _read_input(target, hashes)
        digest = _file_digest(target)
        require(digest is not None, "Candidate input disappeared")
        hashes[str(target)] = digest

    case = validate_case(capture("case.json", parse=True))
    evidence = validate_evidence(capture("evidence.json", parse=True), case)
    if evidence["execution"]["status"] != "completed" or not all(evidence[key] for key in ("runId", "sessionId", "runDir")):
        raise IneligibleFailure("Candidate requires a completed execution with recording identities")
    stateful = "stateful" in case["environment"]
    require(not stateful or "environmentSnapshotSha256" in evidence, "Missing stateful candidate snapshot binding")
    for key in ("runDir", "runtimeReport"):
        if key in evidence:
            require(not PureWindowsPath(evidence[key]).anchor, "Expected relative recording and runtime paths")
    saved_present = _dependency(root, "evaluation.json").exists()
    saved = capture("evaluation.json", parse=not verify_only) if saved_present else None
    if "runtimeReport" in evidence:
        runtime = capture(evidence["runtimeReport"], parse=not verify_only)
        if not verify_only:
            _check_runtime(runtime, evidence, stateful=stateful)

    # Mirror the inspector's flat file selection. Do not walk the host or workspace.
    run = _dependency(root, evidence["runDir"])
    require(run.is_dir(), "Missing candidate recording directory")
    capture(run / "run.json")
    for entry in run.iterdir():
        if entry.name.endswith((".jsonl", ".status.json", ".tmp")):
            capture(entry)
    files = {Path(name).relative_to(root).as_posix(): digest for name, digest in sorted(hashes.items())}
    identity = {key: evidence[key] for key in ("caseId", "caseRunId", "runId", "sessionId", "source", "batchId")
                if key in evidence}
    return root, case, saved, {**identity, "savedEvaluation": saved_present, "files": files}


def assert_source_unchanged(evidence_path, source):
    """Re-enumerate all inputs, including newly added recording files or a saved evaluation."""
    current = _capture(evidence_path, verify_only=True)[-1]
    require(snapshot_digest(current) == snapshot_digest(source), "Candidate source files changed")


def _scoring_fields(result):
    require(isinstance(result, dict) and isinstance(result.get("association"), dict)
            and isinstance(result.get("recording"), dict)
            and isinstance(result["recording"].get("inspection"), dict), "Invalid saved evaluation")
    # Ignore the historical location and evaluation time, never follow stored absolute paths.
    inspection = {key: value for key, value in result["recording"]["inspection"].items() if key != "runDir"}
    keys = ("evaluationFormatVersion", "caseId", "caseRunId", "batchId", "case", "source", "configuration",
            "budgetEnforcement", "execution", "assertions", "assertionDiagnostics", "outcome")
    return {**{key: result[key] for key in keys if key in result},
            "association": {key: result["association"].get(key) for key in ("runId", "sessionId")},
            "recording": {**result["recording"], "inspection": inspection}}


def read_failure(evidence_path):
    """Return fresh scoring and portable raw-byte fingerprints for one verified failure."""
    root, case, saved, source = _capture(evidence_path)
    result = evaluate(root / "case.json", root / "evidence.json")
    assert_source_unchanged(evidence_path, source)
    require(snapshot_digest(result["case"]) == snapshot_digest(case)
            and all(result.get(key) == source.get(key) for key in ("caseId", "caseRunId", "batchId", "source"))
            and all(result["association"][key] == source[key] for key in ("runId", "sessionId")),
            "Candidate case or evidence identity changed")
    if not (result["execution"]["status"] == "completed" and result["recording"]["outcome"] == "complete"
            and result["outcome"] == result["assertions"]["outcome"] == "failed"):
        raise IneligibleFailure("Candidate requires a completed execution, complete recording and failed assertions")
    require(assertion_causes(result)["status"] == "available", "Invalid candidate assertion diagnostics")
    if source["savedEvaluation"]:
        require(snapshot_digest(_scoring_fields(saved)) == snapshot_digest(_scoring_fields(result)),
                "Saved evaluation conflicts with fresh scoring")
    return result, source
