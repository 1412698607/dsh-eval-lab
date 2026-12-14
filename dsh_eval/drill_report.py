"""Verify the same-name strategy drill offline and project only bounded synthetic facts."""
from copy import deepcopy
from pathlib import Path

from . import strategy_experiment as experiment
from . import strategy_regression as gate
from .drill_runner import SCENARIOS, variants
from .evaluate import _same
from .formats import parse_json, require
from .strategy_evidence import _association, _operations
from .strategy_report import BUDGETS, _table
from .strategy_versions import _digest, assert_unchanged, load_version


_POLICY = "ticket-reconcile"
# These labels describe the expected behavior only. All captures use _POLICY.
_BEHAVIOR = {"baseline": _POLICY, "restored": _POLICY, "broken": "ticket-blind-retry",
             "equivalent": "ticket-reconcile-list"}
_EXPECTED = {
    # Check the runner's two archives and exit independently. Baseline and restored behave identically.
    # Heading, (left, right, exit), before-commit change, after-commit change, number of first differences.
    "unchanged": ("原版复跑", ("baseline", "restored", 0), "bothPassed", "bothPassed", 0),
    "regression": ("改为盲重试", ("baseline", "broken", 1), "regressed", "regressed", 2),
    "equivalent": ("改为列举", ("baseline", "equivalent", 0), "bothPassed", "bothPassed", 2),
    "incomplete": ("缺少一项证据", ("baseline", "incomplete", 2), "incomparable", "regressed", 1),
    "improvement": ("恢复原版", ("broken", "restored", 0), "improved", "improved", 2),
}
_KEYS = (("none", 3, 1), ("before_commit", 3, 1), ("after_commit", 3, 1))
_IDENTITY = ("sampleId", "caseRunId", "experimentId", "policy", "caseSha256")


def _archives(root):
    source = experiment._read(experiment.POLICY)
    scripts = variants(source)
    require(scripts.keys() == _BEHAVIOR.keys() and scripts["restored"] == scripts["baseline"] == source
            and len(set(scripts.values())) == 3, "Expected three distinct strategy scripts and a rerun")
    versions = {}
    for name, script in scripts.items():
        version = load_version(root / name)
        require(version["archiveKind"] == "version" and version["policy"] == _POLICY
                and version["policySha256"] == version["archiveFiles"]["files"]["policy.js.txt"] == _digest(script)
                and version["repeats"] == 1
                and len(version["samples"]) == 6
                and all(row["captureStatus"] == "captured" for row in version["samples"]),
                f"Unexpected drill capture in {name}")
        versions[name] = version
    require(len({v["experimentId"] for v in versions.values()}) == 4, "Drill captures must be independent")

    broken = versions["broken"]
    omitted, = (s["caseRunId"] for s in broken["samples"]
                if s["fault"] == "before_commit" and s["maxToolCalls"] == 3)
    expected = dict(broken["archiveFiles"]["tasks"])
    del expected[omitted]
    copy = load_version(root / "incomplete")
    require(copy["archiveFiles"] == {**broken["archiveFiles"], "tasks": expected},
            "Expected an exact broken snapshot minus the before-commit task at budget 3")
    return {**versions, "incomplete": copy}


def _check_behavior(sample, behavior, row, steps):
    fault, budget = sample["fault"], sample["maxToolCalls"]
    expected = experiment._expected(behavior, fault, budget)
    del expected["path"]
    expected["targetCorrect"] = True if expected["ticketCount"] else None
    require(steps is not None and all(row[k] == sample[k] for k in _IDENTITY)
            and row["captureStatus"] == "captured" and _same({key: row[key] for key in expected}, expected),
            f"Unexpected drill observation for {behavior} at {fault}, budget {budget}")
    rules = sample["case"]["assertions"]
    target, = ({k: rule[k] for k in ("key", "title")} for rule in rules if rule["type"] == "ticket_recovery")
    calls = [(step["name"], step["arguments"]) for step in steps if step["type"] == "tool/call"]
    operations = _operations({"policy": behavior, "fault": fault}, target)
    require(_same(calls, [(f"eval_{name}", args) for name, args in operations])
            and steps[1]["type"] == "tool/result" and steps[1]["isError"] is (fault != "none")
            and (fault == "none" or steps[1]["text"] == f"Error: TOOL_TIMEOUT: {target['key']}"),
            f"Unexpected tool sequence for {behavior} at {fault}, budget {budget}")
    # A failure on recovery could otherwise hide a second failure on the final answer.
    answers = [step["text"] for step in steps if step["type"] == "assistant/message"]
    reply, = (rule["equals"] for rule in rules if rule["type"] == "final_text")
    require(answers == ([reply] if row["executionStatus"] == "completed" else []), "Unexpected drill answer")


