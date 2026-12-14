"""Bind one archived evaluation to its input bytes and project a local blind card."""
import hashlib
from pathlib import Path
import re

from .archive_paths import _is_link, _member
from .assertion_comparison import _file_digest, _read_input
from .candidate_source import _check_runtime, _dependency
from .diagnostics import OUTCOMES
from .environment import snapshot_digest
from .evaluate import _assertion_identity, assertion_outcome, evaluate, text_of
from .formats import fields, load_json, nonempty, parse_json, require, validate_case, validate_evidence, validate_file_map
from .ticket_recovery import verify_ticket_history


def _plain(path):
    path = Path(path).absolute()
    require(".." not in path.parts and not any(_is_link(p) for p in (path, *path.parents)),
            "Calibration paths cannot contain links, junctions or parent traversal")
    return path.resolve()


def _file(path):
    require(path.is_file() and path.stat().st_nlink == 1, "Expected a single unlinked calibration file")
    return path


def _check_completion(runtime):
    # Older reports omit some process facts. Reject conflicts in the ones they do supply.
    host, supervisor = runtime.get("host", {}), runtime.get("supervisor", {})
    protocol = host.get("protocol", {})
    require(isinstance(supervisor, dict) and runtime.get("error") is None
            and runtime.get("adapterProcessStarted", True) is True
            and supervisor.get("intervention") is None and supervisor.get("protocolError") is None
            and host.get("intervention") is None and host.get("error") is None and host.get("signal") is None
            and host.get("childClosed", True) is True and host.get("forceStopped", False) is False
            and all(type(code) is int and code == 0 for code in
                    (supervisor.get("adapterExitCode", 0), host.get("exitCode", 0)))
            and protocol.get("valid", True) is True
            and protocol.get("turnEndReason", {"kind": "completed"}) == {"kind": "completed"},
            "Runtime contradicts completed execution")


def index_sources(index_path, root):
    """Resolve a legacy list under an explicit root. The index never supplies absolute paths."""
    root = _plain(root)
    rows = load_json(_file(_plain(index_path)))
    require(root.is_dir() and isinstance(rows, list) and rows, "Expected a nonempty calibration index")
    ids, tasks, result = set(), set(), []
    for row in rows:
        fields(row, ("id", "caseRunId", "source", "sourceFiles"))
        files = row["sourceFiles"]
        require(nonempty(row["id"]) and row["id"] not in ids and nonempty(row["caseRunId"])
                and row["caseRunId"] not in tasks and isinstance(files, dict) and len(files) in (6, 7),
                "Duplicate or incomplete calibration source")
        ids.add(row["id"])
        tasks.add(row["caseRunId"])
        paths = {}
        for name, digest in files.items():
            path = _file(_dependency(root, _member(name)))
            require(isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest),
                    "Invalid calibration index digest")
            paths[str(path)] = digest
        evidence = [path for path in paths if Path(path).name == "evidence.json"]
        require(len(evidence) == 1, "Expected exactly one indexed evidence file")
        item = {**row, "evidencePath": evidence[0], "sourceFiles": paths}
        _capture(evidence[0], indexed=item)
        result.append(item)
    return result


