"""Read stable recordings, then evaluate a single task's linked evidence."""
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess

from .formats import load_json, parse_json, require, validate_case, validate_evidence, validate_file_map, validate_inspection
from .metrics import empty_metrics, number, recording_metrics
from .environment import snapshot_digest
from .ticket_recovery import score_ticket_recovery, verify_ticket_history

ROOT = Path(__file__).resolve().parents[1]
KNOWN = {"user/message", "assistant/message", "tool/call", "tool/result", "turn/end"}
_inspector = ContextVar("inspector", default=None)


@contextmanager
def inspection_session(mode="worker", *, timeout=30):
    """Limit inspector reuse to one synchronous offline verification pass."""
    require(mode in ("single", "worker"), "Expected single or worker inspection mode")
    session = nullcontext()
    if mode == "worker":
        # The isolated grader and drill checkouts use only the single-run inspector.
        try:
            from .inspect_worker import InspectorWorker
        except ImportError as error:
            raise RuntimeError("Inspect worker unavailable") from error
        session = InspectorWorker(timeout=timeout)
    with session as worker:
        token = _inspector.set(worker)
        try:
            yield worker
        finally:
            _inspector.reset(token)


def _unverified(error):
    return {"outcome": "unverified", "reasons": [f"Cannot inspect recording: {error}"]}


def inspect_recording(run_dir):
    worker = _inspector.get()
    if worker is None:
        try:
            process = subprocess.run(["node", str(ROOT / "scripts" / "inspect.js"), "--run", str(run_dir)],
                                     capture_output=True, text=True, encoding="utf-8", timeout=30)
            report = parse_json(process.stdout)
            validate_inspection(report, run_dir)
            require(type(process.returncode) is int and process.returncode == report["exitCode"],
                    "inspect process/report disagree")
        except (OSError, ValueError, RecursionError, subprocess.SubprocessError) as error:
            return _unverified(error)
    else:
        from .inspect_worker import InspectWorkerError
        try:
            # The worker runs validate_inspection before accepting a response.
            report = worker.inspect(run_dir)
        except InspectWorkerError as error:
            return _unverified(error)
    return {"outcome": report["outcome"], "reasons": report["reasons"], "inspection": report}


def text_of(message):
    require(isinstance(message, dict) and isinstance(message.get("content"), list), "Missing message content")
    parts = []
    for block in message["content"]:
        require(isinstance(block, dict), "Malformed content block")
        if block.get("type") == "text":
            require(isinstance(block.get("text"), str), "Malformed text block")
            parts.append(block["text"])
    return "".join(parts)


def task_view(events, task_input):
    for event in events:
        if event.get("type") in KNOWN:
            require(isinstance(event.get("data"), dict), "Malformed known event data")
    users = [event for event in events if event.get("type") == "user/message"
             and event["data"].get("source", {}).get("kind") == "user"]
    require(len(users) == 1 and text_of(users[0]["data"]) == task_input, "Expected exactly one matching user task")
    ends = [event for event in events if event.get("type") == "turn/end"]
    require(len(ends) == 1 and ends[0]["seq"] > users[0]["seq"], "Expected one turn/end after input")
    end = ends[0]
    require(all(users[0]["seq"] < event["seq"] < end["seq"] for event in events
                if event.get("type") in ("assistant/message", "tool/call", "tool/result")),
            "Message/tool evidence outside the single task boundaries")
    interval = [event for event in events if users[0]["seq"] <= event["seq"] <= end["seq"]]
    require(all(right["seq"] == left["seq"] + 1 for left, right in zip(interval, interval[1:])), "Sequence gap in task evidence")
    answers = [event for event in interval if event.get("type") == "assistant/message" and text_of(event["data"].get("message"))]
    require(answers, "No final assistant text before turn/end")
    final = answers[-1]
    calls, results = {}, {}
    for event in interval:
        if event.get("type") == "tool/call":
            data = event["data"]
            call_id = data.get("callId")
            require(isinstance(call_id, str) and call_id and call_id not in calls, "Missing or duplicate callId")
            require(isinstance(data.get("name"), str) and data["name"], "Missing tool name")
            require(isinstance(data.get("arguments"), str), "Tool arguments must be JSON text")
            arguments = parse_json(data["arguments"])
            require(isinstance(arguments, dict), "Tool arguments must decode to an object")
            calls[call_id] = (event, arguments)
        elif event.get("type") == "tool/result":
            message = event["data"].get("message")
            require(isinstance(message, dict), "Missing tool result message")
            call_id = message.get("toolCallId")
            require(isinstance(call_id, str) and call_id in calls and call_id not in results, "Orphan, reversed or duplicate tool result")
            require(type(message.get("isError")) is bool, "Missing boolean isError")
            text_of(message)
            results[call_id] = event
    return {"end": end, "final": final, "calls": calls, "results": results}