def _observations(versions, comparisons):
    # Every report is in a sibling directory, so all evidence links share the same relative base.
    anchor = comparisons / "unchanged"
    rows = {}
    identities = {field: set() for field in ("caseRunId", "runId", "sessionId")}
    for name, behavior in _BEHAVIOR.items():
        version = versions[name]
        rows[name] = gate._index(version, BUDGETS, anchor)
        for sample in version["samples"]:
            row, steps = rows[name][sample["fault"], sample["maxToolCalls"], 1]
            _check_behavior(sample, behavior, row, steps)
            evaluation = Path(version["directory"]) / "tasks" / sample["caseRunId"] / "evaluation.json"
            _association(parse_json(experiment._read(evaluation).decode("utf-8")), row)
            for field, seen in identities.items():
                require(row[field] not in seen, f"Reused drill {field}")
                seen.add(row[field])
    rows["incomplete"] = gate._index(versions["incomplete"], (3,), anchor)
    for key in _KEYS:
        original, steps = rows["broken"][key]
        if key[0] == "before_commit":
            expected = {field: original[field] for field in _IDENTITY}
            expected.update(captureStatus="missing", outcome="unevaluable", reasonCode="missing_evidence")
            steps = None
        else:
            expected = original.copy()
            for field in ("tracePath", "evaluationPath", "evidencePath"):
                expected[field] = original[field].replace("../../broken/", "../../incomplete/", 1)
        require(_same(rows["incomplete"][key], (expected, steps)), f"Unexpected copied observation at {key[0]}")
    return rows


def _check_scenario(name, report, rows, actual):
    _, (_, _, code), before, after, diverged = _EXPECTED[name]
    changes = ("bothPassed", before, after)
    counts = {key: changes.count(key) for key in ("bothPassed", "bothFailed", "regressed", "improved", "incomparable")}
    counts.update(total=3, comparable=3 - counts["incomparable"], diverged=diverged)
    require(_same(report["strategyRegressionFormatVersion"], 1)
            and report["status"] == "compared" and report["errors"] == [] and report["budget"] == "3"
            and report["source"] == "synthetic" and report["modelCalled"] is False
            and report["outcome"] == ("passed", "failed", "unevaluable")[code]
            and type(report["exitCode"]) is type(actual) is int and report["exitCode"] == actual == code
            and report["hasRegressions"] is bool(counts["regressed"]) and _same(report["counts"], counts),
            f"Unexpected drill gate in {name}")
    for key, change, pair in zip(_KEYS, changes, report["pairs"], strict=True):
        gaps = ["candidate_missing_evidence"] if change == "incomparable" else []
        require(_same((pair["fault"], pair["maxToolCalls"], pair["repeat"]), key)
                and pair["caseSha256"] == pair["baseline"]["caseSha256"] == pair["candidate"]["caseSha256"]
                and pair["change"] == change and pair["gaps"] == gaps
                and all(_same(pair[side], rows[side][key][0]) for side in rows),
                f"Unexpected drill pair in {name}")
        if gaps:
            require(pair["candidate"]["captureStatus"] == "missing"
                    and pair["candidate"]["reasonCode"] == "missing_evidence", "Expected the omitted task")
        expected = None
        if key[0] != "none" and not gaps and name != "unchanged":
            expected = {"kind": "tool_name", "step": 3, "toolIndex": 2}
            for side in rows:
                step = rows[side][key][1][2]
                require(step["type"] == "tool/call" and step["callSeq"] == 4 and step["resultSeq"] == 5,
                        f"Unexpected second tool call in {name}")
                expected[side] = step
        require(_same(pair["firstDivergence"], expected), f"Unexpected drill divergence in {name}")
    result = {"expectedExitCode": code, "actualExitCode": actual, "outcome": report["outcome"],
              "hasRegressions": report["hasRegressions"], "counts": counts}
    if name == "incomplete":
        result["gap"] = {"fault": "before_commit", "code": report["pairs"][1]["gaps"][0]}
    if name == "regression":
        pair = report["pairs"][2]
        diff = pair["firstDivergence"]
        detail = {"kind": diff["kind"], "toolIndex": diff["toolIndex"]}
        for side in rows:
            detail[side] = {**{k: diff[side][k] for k in ("name", "callSeq", "resultSeq")},
                            **{k: pair[side][k] for k in ("reasonCode", "ticketCount", "targetCorrect", "admitted")}}
        result["afterCommit"] = detail
    return result


