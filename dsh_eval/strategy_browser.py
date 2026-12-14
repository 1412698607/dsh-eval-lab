"""Read the selected strategy evidence without running a policy, inspector or grader."""
from collections import Counter
import hashlib
from io import BytesIO
from itertools import product
from pathlib import PurePosixPath
import stat
from uuid import UUID, uuid5

from .browser import MAX_DOCUMENT_BYTES, TRACE_LINE_BYTES, _allowed_parts, _kind, _same_json, _viewer_json
from .candidate_source import _check_runtime
from .diagnostics import assertion_causes
from .environment import snapshot_digest
from .formats import require, validate_case, validate_evidence
from .runner import classify_execution
from .strategy_divergence import first_divergence
from .strategy_evidence import _single_text
from .strategy_regression import _CHANGES, _pair
from .strategy_report import BUDGETS, FAULTS, POLICIES, _sha256
from .strategy_versions import _version_id


_SIDES = ("baseline", "candidate")
_UNAVAILABLE = (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, RuntimeError, OverflowError)


def _condition(row):
    fault, budget, repeat = row["fault"], row["maxToolCalls"], row["repeat"]
    require(fault in FAULTS and type(budget) is int and budget in BUDGETS
            and type(repeat) is int and 1 <= repeat <= 10, "Invalid strategy condition")
    return fault, budget, repeat


def _version(data, key, version=1):
    require(type(data[key]) is int and data[key] == version, "Unsupported strategy source format")