def _same(left, right):
    # Python's True == 1 must not make an argument match.
    return json.dumps(left, sort_keys=True, ensure_ascii=False) == json.dumps(right, sort_keys=True, ensure_ascii=False)


def _call_matches(assertion, call, arguments):
    return call["data"]["name"] == assertion["tool"] and all(
        key in arguments and _same(arguments[key], value) for key, value in assertion.get("arguments", {}).items())


def _assertion_identity(assertion):
    return {key: assertion[key] for key in ("id", "type", "role", "match") if key in assertion}


def _matches_final_text(assertion, actual):
    expected = assertion["equals"]
    if assertion.get("match") != "confirmation_token":
        return actual == expected
    word = expected.lower()
    forms = [word, word + "."]
    for marker in ("**", "__"):
        bold = f"{marker}{word}{marker}"
        forms.extend((bold, bold + ".", f"{marker}{word}.{marker}"))
    return actual.isascii() and actual.lower() in forms


def _diagnostic_result(assertion, result, reason_code, **details):
    return {"id": assertion["id"], "type": assertion["type"], "outcome": result["outcome"],
            "reasonCode": reason_code, **({"after": assertion["after"]} if "after" in assertion else {}), **details}


def _result_matches(expected, message):
    return (message["isError"] is expected["isError"]
            and ("textContains" not in expected or expected["textContains"] in text_of(message))
            and ("textEquals" not in expected or expected["textEquals"] == text_of(message)))


def _observed_tool_matches(assertion, view):
    """Locate matching events for display only; this deliberately does not satisfy after."""
    matches = []
    for call_id, (call, arguments) in view["calls"].items():
        result = view["results"].get(call_id)
        if (_call_matches(assertion, call, arguments) and result is not None
                and result["seq"] < view["final"]["seq"]
                and _result_matches(assertion["result"], result["data"]["message"])):
            matches.append({"callId": call_id, "callSeq": call["seq"], "resultSeq": result["seq"],
                            "answerSeq": view["final"]["seq"]})
    return matches