def _capture(evidence_path, *, indexed=None):
    path = _plain(evidence_path)
    require(path.name == "evidence.json", "Expected a calibration evidence.json")
    root, hashes = path.parent, {}

    def read(name):
        return _read_input(_file(_dependency(root, name)), hashes)

    case = validate_case(read("case.json"))
    evidence = validate_evidence(read("evidence.json"), case)
    saved = read("evaluation.json")
    require(all(evidence[key] for key in ("runId", "sessionId", "runDir")),
            "Missing recording identity")
    for key in ("runtimeReport", "runDir"):
        if key in evidence:
            _member(evidence[key].replace("\\", "/"))
    runtime = {}
    if "runtimeReport" in evidence:
        runtime = read(evidence["runtimeReport"])
        # The candidate completion gate is inapplicable to interrupted tasks.
        _check_runtime(runtime, evidence, stateful=False)
        if evidence["execution"]["status"] == "completed":
            _check_completion(runtime)
        elif evidence["execution"]["status"] == "budget_exceeded":
            supervisor, host = runtime.get("supervisor", {}), runtime.get("host", {})
            require(isinstance(supervisor, dict) and (supervisor.get("intervention") or host.get("intervention"))
                    == "tool_budget", "Runtime does not confirm the budget stop")
    run = _dependency(root, evidence["runDir"])
    require(run.is_dir() and run != root, "Expected a recording subdirectory")
    trace = run / (hashlib.sha256(evidence["sessionId"].encode()).hexdigest() + ".jsonl")
    status = trace.with_suffix(".status.json")
    members = {p.name for p in run.iterdir() if p.name.endswith((".jsonl", ".status.json", ".tmp"))}
    require(members == {trace.name, status.name}, "Expected one recording without pending files")
    manifest = run / "run.json"
    run_info, status_info = read(manifest), read(status)
    require(isinstance(run_info, dict) and isinstance(status_info, dict) and all(
            type(run_info.get(k)) is int for k in ("formatVersion", "runManifestFormatVersion", "statusFormatVersion"))
            and type(status_info.get("statusFormatVersion")) is int and status_info.get("traceFile") == trace.name
            and run_info.get("runId") == status_info.get("runId") == evidence["runId"]
            and status_info.get("sessionId") == evidence["sessionId"], "Mismatched recording metadata")
    hashes[str(trace)] = _file_digest(_file(_dependency(root, trace)))
    require(hashes[str(trace)] is not None, "Missing calibration trace")
    if indexed is not None:
        # Historical indexes omitted run.json. Bind it now without pretending it was pinned then.
        legacy = {k: v for k, v in hashes.items() if k != str(manifest)}
        require(indexed["evidencePath"] == str(path) and indexed["source"] == evidence["source"]
                and indexed["caseRunId"] == evidence["caseRunId"] and "runtimeReport" in evidence
                and indexed["sourceFiles"] in (legacy, hashes), "Calibration index disagrees with source")
    binding = {key: evidence[key] for key in ("caseRunId", "runId", "sessionId", "source")}
    binding.update(evidencePath=str(path), files={Path(p).relative_to(root).as_posix(): h
                                                 for p, h in sorted(hashes.items())})
    return binding, case, evidence, saved, runtime, trace


def assert_unchanged(binding):
    """Recheck membership and all original bytes, including the recording manifest."""
    require(_capture(binding["evidencePath"])[0] == binding, "Calibration source changed")