def strategy_report_consistent(data):
    """Check only the arithmetic and classifications implied by the saved rows, never re-grade."""
    try:
        pairs, errors = data["pairs"], data["errors"]
        budgets = {"2": (2,), "3": (3,), "all": BUDGETS}[data["budget"]]
        absent = {side for side in _SIDES if data[side] is None}
        require(data["source"] == "synthetic" and data["modelCalled"] is False
                and isinstance(errors, list) and {item["side"] for item in errors} == absent
                and data["status"] == ("invalid_source" if errors else "compared"), "Source status mismatch")
        repeats = [data[side]["repeats"] for side in _SIDES if side not in absent]
        # A late source change removes that side after the full condition grid was fixed.
        if any(item["code"] == "source_changed" for item in errors):
            repeats.append(len(pairs) // (len(FAULTS) * len(budgets)))
        require(all(type(value) is int and 1 <= value <= 10 for value in repeats), "Invalid strategy repeats")
        expected = set(product(FAULTS, budgets, range(1, max(repeats, default=0) + 1)))
        require(isinstance(pairs, list) and len(pairs) == len(expected), "Incomplete strategy conditions")
        counts = dict.fromkeys(_CHANGES, 0)
        for pair in pairs:
            key = _condition(pair)
            expected.remove(key)
            sides = []
            for side in _SIDES:
                row = pair[side]
                planned = side not in absent and key[2] <= data[side]["repeats"]
                require((row is None and not planned) or (planned and row["outcome"] in ("passed", "failed", "unevaluable")),
                        "Unexpected saved strategy outcome")
                # No steps are passed. This checks only the saved identities, outcomes and gaps.
                sides.append({key: (row, None)})
            saved = _pair(key, *sides)
            if pair["firstDivergence"] is not None:
                require(saved["caseSha256"] is not None and isinstance(pair["firstDivergence"], dict)
                        and all(pair[side]["outcome"] != "unevaluable"
                                or pair[side]["reasonCode"] == "execution_not_completed" for side in _SIDES),
                        "Divergence requires two recorded trajectories")
            if pair["gaps"] and pair["gaps"][0] == "invalid_divergence":
                # The original comparison can fail while comparing two available prefixes.
                require(saved["caseSha256"] is not None and pair["firstDivergence"] is None
                        and all(pair[side]["captureStatus"] == "captured" and pair[side]["tracePath"] for side in _SIDES),
                        "Invalid divergence gap")
                saved["gaps"].insert(0, "invalid_divergence")
                saved["change"] = "incomparable"
            require(all(pair[field] == saved[field] for field in ("caseSha256", "change", "gaps")),
                    "Saved strategy classification mismatch")
            counts[saved["change"]] += 1
        counts.update(total=len(pairs), comparable=len(pairs) - counts["incomparable"],
                      diverged=sum(pair["firstDivergence"] is not None for pair in pairs))
        has_regressions = counts["regressed"] > 0
        code = 2 if errors or not pairs or counts["incomparable"] else int(has_regressions)
        return (_same_json(data["counts"], counts) and data["hasRegressions"] is has_regressions
                and type(data["exitCode"]) is int and data["exitCode"] == code
                and data["outcome"] == ("passed", "failed", "unevaluable")[code])
    except _UNAVAILABLE:
        return False


class _Reader:
    """One document request. Bound all auxiliary reads together, including malformed files."""
    def __init__(self, browser, report):
        self.browser = browser
        self.root = browser.roots["runs"]
        self.report = report.parent
        self.remaining = MAX_DOCUMENT_BYTES

    def identifier(self, path):
        return "runs:" + path.relative_to(self.root).as_posix()

    def check(self, path):
        current = self.root
        parts = path.relative_to(current).parts
        require(_allowed_parts(parts), "Blocked strategy path")
        for component in parts:
            current /= component
            info = current.lstat()
            require(not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                    and (stat.S_ISDIR(info.st_mode) if current != path else
                         stat.S_ISREG(info.st_mode) and info.st_nlink == 1), "Unexpected strategy link")
        require(self.browser.path(self.identifier(path)) == path, "Redirected strategy path")

    def read(self, path, digest=None):
        self.check(path)
        require(path.stat().st_size <= self.remaining, "Strategy evidence exceeds the viewer limit")
        with path.open("rb") as stream:
            raw = stream.read(self.remaining + 1)
        self.remaining -= len(raw)
        require(self.remaining >= 0 and (digest is None or hashlib.sha256(raw).hexdigest() == digest),
                "Strategy evidence unavailable or changed")
        self.browser._verify_archive_content(path, raw)
        return raw

    def source(self, meta):
        # Only a leading sequence of '..' is needed for canonical relative report links.
        directory = self.report
        parts = meta["directory"].split("/")
        while parts and parts[0] == "..":
            require(directory != self.root, "Strategy source outside runs")
            directory = directory.parent
            parts.pop(0)
        require(parts and _allowed_parts(parts) and all(not any(c in name for c in "\\:")
                and name == name.rstrip(" .") for name in parts), "Invalid strategy source path")
        archive = directory.joinpath(*parts)
        raw = self.read(archive / "plan.json")
        plan = _viewer_json(raw.decode("utf-8"))
        policy, digest = meta["policy"], meta["policySha256"]
        require(plan["source"] == "synthetic" and plan["modelCalled"] is False and policy in POLICIES
                and plan["experimentId"] == meta["experimentId"] and _sha256(meta["archiveSha256"])
                and plan["policySha256"] == digest and _sha256(digest)
                and meta["versionSha256"] == _version_id(policy, digest)
                and type(plan["repeats"]) is type(meta["repeats"]) is int
                and 1 <= plan["repeats"] == meta["repeats"] <= 10, "Strategy version mismatch")
        if meta["archiveKind"] == "version":
            _version(plan, "strategyVersionPlanFormatVersion")
            manifest = _viewer_json(self.read(archive / "manifest.json").decode("utf-8"))
            _version(manifest, "strategyVersionManifestFormatVersion")
            require(plan["policy"] == policy and plan["versionSha256"] == meta["versionSha256"]
                    and manifest["planSha256"] == hashlib.sha256(raw).hexdigest(), "Strategy manifest mismatch")
            rows = manifest["tasks"]
        else:
            _version(plan, "strategyPlanFormatVersion")
            require(meta["archiveKind"] == "experiment" and policy in plan["policies"], "Unknown strategy source")
            matrix = _viewer_json(self.read(archive / "report.json").decode("utf-8"))
            _version(matrix, "strategyReportFormatVersion")
            require(matrix["planSha256"] == snapshot_digest(plan) and matrix["experimentId"] == meta["experimentId"]
                    and matrix["source"] == "synthetic" and matrix["modelCalled"] is False, "Strategy matrix mismatch")
            rows = matrix["observations"]
        records = {item["caseRunId"]: item for item in rows}
        samples = [sample for sample in plan["samples"] if sample["policy"] == policy]
        selected = {_condition(sample): (sample, records[sample["caseRunId"]]) for sample in samples}
        require(len(records) == len(rows) and len(selected) == len(samples) == len(FAULTS) * len(BUDGETS) * meta["repeats"]
                and len({sample["caseRunId"] for sample in samples}) == len(samples),
                "Ambiguous strategy source")
        return archive, selected


def _steps(raw, case, row, stopped):
    admitted = row["admitted"]
    require(type(admitted) is int and 0 <= admitted <= case["budget"]["maxToolCalls"], "Invalid call count")
    kinds = ["user/message", "request/header"] + ["tool/call", "tool/result"] * (admitted + int(stopped))
    kinds += ["turn/end"] if stopped else ["assistant/message", "turn/end"]
    events = []
    for seq, (line, kind) in enumerate(zip(BytesIO(raw), kinds, strict=True)):
        require(len(line) <= TRACE_LINE_BYTES, "Strategy event exceeds preview limit")
        part = _viewer_json(line.decode("utf-8"))
        _version(part, "formatVersion")
        event = part["event"]
        require(part["runId"] == row["runId"] and part["sessionId"] == row["sessionId"]
                and type(event["seq"]) is int and event["seq"] == seq and event["type"] == kind,
                "Strategy event locator mismatch")
        events.append(event["data"])
    require(_single_text(events[0]) == case["input"] and events[1]["header"]["config"] == case["configRef"],
            "Recorded strategy task mismatch")
    steps, calls = [], set()
    for seq in range(2, 2 + 2 * (admitted + int(stopped)), 2):
        call, message = events[seq], events[seq + 1]["message"]
        name, call_id = call["name"], call["callId"]
        args = _viewer_json(call["arguments"])
        require(name in case["environment"]["stateful"]["tools"] and isinstance(args, dict)
                and isinstance(call_id, str) and call_id and call_id not in calls and call_id == message["toolCallId"]
                and type(message["isError"]) is bool, "Invalid strategy call and result")
        calls.add(call_id)
        tool = {"callSeq": seq, "resultSeq": seq + 1, "name": name}
        steps.append({**tool, "seq": seq, "type": "tool/call", "arguments": args})
        steps.append({**tool, "seq": seq + 1, "type": "tool/result",
                      "isError": message["isError"], "text": _single_text(message)})
    if not stopped:
        steps.append({"seq": len(events) - 2, "type": "assistant/message", "text": _single_text(events[-2]["message"])})
    steps.append({"seq": len(events) - 1, "type": "turn/end", "reason": events[-1]["reason"]})
    return steps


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


def _recording(read, evaluation, case, row, stopped, trace):
    session, run = row["sessionId"], row["runId"]
    filename = PurePosixPath(trace)
    status_path = filename.with_suffix(".status.json")
    manifest = read((filename.parent / "run.json").as_posix())
    status = read(status_path.as_posix())
    _version(manifest, "formatVersion", 2)
    _version(manifest, "runManifestFormatVersion")
    _version(manifest, "statusFormatVersion")
    _version(status, "statusFormatVersion")
    require(manifest["runId"] == status["runId"] == run and status["sessionId"] == session
            and manifest["state"] == status["state"] == "sealed" and status["traceFile"] == filename.name
            and manifest["sessions"] == [{"sessionId": session, "traceFile": filename.name,
                                         "statusFile": status_path.name}], "Strategy recording identity mismatch")
    recording = evaluation["recording"]
    inspection = recording["inspection"]
    observed, = inspection["sessions"]
    raw = read(trace)
    require(recording["outcome"] == inspection["outcome"] == observed["outcome"] == "complete"
            and inspection["runManifest"]["outcome"] == "complete" and observed["state"] == "sealed"
            and observed["sessionId"] == session and status["error"] is None
            and observed["traceFile"] == filename.name and observed["sha256"] == status["sha256"] == hashlib.sha256(raw).hexdigest()
            and observed["writtenBytes"] == status["writtenBytes"] == len(raw), "Saved trace mismatch")
    steps = _steps(raw, case, row, stopped)
    count = len(steps) + 2
    require(steps[-1]["reason"] == evaluation["execution"]["turnEndReason"]
            and all(type(item[field]) is int and item[field] == expected for item in (observed, status)
                    for field, expected in (("writtenCount", count), ("firstSeq", 0), ("lastSeq", count - 1)))
            and status["acceptedCount"] == status["receivedCount"] == count, "Saved turn mismatch")
    return steps


def _saved_verdict(runtime, evidence, evaluation, row, stopped):
    """Cross-check saved execution and assertion records without scoring the task."""
    # Share the identity checks. The completion-only branch excludes valid budget stops.
    _check_runtime(runtime, evidence, stateful=False)
    host, supervisor = runtime["host"], runtime["supervisor"]
    session = evidence["sessionId"]
    end = {"kind": "aborted", "reason": {"kind": "user"}} if stopped else {"kind": "completed"}
    control = "tool_budget" if stopped else None
    require(host["requests"] == [{"sessionId": session, "provider": "synthetic", "model": "scripted"}]
            and host["protocol"]["sessionId"] == session and host["protocol"]["valid"] is True
            and host["protocol"]["turnEndReason"] == end
            and runtime["adapterProcessStarted"] is host["childClosed"] is True and host["forceStopped"] is False
            and host["error"] is runtime["error"] is supervisor["protocolError"] is host["signal"] is None
            and runtime["userInterrupted"] is supervisor["userInterrupted"] is False
            and type(host["exitCode"]) is type(supervisor["adapterExitCode"]) is int
            and host["exitCode"] == supervisor["adapterExitCode"] == 0
            and host["intervention"] == supervisor["intervention"] == control
            and _same_json(classify_execution(host, supervisor), evidence["execution"])
            and row["executionStatus"] == evidence["execution"]["status"] in ("completed", "budget_exceeded")
            and _same_json(evaluation["execution"], {**evidence["execution"], "reportedStatus": row["executionStatus"],
                                                     "turnEndReason": end}), "Saved execution mismatch")
    require(assertion_causes(evaluation)["status"] == "available", "Saved assertion diagnostics mismatch")
    codes = {item["id"]: item["reasonCode"] for item in evaluation["assertionDiagnostics"]["results"]}
    assertions = evaluation["assertions"]
    if stopped:
        require(set(codes.values()) == {"execution_not_completed"} and assertions["outcome"] == "not_run"
                and row["outcome"] == evaluation["outcome"] == "unevaluable"
                and row["reasonCode"] == "execution_not_completed", "Saved budget stop mismatch")
    else:
        required = [item for item in assertions["results"] if item.get("role", "required") == "required"]
        failures = [item for item in required if item["outcome"] == "failed"]
        require(all(item["outcome"] in ("passed", "failed") for item in required)
                and row["outcome"] == evaluation["outcome"] == assertions["outcome"] == ("failed" if failures else "passed")
                and row["reasonCode"] == (codes[failures[0]["id"]] if failures else "matched"), "Saved verdict mismatch")


def _tickets(runtime, evidence, case, row, stopped):
    snapshot = runtime["environmentSnapshot"]
    _version(snapshot, "environmentSnapshotFormatVersion")
    _version(snapshot["ticketState"], "ticketStateFormatVersion")
    budget = {"toolCallBudgetFormatVersion": 1, "limit": case["budget"]["maxToolCalls"],
              "admitted": row["admitted"], "rejected": int(stopped), "exhausted": stopped}
    require(snapshot_digest(snapshot) == evidence["environmentSnapshotSha256"]
            and snapshot["environmentSha256"] == snapshot_digest(case["environment"])
            and all(snapshot[field] == row[field] for field in ("caseRunId", "runId", "sessionId"))
            and snapshot["complete"] is (not stopped) and (not stopped or budget["limit"] == budget["admitted"])
            and _same_json(snapshot["toolCallBudget"], budget) and _same_json(runtime["supervisor"]["toolCallBudget"], budget),
            "Strategy snapshot mismatch")
    if stopped:
        require(row["ticketCount"] is None and row["targetCorrect"] is None, "Unexpected final state after stop")
        return None
    tickets = snapshot["ticketState"]["tickets"]
    require(isinstance(tickets, list) and type(row["ticketCount"]) is int and len(tickets) == row["ticketCount"]
            and all(all(isinstance(ticket[field], str) for field in ("ticketId", "key", "title"))
                    for ticket in tickets), "Strategy ticket count mismatch")
    target, = (rule for rule in case["assertions"] if rule["type"] == "ticket_recovery")
    correct = len(tickets) == 1 and all(tickets[0][field] == target[field] for field in ("key", "title"))
    require(row["targetCorrect"] is correct, "Strategy ticket target mismatch")
    return tickets


def _side(reader, meta, source, pair, side):
    archive, selected = source
    key = _condition(pair)
    sample, record = selected[key]
    row = pair[side]
    case_run, run, session = row["caseRunId"], row["runId"], row["sessionId"]
    require(row["captureStatus"] == "captured" and row["experimentId"] == meta["experimentId"]
            and row["policy"] == meta["policy"] and all(row[field] == sample[field] for field in
                ("caseRunId", "sampleId", "policy", "caseSha256"))
            and case_run == str(uuid5(UUID(meta["experimentId"]), row["sampleId"]))
            and str(UUID(run)) == run and session == f"synthetic-{case_run}"
            and (pair["caseSha256"] == row["caseSha256"] or pair["caseSha256"] is None
                 and (pair["baseline"] is None or pair["candidate"] is None)), "Strategy task mismatch")
    if meta["archiveKind"] == "version":
        require(record["status"] == "captured", "Unavailable capture")
    else:
        require(_condition(record) == key and all(_same_json(record[field], row[field]) for field in
                ("sampleId", "policy", "caseSha256", "runId", "sessionId", "outcome", "executionStatus",
                 "reasonCode", "admitted", "ticketCount", "targetCorrect")), "Matrix observation mismatch")
    task = archive / "tasks" / case_run
    stem = hashlib.sha256(session.encode()).hexdigest()
    trace = f"traces/{run}/{stem}.jsonl"
    for field, name in (("evidencePath", "evidence.json"), ("evaluationPath", "evaluation.json"), ("tracePath", trace)):
        require(row[field] == f"{meta['directory']}/tasks/{case_run}/{name}", "Redirected strategy evidence")

    def read(name):
        digest = record["files"][name]
        require(_sha256(digest), "Invalid strategy file digest")
        raw = reader.read(task / name, digest)
        return raw if name == trace else _viewer_json(raw.decode("utf-8"))

    case = validate_case(read("case.json"))
    evidence = validate_evidence(read("evidence.json"), case)
    evaluation, runtime = read("evaluation.json"), read("runtime.json")
    _version(evaluation, "evaluationFormatVersion", 2)
    _version(runtime, "runtimeFormatVersion")
    require(_kind(evaluation) == "evaluation" and snapshot_digest(case) == row["caseSha256"] == snapshot_digest(evaluation["case"])
            and case["environment"]["stateful"]["ticketService"]["firstCreateFault"] == key[0]
            and case["budget"]["maxToolCalls"] == key[1] and evaluation["caseId"] == case["caseId"]
            and evidence["batchId"] == evaluation["batchId"] == meta["experimentId"]
            and evaluation["configuration"] == evidence["configuration"] == case["configRef"]
            and _same_json(evaluation["budgetEnforcement"], evidence["budgetEnforcement"])
            and evidence["source"] == evaluation["source"] == runtime["source"] == "synthetic"
            and runtime["modelCalled"] is False and runtime["syntheticOptions"]["scenario"] == row["policy"]
            and runtime["host"]["sessionId"] == session
            and runtime["caseRunId"] == evidence["caseRunId"] == evaluation["caseRunId"] == case_run
            and evidence["runId"] == run and evidence["sessionId"] == session
            and evidence["runDir"].replace("\\", "/") == f"traces/{run}" and evidence["runtimeReport"] == "runtime.json",
            "Strategy evidence identity mismatch")
    _association(evaluation, row)
    stopped = row["executionStatus"] == "budget_exceeded"
    _saved_verdict(runtime, evidence, evaluation, row, stopped)

    tickets = _tickets(runtime, evidence, case, row, stopped)
    steps = _recording(read, evaluation, case, row, stopped, trace)
    return {"evidenceId": reader.identifier(task / "evidence.json"), "evaluationId": reader.identifier(task / "evaluation.json"),
            "trace": {"id": reader.identifier(task / trace), "runId": run, "sessionId": session},
            "steps": steps, "tickets": tickets}


def strategy_evidence(browser, identifier, path, data, report_consistent):
    """Derive navigation only. Preserve report values and pair order even when a source is lost."""
    pairs = data.get("pairs")
    if not isinstance(pairs, list) or len(pairs) > len(FAULTS) * len(BUDGETS) * 10:
        return []
    results = [{"baseline": None, "candidate": None, "consistent": False} for _ in pairs]
    reader = _Reader(browser, path)
    try:
        require(path.name == "report.json" and identifier == reader.identifier(path)
                and data["source"] == "synthetic" and data["modelCalled"] is False, "Unsupported strategy report")
        reader.check(path)
    except _UNAVAILABLE:
        return results
    sources = {}
    for side in _SIDES:
        try:
            sources[side] = reader.source(data[side])
        except _UNAVAILABLE:
            continue
    keys = []
    for pair in pairs:
        try:
            keys.append(_condition(pair))
        except _UNAVAILABLE:
            keys.append(None)
    counts = Counter(keys)
    for key, pair, result in zip(keys, pairs, results):
        if key is None or counts[key] != 1 or data.get("budget") not in ("all", str(key[1])):
            continue
        for side, source in sources.items():
            try:
                result[side] = _side(reader, data[side], source, pair, side)
            except _UNAVAILABLE:
                continue
        left, right = result["baseline"], result["candidate"]
        if left and right:
            if any(left["trace"][field] == right["trace"][field] for field in ("runId", "sessionId")):
                result.update(baseline=None, candidate=None)
                continue
            if not report_consistent or "invalid_divergence" in pair["gaps"]:
                continue
            try:
                actual = first_divergence(left["steps"], right["steps"])
                result["consistent"] = _same_json(actual, pair["firstDivergence"])
            except _UNAVAILABLE:
                continue
    return results