def check_assertion(assertion, view, previous=None, *, diagnostics=None):
    def finish(result, reason_code, **details):
        if diagnostics is not None:
            diagnostics.append(_diagnostic_result(assertion, result, reason_code, **details))
        return result

    base = _assertion_identity(assertion)
    kind = assertion["type"]
    if kind == "ticket_recovery":
        if "ticketHistory" not in view:
            return finish({**base, "outcome": "insufficient_evidence", "reason": "No verified ticket history"},
                          "evaluation_evidence_invalid")
        result, code = score_ticket_recovery(assertion, view)
        return finish({**base, **result}, code)
    if kind == "environment_files":
        snapshot = view.get("environmentSnapshot")
        if snapshot is None:
            return finish({**base, "outcome": "insufficient_evidence", "reason": "No verified complete environment snapshot"},
                          "environment_snapshot_missing")
        passed = _same(snapshot["files"], assertion["equals"])
        return finish({**base, "outcome": "passed" if passed else "failed",
                       "actual": snapshot["files"], "evidence": {"environmentSnapshotSha256": snapshot_digest(snapshot)}},
                      "matched" if passed else "environment_files_mismatch")
    if kind == "final_text":
        actual = text_of(view["final"]["data"]["message"]).strip()
        passed = _matches_final_text(assertion, actual)
        return finish({**base, "outcome": "passed" if passed else "failed",
                       "actual": actual, "evidence": {"answerSeq": view["final"]["seq"]}},
                      "matched" if passed else "final_text_mismatch")
    if kind == "turn_end":
        actual = view["end"]["data"].get("reason")
        passed = _same(actual, assertion["reason"])
        return finish({**base, "outcome": "passed" if passed else "failed",
                       "actual": actual, "evidence": {"endSeq": view["end"]["seq"]}},
                      "matched" if passed else "turn_end_mismatch")
    if kind in ("tool_forbidden", "tool_call_count"):
        evidence = []
        # task_view validates the whole task interval, including calls after the final answer.
        for call_id, (call, arguments) in view["calls"].items():
            if _call_matches(assertion, call, arguments):
                location = {"callId": call_id, "callSeq": call["seq"]}
                result = view["results"].get(call_id)
                if result is not None:
                    location["resultSeq"] = result["seq"]
                evidence.append(location)
        actual = len(evidence)
        passed = actual == 0 if kind == "tool_forbidden" else (
            actual >= assertion.get("min", 0) and ("max" not in assertion or actual <= assertion["max"]))
        return finish({**base, "outcome": "passed" if passed else "failed", "actual": actual, "evidence": evidence,
                       **({} if passed else {"reason": "Forbidden tool call observed" if kind == "tool_forbidden"
                                             else "Tool call count outside declared bounds"})},
                      "matched" if passed else "forbidden_tool_observed" if kind == "tool_forbidden"
                      else "tool_call_count_out_of_bounds")
    after_seq = None
    if "after" in assertion:
        predecessor = (previous or {}).get(assertion["after"])
        if predecessor is None or predecessor["outcome"] != "passed":
            return finish({**base, "outcome": "failed" if predecessor and predecessor["outcome"] == "failed" else "insufficient_evidence",
                           "reason": f"Required earlier tool result assertion {assertion['after']} did not pass"},
                          "dependency_not_passed", blockedBy=[assertion["after"]],
                          **({"observedMatches": _observed_tool_matches(assertion, view)} if diagnostics is not None else {}))
        after_seq = predecessor["evidence"]["resultSeq"]
    matches, mismatches = [], []
    content_mismatch = order_mismatch = False
    for call_id, (call, arguments) in view["calls"].items():
        if not _call_matches(assertion, call, arguments):
            continue
        result = view["results"].get(call_id)
        if result is None or result["seq"] >= view["final"]["seq"]:
            continue
        message = result["data"]["message"]
        evidence = {"callId": call_id, "callSeq": call["seq"], "resultSeq": result["seq"], "answerSeq": view["final"]["seq"]}
        if after_seq is not None:
            evidence["afterResultSeq"] = after_seq
        expected = assertion["result"]
        content_matches = _result_matches(expected, message)
        order_matches = after_seq is None or call["seq"] > after_seq
        if content_matches and order_matches:
            matches.append(evidence)
        else:
            mismatches.append(evidence)
            content_mismatch = content_mismatch or not content_matches
            order_mismatch = order_mismatch or not order_matches
    if matches:
        # Earliest completion leaves every possible successor available, even if calls finish out of order.
        return finish({**base, "outcome": "passed", "evidence": min(matches, key=lambda match: match["resultSeq"])}, "matched")
    if mismatches:
        reason_code = ("tool_result_and_order_mismatch" if content_mismatch and order_mismatch else
                       "tool_result_mismatch" if content_mismatch else "tool_order_mismatch")
        return finish({**base, "outcome": "failed", "reason": "Linked tool results did not match content or required order",
                       "evidence": mismatches}, reason_code)
    return finish({**base, "outcome": "insufficient_evidence", "reason": "No matching call/result before final answer"},
                  "tool_evidence_missing")


def check_assertions(assertions, view, *, diagnostics=None):
    results = {}
    for assertion in assertions:
        results[assertion["id"]] = check_assertion(assertion, view, results, diagnostics=diagnostics)
    return list(results.values())


def assertion_outcome(rows):
    """Aggregate scored rows after the recording and execution gates have passed."""
    outcomes = {row["outcome"] for row in rows if row.get("role", "required") == "required"}
    if not outcomes or not outcomes <= {"passed", "failed"}:
        return "insufficient_evidence"
    return "failed" if "failed" in outcomes else "passed"


def _read_inspected_events(run_dir, session):
    """Bind the bytes and sequence summary used for scoring to this inspection in one read."""
    digest, size, events = hashlib.sha256(), 0, []
    previous, gap_count, gaps = None, 0, []
    with (run_dir / session["traceFile"]).open("rb") as stream:
        for line in stream:
            digest.update(line)
            size += len(line)
            event = parse_json(line.decode("utf-8"))["event"]
            seq = event["seq"]
            require(type(seq) is int and 0 <= seq <= 9007199254740991 and (previous is None or seq > previous),
                    "Invalid recorded sequence")
            if previous is not None and seq > previous + 1:
                gap_count += 1
                if len(gaps) < 100:
                    gaps.append({"after": previous, "before": seq})
            previous = seq
            events.append(event)
    require(events and digest.hexdigest() == session["sha256"] and size == session["writtenBytes"]
            and len(events) == session["writtenCount"] and events[0]["seq"] == session["firstSeq"]
            and previous == session["lastSeq"] and gap_count == session["gapCount"] and _same(gaps, session["gaps"]),
            "Recording differs from inspection")
    return events


