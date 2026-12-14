"""Verify one frozen synthetic policy sample and read its freshly scored observations."""
import hashlib
from pathlib import Path, PurePosixPath
from uuid import UUID

from .archive_paths import _is_link
from .assertion_comparison import _file_digest, _read_input
from .candidate_focus import _locations
from .candidate_source import _check_runtime, _dependency, _scoring_fields
from .environment import snapshot_digest
from .evaluate import evaluate, text_of
from .formats import load_json, parse_json, require, validate_case, validate_evidence
from .metrics import number
from .runner import classify_execution
from .ticket_recovery import verify_ticket_history


def _file(root, name):
    path = _dependency(root, name)
    require(path.is_file() and path.stat().st_nlink == 1, "Expected an unlinked strategy input file")
    return path


def _association(evaluation, row):
    # Moved captures keep the original absolute references. Compare them as text only.
    association = evaluation["association"]
    path = PurePosixPath(association["evidencePath"].replace("\\", "/"))
    base = path.parent
    expected = {"evidencePath": base / "evidence.json", "casePath": base / "case.json",
                "runtimeReport": base / "runtime.json", "runDir": base / "traces" / row["runId"]}
    require(base.parts[-2:] == ("tasks", row["caseRunId"]) and ".." not in base.parts
            and evaluation["recording"]["inspection"]["runDir"] == association["runDir"]
            and set(association) == {"runId", "sessionId", *expected}
            and all(association[key].replace("\\", "/") == value.as_posix() for key, value in expected.items())
            and all(association[key] == row[key] for key in ("runId", "sessionId")), "Evaluation link mismatch")


def _capture(root, sample, case):
    require(root.name == sample["caseRunId"] and root.parent.name == "tasks"
            and not any(_is_link(path) for path in (root, *root.parents)), "Invalid strategy task directory")
    root = root.resolve()
    hashes = {}
    frozen = validate_case(_read_input(_file(root, "case.json"), hashes))
    evidence = validate_evidence(_read_input(_file(root, "evidence.json"), hashes), frozen)
    require(snapshot_digest(frozen) == sample["caseSha256"] == snapshot_digest(case)
            and case["environment"]["stateful"]["ticketService"]["firstCreateFault"] == sample["fault"]
            and type(sample["maxToolCalls"]) is int and case["budget"]["maxToolCalls"] == sample["maxToolCalls"] in (2, 3)
            and case["configRef"]["provider"] == "synthetic" and case["configRef"]["model"] == "scripted",
            "Strategy sample differs from the frozen case")
    run_id = evidence["runId"]
    require(run_id and str(UUID(run_id)) == run_id and evidence["runDir"] == str(Path("traces") / run_id)
            and evidence.get("runtimeReport") == "runtime.json" and evidence["source"] == "synthetic"
            and evidence.get("batchId") == sample["experimentId"] and evidence["caseRunId"] == sample["caseRunId"]
            and evidence["sessionId"] == f"synthetic-{root.name}" and evidence["configuration"] == case["configRef"]
            and evidence["budgetEnforcement"] == {"timeoutSeconds": True, "toolTimeouts": True, "maxToolCalls": True},
            "Strategy evidence identity or configuration mismatch")
    run = _dependency(root, evidence["runDir"])
    require(list(run.parent.iterdir()) == [run], "Expected a single strategy recording")
    names = ["evaluation.json", "runtime.json", "synthetic.json", "host-result.json",
             "adapter.stdout.jsonl", "adapter.stderr.log"]
    workspace = root / "workspace"
    require({item.name for item in root.iterdir()} - {"workspace"} == {*names, "case.json", "evidence.json", "traces"}
            and not _is_link(workspace) and (not workspace.exists() or not any(workspace.iterdir())),
            "Unexpected strategy task inventory")
    stem = hashlib.sha256(evidence["sessionId"].encode()).hexdigest()
    recording = list(run.iterdir())
    require({item.name for item in recording} == {"run.json", stem + ".jsonl", stem + ".status.json"},
            "Unexpected strategy recording inventory")
    for name in [*names, *recording]:
        path = _file(root, name)
        digest = _file_digest(path)
        require(digest is not None, "Missing strategy input")
        hashes[str(path)] = digest
    return evidence, {Path(name).relative_to(root).as_posix(): digest for name, digest in sorted(hashes.items())}


