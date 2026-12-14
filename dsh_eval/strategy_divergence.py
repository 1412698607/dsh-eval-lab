"""Re-score frozen synthetic ticket tasks and compare the behavior actually recorded."""
from itertools import zip_longest
from pathlib import Path

from .candidate_source import _check_runtime, _dependency, _scoring_fields
from .environment import StatefulEnvironment, snapshot_digest
from .evaluate import _same, evaluate, text_of
from .formats import load_json, nonempty, parse_json, require
from .metrics import number
from .runner import classify_execution
from .strategy_evidence import _capture, _json_lines, _recorded_events, _single_text, assert_sample_unchanged
from .strategy_report import POLICIES
from .ticket_recovery import verify_ticket_history


def _runtime(root, sample, evidence, runtime, count, stopped):
    # The experiment verifier also asserts a specific two-call stopping policy.
    # A changed policy can hit either limit, after any valid prefix of requests.
    _check_runtime(runtime, evidence, stateful=not stopped)
    options = {"syntheticFormatVersion": 1, "source": "synthetic", "modelCalled": False, "scenario": sample["policy"]}
    require(sample["policy"] in POLICIES and _same(options, runtime["syntheticOptions"])
            and _same(options, load_json(root / "synthetic.json"))
            and runtime["source"] == "synthetic" and runtime["modelCalled"] is False
            and runtime["stage"] == "run" and runtime["adapterProcessStarted"] is True
            and runtime["preparation"]["processStarted"] is False and runtime["preparation"]["processExited"] is True
            and number(runtime["elapsedSeconds"]) and runtime["userInterrupted"] is False and runtime["error"] is None,
            "Invalid strategy runtime or options")
    session = evidence["sessionId"]
    route = {"sessionId": session, "provider": "synthetic", "model": "scripted"}
    end = {"kind": "aborted", "reason": {"kind": "user"}} if stopped else {"kind": "completed"}
    control = "tool_budget" if stopped else None
    host = {"childClosed": True, "sessionId": session, "requests": [route], "forceStopped": False,
            "exitCode": 0, "signal": None, "error": None, "intervention": control,
            "protocol": {"valid": True, "sessionId": session, "turnEndReason": end}}
    supervisor = runtime["supervisor"]
    require(_same(host, runtime["host"]) and _same(host, load_json(root / "host-result.json"))
            and supervisor["intervention"] == control and supervisor["protocolError"] is None
            and supervisor["forceStopAttempted"] is supervisor["userInterrupted"] is False
            and supervisor["stdinWriterStopped"] is supervisor["stdoutReaderStopped"] is True
            and type(supervisor["adapterExitCode"]) is int and supervisor["adapterExitCode"] == 0
            and _same(classify_execution(host, supervisor), evidence["execution"]), "Unconfirmed strategy execution")
    snapshot = runtime["environmentSnapshot"]
    limit = sample["maxToolCalls"]
    budget = {"toolCallBudgetFormatVersion": 1, "limit": limit, "admitted": count - int(stopped),
              "rejected": int(stopped), "exhausted": stopped}
    require((count == limit + 1 if stopped else count <= limit)
            and _same(budget, supervisor["toolCallBudget"]) and _same(budget, snapshot["toolCallBudget"]),
            "Strategy admission counts disagree with recorded calls")
    # evaluate() verifies completed snapshots but skips state checks on an interruption.
    if stopped:
        case = sample["case"]
        require(snapshot_digest(snapshot) == evidence["environmentSnapshotSha256"]
                and type(snapshot["environmentSnapshotFormatVersion"]) is int
                and snapshot["environmentSnapshotFormatVersion"] == 1 and snapshot["complete"] is False
                and all(snapshot[key] == evidence[key] for key in ("caseRunId", "runId", "sessionId"))
                and snapshot["environmentSha256"] == snapshot_digest(case["environment"])
                and _same(snapshot["toolBudget"], {k: v for k, v in case["budget"].items() if k != "timeoutSeconds"}),
                "Invalid stopped strategy snapshot")
    return route, end