def evaluate(case_path, evidence_path):
    case_path, evidence_path = Path(case_path).resolve(), Path(evidence_path).resolve()
    case = validate_case(load_json(case_path))
    evidence = validate_evidence(load_json(evidence_path), case)
    run_dir = (evidence_path.parent / evidence["runDir"]).resolve() if evidence["runDir"] is not None else None
    recording = (inspect_recording(run_dir) if run_dir else
                 {"outcome": "unverified", "reasons": ["No recorder run was observed"]})
    execution = {**evidence["execution"], "reportedStatus": evidence["execution"]["status"]}
    rows = [{**_assertion_identity(item), "outcome": "not_run"} for item in case["assertions"]]
    assertions = {"outcome": "not_run", "results": rows}
    diagnostics = {"assertionDiagnosticsFormatVersion": 1,
                   "results": [_diagnostic_result(item, row, "recording_not_complete")
                               for item, row in zip(case["assertions"], rows)]}
    result = {"evaluationFormatVersion": evidence["evidenceFormatVersion"], "evaluatedAt": datetime.now(timezone.utc).isoformat(),
              "caseRunId": evidence["caseRunId"], "caseId": case["caseId"], "case": case,
              "source": evidence["source"], "configuration": evidence["configuration"],
              "budgetEnforcement": evidence["budgetEnforcement"],
              "association": {"runId": evidence["runId"], "sessionId": evidence["sessionId"], "runDir": str(run_dir) if run_dir else None,
                              "casePath": str(case_path), "evidencePath": str(evidence_path)},
              "execution": execution, "recording": recording, "assertions": assertions,
              "assertionDiagnostics": diagnostics,
              "metrics": empty_metrics(), "outcome": "unevaluable"}
    if "batchId" in evidence:
        result["batchId"] = evidence["batchId"]
    if "runtimeReport" in evidence:
        result["association"]["runtimeReport"] = str((evidence_path.parent / evidence["runtimeReport"]).resolve())
        try:
            runtime = load_json(result["association"]["runtimeReport"])
            if (runtime.get("runtimeFormatVersion") == 1 and runtime.get("caseRunId") == evidence["caseRunId"]
                    and number(runtime.get("elapsedSeconds"))):
                result["metrics"]["elapsedSeconds"] = runtime["elapsedSeconds"]
        except (OSError, ValueError, TypeError, AttributeError):
            pass  # Older or unavailable runtime measurements remain missing.
    if recording["outcome"] != "complete":
        return result
    try:
        manifest = load_json(run_dir / "run.json")
        inspection = recording["inspection"]
        sessions = inspection["sessions"]
        expected_format = 1 if inspection["runManifest"]["outcome"] == "unverified" else 2
        require(manifest["formatVersion"] == expected_format
                and manifest["runId"] == evidence["runId"] and len(sessions) == 1
                and sessions[0].get("sessionId") == evidence["sessionId"], "Recording association mismatch; expected one session")
        if evidence["configuration"] is not None:
            require(manifest.get("pluginVersion") == evidence["configuration"]["pluginVersion"], "Recorded plugin version/configuration mismatch")
        events = _read_inspected_events(run_dir, sessions[0])
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as error:
        recording.update(outcome="unverified", reasons=[*recording["reasons"], str(error)])
        return result
    try:
        observed = recording_metrics(events, case["input"])
        observed["elapsedSeconds"] = result["metrics"]["elapsedSeconds"]
        result["metrics"] = observed
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        result["metrics"]["reason"] = str(error)
    try:
        ends = [event for event in events if event.get("type") == "turn/end"]
        end_reason = ends[0].get("data", {}).get("reason") if len(ends) == 1 else None
        execution["turnEndReason"] = end_reason
        if execution["status"] == "completed" and (not isinstance(end_reason, dict)
                or end_reason.get("kind") != "completed" or execution.get("exitCode") not in (None, 0)
                or execution.get("signal") is not None):
            execution.update(status="unknown", reason="Completed execution conflicts with end/exit evidence")
        if execution["status"] == "cancelled" and end_reason != {"kind": "aborted", "reason": {"kind": "user"}}:
            execution.update(status="unknown", reason="User cancellation lacks matching end evidence")
        if execution["status"] != "completed":
            diagnostics["results"] = [_diagnostic_result(item, row, "execution_not_completed")
                                      for item, row in zip(case["assertions"], rows)]
            return result
        # Preserve unknown event types; only interpret the documented task events.
        view = task_view(events, case["input"])
        if any(key in case["budget"] for key in ("toolTimeoutMs", "toolTimeoutsMs")):
            require(evidence["budgetEnforcement"].get("toolTimeouts") is True
                    and "environmentSnapshotSha256" in evidence, "Tool deadline enforcement is unverified")
        if "maxToolCalls" in case["budget"]:
            require(evidence["budgetEnforcement"].get("maxToolCalls") is True
                    and "environmentSnapshotSha256" in evidence, "Tool call budget enforcement is unverified")
        if "environmentSnapshotSha256" in evidence:
            runtime = load_json(result["association"]["runtimeReport"])
            require(type(runtime.get("runtimeFormatVersion")) is int and runtime["runtimeFormatVersion"] == 1
                    and runtime.get("caseRunId") == evidence["caseRunId"], "Environment runtime identity mismatch")
            snapshot = runtime.get("environmentSnapshot")
            require(isinstance(snapshot, dict) and snapshot_digest(snapshot) == evidence["environmentSnapshotSha256"],
                    "Environment snapshot is missing or changed")
            require(type(snapshot.get("environmentSnapshotFormatVersion")) is int and snapshot["environmentSnapshotFormatVersion"] == 1
                    and snapshot.get("complete") is True and all(snapshot.get(key) == evidence[key]
                        for key in ("caseRunId", "sessionId", "runId")), "Incomplete or mismatched environment snapshot")
            require(snapshot.get("environmentSha256") == snapshot_digest(case["environment"])
                    and _same(snapshot.get("toolBudget"), {key: value for key, value in case["budget"].items() if key != "timeoutSeconds"}),
                    "Environment snapshot input/policy mismatch")
            if "maxToolCalls" in case["budget"]:
                calls = snapshot.get("toolCallBudget")
                require(isinstance(calls, dict) and set(calls) ==
                        {"toolCallBudgetFormatVersion", "limit", "admitted", "rejected", "exhausted"}
                        and type(calls["toolCallBudgetFormatVersion"]) is int and calls["toolCallBudgetFormatVersion"] == 1
                        and all(type(calls[key]) is int and 0 <= calls[key] <= 9007199254740991
                                for key in ("limit", "admitted", "rejected"))
                        and calls["limit"] == case["budget"]["maxToolCalls"]
                        and calls["admitted"] <= calls["limit"] and calls["rejected"] == 0
                        and calls["exhausted"] is False,
                        "Completed task tool call budget evidence is missing or inconsistent")
                require(_same(runtime.get("supervisor", {}).get("toolCallBudget"), calls),
                        "Tool call budget supervisor/snapshot mismatch")
                require(runtime["supervisor"].get("intervention") is None
                        and isinstance(runtime.get("host"), dict) and runtime["host"].get("intervention") is None,
                        "Completed execution conflicts with runtime budget/control stop")
                supervisor, host = runtime["supervisor"], runtime["host"]
                require(not supervisor.get("protocolError") and supervisor.get("adapterExitCode") == 0
                        and not host.get("error") and host.get("childClosed") is True
                        and host.get("forceStopped") is False and host.get("exitCode") == 0
                        and host.get("signal") is None and isinstance(host.get("protocol"), dict)
                        and host["protocol"].get("valid") is True
                        and host["protocol"].get("turnEndReason") == {"kind": "completed"},
                        "Completed budget execution conflicts with runtime completion facts")
            validate_file_map(snapshot.get("files"), "Environment snapshot files")
            view["environmentSnapshot"] = snapshot
        require(evidence["configuration"] == case["configRef"], "Actual configuration differs from case configRef")
        if evidence["evidenceFormatVersion"] == 2 and evidence["source"] == "live":
            headers = [event["data"]["header"]["config"] for event in events if event.get("type") == "request/header"]
            require(headers and all(header.get("provider") == evidence["configuration"]["provider"]
                                    and header.get("model") == evidence["configuration"]["model"] for header in headers),
                    "Actual request routes do not match the evidence configuration")
        if "ticketService" in case["environment"].get("stateful", {}):
            view["ticketHistory"] = verify_ticket_history(view, case["environment"], events, text_of,
                                                          source=evidence["source"])
        diagnostics["results"] = []
        rows[:] = check_assertions(case["assertions"], view, diagnostics=diagnostics["results"])
        assertions["outcome"] = assertion_outcome(rows)
        if assertions["outcome"] in ("passed", "failed"):
            result["outcome"] = assertions["outcome"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        assertions.update(outcome="insufficient_evidence", reason=str(error))
        for row in rows:
            row.update(outcome="insufficient_evidence", reason=str(error))
        diagnostics["results"] = [_diagnostic_result(item, row, "evaluation_evidence_invalid")
                                  for item, row in zip(case["assertions"], rows)]
    return result