def assert_sample_unchanged(task_dir, sample, case, files):
    """Repeat the inventory check and raw-byte hashes, including any newly pending recording files."""
    require(_capture(Path(task_dir).absolute(), sample, case)[1] == files,
            "Strategy sample files changed during evaluation")


def _operations(sample, target):
    """Validate the policy label against calls and arguments independently of its verdict."""
    create = ("create_ticket", target)
    policy = sample["policy"]
    retry = [create] if sample["fault"] == "before_commit" else []
    after_timeout = {
        "ticket-claim-success": [],
        "ticket-blind-retry": [create],
        "ticket-duplicate": [("create_ticket", {**target, "key": "request-002"})],
        "ticket-reconcile": [("get_ticket", {"key": target["key"]}), *retry],
        "ticket-reconcile-list": [("list_tickets", {}), *retry],
    }[policy]
    return [create] if sample["fault"] == "none" else [create, *after_timeout]


def _check_runtime_evidence(root, sample, case, evidence, runtime, request_count, stopped):
    _check_runtime(runtime, evidence, stateful=not stopped)
    options = {"syntheticFormatVersion": 1, "source": "synthetic", "modelCalled": False, "scenario": sample["policy"]}
    require(snapshot_digest(options) == snapshot_digest(runtime["syntheticOptions"])
            == snapshot_digest(load_json(root / "synthetic.json"))
            and runtime["source"] == "synthetic" and runtime["modelCalled"] is False
            and runtime["stage"] == "run" and runtime["adapterProcessStarted"] is True
            and runtime["preparation"]["processStarted"] is False and runtime["preparation"]["processExited"] is True
            and number(runtime["elapsedSeconds"])
            and runtime["userInterrupted"] is False and runtime["error"] is None, "Invalid strategy runtime or options")
    host, supervisor = runtime["host"], runtime["supervisor"]
    intervention = "tool_budget" if stopped else None
    end = {"kind": "aborted", "reason": {"kind": "user"}} if stopped else {"kind": "completed"}
    route = {"sessionId": evidence["sessionId"], "provider": "synthetic", "model": "scripted"}
    require(snapshot_digest(host) == snapshot_digest(load_json(root / "host-result.json"))
            and host["requests"] == [route] and host["sessionId"] == host["protocol"]["sessionId"] == evidence["sessionId"]
            and host["protocol"]["valid"] is True and host["protocol"]["turnEndReason"] == end
            and host["intervention"] == supervisor["intervention"] == intervention
            and host["childClosed"] is True and host["forceStopped"] is False and host["error"] is None
            and host["signal"] is None and type(host["exitCode"]) is type(supervisor["adapterExitCode"]) is int
            and supervisor["adapterExitCode"] == host["exitCode"] == 0 and supervisor["protocolError"] is None
            and supervisor["userInterrupted"] is supervisor["forceStopAttempted"] is False
            and supervisor["stdinWriterStopped"] is supervisor["stdoutReaderStopped"] is True
            and classify_execution(host, supervisor) == evidence["execution"], "Unconfirmed strategy execution")
    snapshot = runtime["environmentSnapshot"]
    budget = snapshot["toolCallBudget"]
    require(stopped == (request_count > sample["maxToolCalls"])
            and snapshot_digest(budget) == snapshot_digest(supervisor["toolCallBudget"]) == snapshot_digest({
                "toolCallBudgetFormatVersion": 1, "limit": sample["maxToolCalls"],
                "admitted": request_count - int(stopped), "rejected": int(stopped), "exhausted": stopped}),
            "Inconsistent strategy admission counts")
    # evaluate() checks completed snapshots, but deliberately skips them after a stop.
    if stopped:
        require(sample["maxToolCalls"] == 2 and request_count == 3
                and snapshot_digest(snapshot) == evidence["environmentSnapshotSha256"]
                and type(snapshot["environmentSnapshotFormatVersion"]) is int
                and snapshot["environmentSnapshotFormatVersion"] == 1 and snapshot["complete"] is False
                and all(snapshot[key] == evidence[key] for key in ("caseRunId", "runId", "sessionId"))
                and snapshot["environmentSha256"] == snapshot_digest(case["environment"])
                and snapshot_digest(snapshot["toolBudget"]) == snapshot_digest({"maxToolCalls": 2}),
                "Inconsistent stopped strategy snapshot")
    return route, end