def _steps(root, case, evidence, snapshot, events, count, route, end, stopped):
    types = ["user/message", "request/header"] + ["tool/call", "tool/result"] * count
    types += ["turn/end"] if stopped else ["assistant/message", "turn/end"]
    require([event["type"] for event in events] == types
            and all(type(event["seq"]) is int and event["seq"] == i for i, event in enumerate(events))
            and events[0]["data"]["source"]["kind"] == "user" and _single_text(events[0]["data"]) == case["input"]
            and events[1]["data"]["header"]["config"] == case["configRef"] and events[-1]["data"]["reason"] == end,
            "Unexpected synthetic task boundaries or route")
    lines = _json_lines(root / "adapter.stdout.jsonl")
    require(len(lines) == 2 + count and lines[:2] == [
        {"type": "selection", "sessionId": evidence["sessionId"]}, {"type": "request-route", **route}],
        "Invalid strategy bridge route or request count")
    # Validate even the rejected request against the bridge schema. Never execute it.
    bridge = StatefulEnvironment(case["environment"], evidence["caseRunId"], case["budget"])
    bridge.bind(evidence["sessionId"])
    delays = {tool: iter(values) for tool, values in bridge.delays.items()}
    calls, results, creates, steps = {}, {}, [], []
    for i, request in enumerate(lines[2:]):
        bridge._validate(request)
        call, result = events[2 + 2 * i:4 + 2 * i]
        data, message = call["data"], result["data"]["message"]
        call_id, name = data["callId"], data["name"]
        args = parse_json(data["arguments"])
        require(nonempty(call_id) and call_id not in calls and call_id == request["requestId"] == message["toolCallId"]
                and name == "eval_" + request["operation"] and _same(args, request["arguments"])
                and type(message["isError"]) is bool, "Recorded call or result conflicts with the bridge request")
        text = _single_text(message)
        pair = {"callSeq": call["seq"], "resultSeq": result["seq"], "name": name}
        steps.append({**pair, "seq": call["seq"], "type": "tool/call", "arguments": args})
        steps.append({**pair, "seq": result["seq"], "type": "tool/result", "isError": message["isError"], "text": text})
        if stopped and i == count - 1:
            require(message["isError"] and text == f"Error: TOOL_CALL_LIMIT_EXCEEDED: {args.get('key', name)}",
                    "Missing strategy budget refusal")
            continue
        if name == "eval_create_ticket":
            creates.append(call_id)
        elif name in ("eval_get_ticket", "eval_list_tickets"):
            # submit() polls at the admission timestamp, so a zero-delay
            # lookup is already ready before its positive timeout can expire.
            delay = next(delays[name], 0) if name in delays else 0
            require(delay or not (message["isError"] and text.startswith("Error: TOOL_TIMEOUT: ")),
                    "Unexpected timeout for an immediate synthetic ticket query")
        calls[call_id], results[call_id] = (call, args), result
    require([item["requestId"] for item in snapshot["ticketState"]["attempts"]] == creates,
            "Ticket receipts disagree with admitted requests")
    if stopped:
        view = {"calls": calls, "results": results, "environmentSnapshot": snapshot}
        verify_ticket_history(view, case["environment"], events, text_of)
    else:
        answer = events[-2]["data"]
        require("usage" not in answer, "Unexpected model usage in synthetic answer")
        steps.append({"type": "assistant/message", "seq": events[-2]["seq"], "text": _single_text(answer["message"])})
    steps.append({"type": "turn/end", "seq": events[-1]["seq"], "reason": end})
    return steps