def _check_identity(result, case, evidence, trace, digest):
    # Never follow absolute paths saved on a different machine. Match identities and rules,
    # preserving historical scores even when today's evaluator would score differently.
    require(isinstance(result, dict) and type(result.get("evaluationFormatVersion")) is int
            and result["evaluationFormatVersion"] == evidence["evidenceFormatVersion"]
            and snapshot_digest(result.get("case")) == snapshot_digest(case)
            and all(snapshot_digest(result.get(k)) == snapshot_digest(evidence.get(k)) for k in
                    ("caseRunId", "caseId", "source", "batchId", "configuration", "budgetEnforcement"))
            and isinstance(result.get("association"), dict)
            and all(result["association"].get(k) == evidence[k] for k in ("runId", "sessionId")),
            "Calibration evaluation identity or case mismatch")
    assertions = result.get("assertions")
    require(isinstance(assertions, dict) and assertions.get("outcome") in OUTCOMES
            and result.get("outcome") in ("passed", "failed", "unevaluable")
            and isinstance(result.get("recording"), dict)
            and result["recording"].get("outcome") in ("complete", "invalid", "unverified")
            and isinstance(result.get("execution"), dict)
            and result["execution"].get("status") in (evidence["execution"]["status"], "unknown")
            and result["execution"].get("reportedStatus", result["execution"].get("status"))
            == evidence["execution"]["status"], "Missing or invalid archived evaluation")
    require(all(snapshot_digest(result["execution"].get(k)) == snapshot_digest(evidence["execution"].get(k))
                for k in ("exitCode", "signal")), "Archived execution differs from evidence")
    inspection = result["recording"].get("inspection")
    if result["recording"]["outcome"] == "complete":
        require(isinstance(inspection, dict) and inspection.get("outcome") == "complete"
                and type(inspection.get("exitCode")) is int and inspection["exitCode"] == 0
                and isinstance(inspection.get("runManifest", {}), dict)
                and inspection.get("runManifest", {}).get("outcome", "complete") == "complete",
                "Complete recording lacks a successful inspection")
    if inspection is not None:
        sessions = inspection.get("sessions") if isinstance(inspection, dict) else None
        require(isinstance(sessions, list) and len(sessions) == 1 and isinstance(sessions[0], dict)
                and sessions[0].get("sessionId") == evidence["sessionId"]
                and (result["recording"]["outcome"] != "complete" or sessions[0].get("outcome") == "complete")
                and sessions[0].get("traceFile") == trace.name and sessions[0].get("sha256") == digest,
                "Calibration recording differs from the evaluated trace")
    rows = assertions.get("results")
    require(isinstance(rows, list) and len(rows) == len(case["assertions"]) and all(
            isinstance(row, dict) and row.get("outcome") in OUTCOMES
            and _assertion_identity(row) == _assertion_identity(rule)
            for row, rule in zip(rows, case["assertions"])), "Calibration assertion identity mismatch")
    ran = result["execution"]["status"] == "completed" and result["recording"]["outcome"] == "complete"
    aggregate = assertion_outcome(rows) if ran else "not_run"
    require((ran or all(row["outcome"] == "not_run" for row in rows))
            and assertions["outcome"] == aggregate
            and result["outcome"] == (aggregate if aggregate in ("passed", "failed") else "unevaluable"),
            "Inconsistent archived evaluation outcomes")


def _snapshot(case, evidence, runtime, recorded_calls, results):
    if "environmentSnapshotSha256" not in evidence:
        return {"status": "missing"}
    snapshot = runtime.get("environmentSnapshot")
    budget = {k: v for k, v in case["budget"].items() if k != "timeoutSeconds"}
    require(isinstance(snapshot, dict) and snapshot_digest(snapshot) == evidence["environmentSnapshotSha256"]
            and type(snapshot.get("environmentSnapshotFormatVersion")) is int
            and snapshot["environmentSnapshotFormatVersion"] == 1 and type(snapshot.get("complete")) is bool
            and all(snapshot.get(k) == evidence[k] for k in ("caseRunId", "runId", "sessionId"))
            and snapshot.get("environmentSha256") == snapshot_digest(case["environment"])
            and snapshot_digest(snapshot.get("toolBudget")) == snapshot_digest(budget),
            "Calibration snapshot is missing, changed or mismatched")
    validate_file_map(snapshot.get("files"), "Calibration snapshot files")
    view = {"status": "complete" if snapshot["complete"] else "incomplete", "files": snapshot["files"]}
    if "maxToolCalls" in budget:
        calls = snapshot.get("toolCallBudget")
        fields(calls, ("toolCallBudgetFormatVersion", "limit", "admitted", "rejected", "exhausted"))
        stopped = evidence["execution"]["status"] == "budget_exceeded"
        require(type(calls["toolCallBudgetFormatVersion"]) is int and calls["toolCallBudgetFormatVersion"] == 1
                and all(type(calls[k]) is int and calls[k] >= 0 for k in ("limit", "admitted", "rejected"))
                and calls["admitted"] <= calls["limit"] == budget["maxToolCalls"]
                and calls["exhausted"] is stopped and bool(calls["rejected"]) == stopped
                and (not stopped or not snapshot["complete"] and calls["admitted"] == calls["limit"])
                and isinstance(runtime.get("supervisor"), dict)
                and snapshot_digest(runtime["supervisor"].get("toolCallBudget")) == snapshot_digest(calls),
                "Inconsistent calibration budget")
        view["toolCallBudget"] = {k: calls[k] for k in ("limit", "admitted", "rejected", "exhausted")}
    if "ticketService" in case["environment"].get("stateful", {}):
        # Budget refusals are visible to a reviewer but were never executed by the service.
        admitted = {}
        for key, (event, args) in recorded_calls.items():
            if key not in results and not snapshot["complete"]:
                continue
            if "toolCallBudget" in view and view["toolCallBudget"]["exhausted"] and key in results:
                message = results[key]["data"]["message"]
                target = args.get("key", event["data"]["name"])
                if message["isError"] and text_of(message) == f"Error: TOOL_CALL_LIMIT_EXCEEDED: {target}":
                    continue
            admitted[key] = (event, args)
        history = {"calls": admitted, "results": results, "environmentSnapshot": snapshot}
        view["tickets"] = verify_ticket_history(history, case["environment"], [], text_of)["tickets"]
    return view