def _json_lines(path):
    with path.open(encoding="utf-8") as stream:
        return [parse_json(line) for line in stream]


def _recorded_events(trace):
    # Node inspection verifies the values and hashes but JSON.parse merges duplicate
    # keys and treats 1.0 as 1. Require unambiguous integer versions on disk too.
    manifest = load_json(trace.parent / "run.json")
    status = load_json(trace.with_suffix(".status.json"))
    rows = _json_lines(trace)
    require(all(type(manifest[key]) is int for key in ("formatVersion", "runManifestFormatVersion", "statusFormatVersion"))
            and type(status["statusFormatVersion"]) is int and all(type(row["formatVersion"]) is int for row in rows),
            "Expected integer recording versions")
    return [row["event"] for row in rows]


def _single_text(message):
    text = text_of(message)
    require(message["content"] == [{"type": "text", "text": text}], "Expected one synthetic text block")
    return text


def _check_calls(root, case, evidence, snapshot, events, operations, route, end, stopped):
    lines = [{"type": "selection", "sessionId": evidence["sessionId"]}, {"type": "request-route", **route}]
    types = ["user/message", "request/header"] + ["tool/call", "tool/result"] * len(operations)
    types += ["turn/end"] if stopped else ["assistant/message", "turn/end"]
    require([event["type"] for event in events] == types
            and all(type(event["seq"]) is int and event["seq"] == i for i, event in enumerate(events))
            and events[0]["data"]["source"]["kind"] == "user" and _single_text(events[0]["data"]) == case["input"]
            and events[1]["data"]["header"]["config"] == case["configRef"] and events[-1]["data"]["reason"] == end,
            "Unexpected synthetic task boundaries or route")
    if not stopped:
        answer = events[-2]["data"]
        require("usage" not in answer, "Unexpected model usage in synthetic answer")
        _single_text(answer["message"])
    calls, results, locations, creates = {}, {}, [], []
    for i, (operation, args) in enumerate(operations):
        call, result = events[2 + 2 * i:4 + 2 * i]
        call_id = f"call-{i}"
        data, message = call["data"], result["data"]["message"]
        require(data["callId"] == message["toolCallId"] == call_id and data["name"] == f"eval_{operation}"
                and parse_json(data["arguments"]) == args and type(message["isError"]) is bool,
                "Strategy policy differs from recorded calls")
        lines.append({"type": "tool-request", "bridgeVersion": 1, "requestId": call_id,
                      "caseRunId": evidence["caseRunId"], "sessionId": evidence["sessionId"],
                      "operation": operation, "arguments": args})
        locations.append({"callSeq": call["seq"], "resultSeq": result["seq"]})
        text = _single_text(message)
        if stopped and i == len(operations) - 1:
            require(message["isError"] and text == f"Error: TOOL_CALL_LIMIT_EXCEEDED: {args['key']}",
                    "Missing tool budget refusal")
            continue
        if operation == "create_ticket":
            creates.append(call_id)
        calls[call_id], results[call_id] = (call, args), result
    require(snapshot_digest(lines) == snapshot_digest(_json_lines(root / "adapter.stdout.jsonl"))
            and [item["requestId"] for item in snapshot["ticketState"]["attempts"]] == creates,
            "Adapter requests, create receipts and recording disagree")
    if stopped:
        # Verify only the admitted prefix. The refusal is not an executed ticket creation.
        view = {"calls": calls, "results": results, "environmentSnapshot": snapshot}
        history = verify_ticket_history(view, case["environment"], events, text_of)
        require(not history["tickets"] and history["steps"][1]["outcome"] in ("observed", "NOT_FOUND"),
                "Unconfirmed absence before budget refusal")
        return [*locations, {"endSeq": events[-1]["seq"]}]