def _inspect(root, sample):
    case = sample["case"]
    evidence, files = _capture(root, sample, case)
    require(files == sample["files"], "Strategy task files differ from the version inventory")
    root = root.resolve()
    runtime = load_json(root / "runtime.json")
    result = evaluate(root / "case.json", root / "evidence.json")
    saved = load_json(root / "evaluation.json")
    require(result["recording"]["outcome"] == "complete" and _same(_scoring_fields(result), _scoring_fields(saved))
            and _same(result["metrics"], saved["metrics"]), "Incomplete recording or conflicting saved evaluation")
    session, = result["recording"]["inspection"]["sessions"]
    events = _recorded_events(_dependency(root, Path(evidence["runDir"]) / session["traceFile"]))
    count = sum(event["type"] == "tool/call" for event in events)
    stopped = evidence["execution"]["status"] == "budget_exceeded"
    route, end = _runtime(root, sample, evidence, runtime, count, stopped)
    snapshot = runtime["environmentSnapshot"]
    steps = _steps(root, case, evidence, snapshot, events, count, route, end, stopped)
    assert_sample_unchanged(root, sample, case, files)
    rows = result["assertions"]["results"]
    codes = {item["id"]: item["reasonCode"] for item in result["assertionDiagnostics"]["results"]}
    if stopped:
        require(result["outcome"] == "unevaluable" and result["assertions"]["outcome"] == "not_run"
                and set(codes.values()) == {"execution_not_completed"}, "Inconsistent scoring after budget stop")
        reason = "execution_not_completed"
        ticket_count = correct = None
    else:
        require(result["execution"]["status"] == "completed" and result["outcome"] in ("passed", "failed"),
                "Missing verified ticket history or scoring")
        reason = next((codes[row["id"]] for row in rows
                       if row.get("role", "required") == "required" and row["outcome"] == "failed"), "matched")
        target, = (rule for rule in case["assertions"] if rule["type"] == "ticket_recovery")
        tickets = snapshot["ticketState"]["tickets"]
        ticket_count = len(tickets)
        correct = ticket_count == 1 and all(tickets[0][key] == target[key] for key in ("key", "title"))
    return {"outcome": result["outcome"], "executionStatus": result["execution"]["status"], "reasonCode": reason,
            "ticketCount": ticket_count, "targetCorrect": correct, "admitted": snapshot["toolCallBudget"]["admitted"],
            "runId": evidence["runId"], "sessionId": evidence["sessionId"], "steps": steps}


def inspect_behavior(task_dir, sample):
    """Verify one archived task independently of the behavior predicted for its policy."""
    try:
        return _inspect(Path(task_dir).absolute(), sample)
    except (AttributeError, KeyError, TypeError, IndexError, OverflowError, RecursionError) as error:
        raise ValueError("Malformed strategy task") from error


def _payload(step):
    if step["isError"] is False:
        try:
            return "json", parse_json(step["text"])
        except ValueError:
            pass
    return "text", step["text"]


def _difference(left, right):
    if left is None or right is None:
        return "length"
    kind = left["type"]
    if kind != right["type"]:
        return "event_type"
    if kind == "tool/call":
        if left["name"] != right["name"]:
            return "tool_name"
        if not _same(left["arguments"], right["arguments"]):
            return "tool_arguments"
    elif kind == "tool/result":
        if left["isError"] is not right["isError"] or not _same(_payload(left), _payload(right)):
            return "tool_result"
    elif kind == "assistant/message":
        if left["text"] != right["text"]:
            return "answer"
    else:
        require(kind == "turn/end", "Unsupported strategy step")
        if not _same(left["reason"], right["reason"]):
            return "termination"
    return None


def first_divergence(left_steps, right_steps):
    """Return the first differing event with both original locations, ignoring run-specific metadata."""
    calls = 0
    for index, (left, right) in enumerate(zip_longest(left_steps, right_steps), 1):
        types = {step["type"] for step in (left, right) if step is not None}
        if "tool/call" in types:
            calls += 1
        kind = _difference(left, right)
        if kind:
            tool_index = calls if calls and types & {"tool/call", "tool/result"} else None
            return {"kind": kind, "step": index, "toolIndex": tool_index,
                    "baseline": left, "candidate": right}
    return None