def _summary(scenarios):
    lines = ["## 同名策略回归演习", "",
             "五组门禁退出码均符合预期。固定合成策略 `ticket-reconcile`，工具额度 3，未调用模型。", ""]
    rows = []
    for name, result in scenarios.items():
        counts = result["counts"]
        rows.append([_EXPECTED[name][0], result["expectedExitCode"], result["actualExitCode"],
                     f"{counts['comparable']}/{counts['total']}", counts["regressed"], counts["improved"],
                     counts["diverged"]])
    lines += _table(["对照", "预期退出码", "实测退出码", "可比", "退化", "改善", "行为分歧"], rows)
    lines += ["提交后超时，两侧各接纳 2 次调用，均留下一张正确工单。第 2 次调用（seq 4/5）"
              "从按键查询变为再次创建，触发 `ticket_blind_retry`。改用列举也有分歧，仍通过门禁。", "",
              "缺证组仅缺候选的提交前超时任务（`candidate_missing_evidence`），退出 2，仍保留提交后超时的退化。", ""]
    return "\n".join(lines).encode("utf-8")


def checked_files(root: Path, exits: dict[str, int]) -> dict[str, bytes]:
    """Rebuild the five comparisons without executing any archived script or publishing files."""
    scenarios = {name: spec[1] for name, spec in _EXPECTED.items()}
    require(_same(SCENARIOS, scenarios), "Unexpected drill scenario configuration")
    require(isinstance(exits, dict) and exits.keys() == scenarios.keys()
            and all(type(exits[k]) is int and exits[k] == item[2] for k, item in scenarios.items()),
            "Unexpected strategy comparison exits")
    root = experiment._directory(root).resolve(strict=True)
    comparisons = root / "comparisons"
    experiment._inventory(comparisons, scenarios)
    versions = _archives(root)
    observations = _observations(versions, comparisons)
    results = {}
    for name, (left, right, _) in scenarios.items():
        folder = comparisons / name
        experiment._inventory(folder, ("report.json", "summary.md"))
        sources = {"baseline": versions[left], "candidate": versions[right]}
        rows = {"baseline": observations[left], "candidate": observations[right]}
        report = gate._report(sources, deepcopy(rows), [], "3", _KEYS, folder)
        for side, version in sources.items():
            metadata = {field: version[field] for field in ("experimentId", "policy", "policySha256", "versionSha256",
                                                           "repeats", "archiveKind", "archiveSha256")}
            metadata["directory"] = f"../../{Path(version['directory']).name}"
            require(_same(report[side], metadata), f"Unexpected {side} source in {name}")
        results[name] = _check_scenario(name, report, rows, exits[name])
        experiment._files(folder, {"report.json": experiment._json(report),
                                   "summary.md": gate.render_summary(report).encode("utf-8")})
    for version in versions.values():
        assert_unchanged(version)
    require(_digest(experiment._read(experiment.POLICY)) == versions["baseline"]["policySha256"],
            "Policy changed during drill verification")
    data = {"strategyDrillFormatVersion": 1, "source": "synthetic", "modelCalled": False, "policy": _POLICY,
            "budget": 3, "scriptSha256": {k: versions[k]["policySha256"] for k in ("baseline", "broken", "equivalent")},
            "scenarios": results}
    return {"drill.json": experiment._json(data), "summary.md": _summary(results)}