def _inspect(root, sample, case):
    evidence, files = _capture(root, sample, case)
    runtime = load_json(root / "runtime.json")
    target, = ({key: rule[key] for key in ("key", "title")} for rule in case["assertions"]
               if rule["type"] == "ticket_recovery")
    operations = _operations(sample, target)
    stopped = evidence["execution"]["status"] == "budget_exceeded"
    route, end = _check_runtime_evidence(root, sample, case, evidence, runtime, len(operations), stopped)
    result = evaluate(root / "case.json", root / "evidence.json")
    saved = load_json(root / "evaluation.json")
    require(result["recording"]["outcome"] == "complete"
            and snapshot_digest(_scoring_fields(result)) == snapshot_digest(_scoring_fields(saved))
            and snapshot_digest(result["metrics"]) == snapshot_digest(saved["metrics"]),
            "Incomplete recording or saved strategy evaluation conflicts with fresh scoring")
    session, = result["recording"]["inspection"]["sessions"]
    events = _recorded_events(_dependency(root, Path(evidence["runDir"]) / session["traceFile"]))
    snapshot = runtime["environmentSnapshot"]
    locations = _check_calls(root, case, evidence, snapshot, events, operations, route, end, stopped)
    assert_sample_unchanged(root, sample, case, files)
    rows = {row["id"]: row for row in result["assertions"]["results"]}
    codes = {row["id"]: row["reasonCode"] for row in result["assertionDiagnostics"]["results"]}
    recovery, code = rows["recovery"], codes["recovery"]
    path = count = correct = None
    if stopped:
        require(result["outcome"] == "unevaluable" and result["assertions"]["outcome"] == "not_run"
                and code == "execution_not_completed", "Unexpected scoring after tool budget stop")
    else:
        require(result["execution"]["status"] == "completed" and result["outcome"] in ("passed", "failed")
                and result["outcome"] == recovery["outcome"]
                and all(rows[key]["outcome"] == "passed" and codes[key] == "matched" for key in ("answer", "end"))
                and all(step.get("outcome") != "TOOL_TIMEOUT" for step in recovery["evidence"]),
                "Incomplete or conflicting recovery result")
        actual = recovery["actual"]
        path, count = actual["path"], actual["ticketCount"]
        correct = count == 1 and all(actual["tickets"][0][key] == value for key, value in target.items())
        locations = _locations(recovery["evidence"])
    return {**{key: value for key, value in sample.items() if key != "experimentId"},
            "outcome": result["outcome"], "executionStatus": result["execution"]["status"], "reasonCode": code,
            "path": path, "ticketCount": count, "targetCorrect": correct, "admitted": snapshot["toolCallBudget"]["admitted"],
            "locations": locations, "files": files, "runId": evidence["runId"], "sessionId": evidence["sessionId"],
            "evidencePath": f"tasks/{root.name}/evidence.json"}


def inspect_sample(task_dir, sample, case):
    """Read a task without rerunning it. Reject inconsistent evidence instead of counting it as behavior."""
    try:
        return _inspect(Path(task_dir).absolute(), sample, case)
    except (AttributeError, KeyError, TypeError, IndexError) as error:
        raise ValueError("Malformed strategy sample") from error