def _events(trace, task_input):
    calls, results, events, users = {}, {}, [], []
    with trace.open(encoding="utf-8") as stream:
        for line in stream:
            row = parse_json(line)
            require(type(row["formatVersion"]) is int, "Invalid trace version")
            event = row["event"]
            kind, seq, data = event["type"], event["seq"], event.get("data")
            require(type(seq) is int, "Invalid recorded sequence")
            item = {"seq": seq, "type": kind}
            if kind == "user/message" and data.get("source", {}).get("kind") == "user":
                users.append((seq, text_of(data)))
                continue
            if kind == "tool/call":
                key = data["callId"]
                require(nonempty(key) and key not in calls and nonempty(data["name"])
                        and isinstance(data["arguments"], str), "Invalid or duplicate tool call")
                args = parse_json(data["arguments"])
                fields(args, (), ("path", "file_path", "pattern", "destination", "oldText", "newText",
                                  "content", "key", "title"))
                require(all(isinstance(v, str) for v in args.values()), "Unsupported tool arguments")
                calls[key] = (event, args)
                item.update(name=data["name"], arguments=args)
            elif kind == "tool/result":
                msg = data["message"]
                key = msg["toolCallId"]
                require(nonempty(key) and key in calls and key not in results and type(msg["isError"]) is bool,
                        "Orphan or duplicate tool result")
                results[key] = event
                item.update(callSeq=calls[key][0]["seq"], isError=msg["isError"], text=text_of(msg))
                require(msg["content"] and all(block.get("type") == "text" for block in msg["content"]),
                        "Unsupported non-text tool result")
            elif kind == "assistant/message":
                text = text_of(data["message"])
                if not text:
                    continue
                item.update(text=text)
            elif kind == "turn/end":
                require(nonempty(data["reason"]["kind"]), "Invalid recorded end")
                item.update(kind=data["reason"]["kind"])
            else:
                continue
            events.append(item)
    require(len(users) == 1 and users[0][1] == task_input and events and users[0][0] < events[0]["seq"]
            and events[-1]["type"] == "turn/end" and all(e["type"] != "turn/end" for e in events[:-1]),
            "Calibration trace does not represent one matching task")
    return events, calls, results


def read_sample(evidence_path, *, indexed=None):
    """Return independent source binding, blind card, saved evaluation and offline re-evaluation."""
    binding, case, evidence, saved, runtime, trace = _capture(evidence_path, indexed=indexed)
    path = Path(binding["evidencePath"])
    digest = binding["files"][trace.relative_to(path.parent).as_posix()]
    _check_identity(saved, case, evidence, trace, digest)
    fresh = evaluate(path.with_name("case.json"), path)
    _check_identity(fresh, case, evidence, trace, digest)
    require(fresh["recording"]["outcome"] == "complete", "Calibration requires a verified recording")
    try:
        events, calls, results = _events(trace, case["input"])
        card = {"input": case["input"], "initialFiles": case["environment"]["files"],
                "executionStatus": fresh["execution"]["status"], "recordingOutcome": fresh["recording"]["outcome"],
                "events": events, "snapshot": _snapshot(case, evidence, runtime, calls, results)}
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError("Invalid calibration event or snapshot") from error
    assert_unchanged(binding)
    return binding, card, saved, fresh
