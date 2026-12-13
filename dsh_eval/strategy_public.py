"""Publish only the reviewable counts and pairings from a verified synthetic experiment."""
import hashlib

from .environment import snapshot_digest
from .formats import require
from .strategy_experiment import _json, _prepare
from .strategy_report import POLICIES, _FAULT_NAMES, _NAMES, _fraction, _metrics, _table, build_report


_OBSERVATION = ("sampleId", "policy", "fault", "maxToolCalls", "repeat", "caseSha256",
                "outcome", "executionStatus", "reasonCode", "ticketCount", "targetCorrect", "admitted")
_METRICS = ("coverage", "taskPass", "recovery", "targetCorrect", "blindRetry", "falseCompletion",
            "unverifiedCompletion", "targetMismatch", "duplicateEffect", "budgetExceeded", "meanAdmitted")
_COMPARISON = ("total", "comparable", "improved", "regressed", "bothPassed", "bothFailed", "incomparable",
               "baselineBudgetOnly", "candidateBudgetOnly", "bothBudget", "admittedDelta")
_LIMITS = [
    "固定合成脚本未调用模型，重复执行仅检查一致性，不能推断模型成功率或费用。",
    "公开数据可复算统计与配对，不含原始证据，无法据此重新判分。",
]


def _pick(row, keys):
    return {key: row[key] for key in keys}


def _check(plan, report):
    require(isinstance(plan, dict) and isinstance(report, dict) and isinstance(report.get("observations"), list),
            "Expected a strategy plan and report")
    # Pin sample labels, conditions and expectations to the current two-repeat matrix.
    fixed, _ = _prepare(plan.get("experimentId"), 2)
    require(snapshot_digest(plan) == snapshot_digest(fixed), "Unexpected public strategy plan")
    rebuilt = build_report(fixed, report["observations"])
    require(snapshot_digest(report) == snapshot_digest(rebuilt), "Inconsistent synthetic strategy report")
    expectations = {item["caseSha256"]: item["expectations"] for item in fixed["inputs"]}
    for row in rebuilt["observations"]:
        expected = expectations[row["caseSha256"]][row["policy"]]
        count = expected["ticketCount"]
        correct = None if count is None else count == 1 and expected["reasonCode"] != "ticket_target_mismatch"
        require(_pick(row, expected) == expected and row["targetCorrect"] is correct,
                "Strategy result differs from the planned synthetic scenario")
    return rebuilt


def _ratios(metrics):
    return {name: _pick(metrics[name], ("numerator", "denominator", "value")) for name in _METRICS}


def _summaries(group):
    return {
        "byPolicy": {policy: _ratios(group["byPolicy"][policy]) for policy in POLICIES},
        "comparisons": {policy: _pick(group["comparisons"][policy], _COMPARISON) for policy in POLICIES[1:]},
    }


def _public_data(plan, report):
    rows = [_pick(row, _OBSERVATION) for row in report["observations"]]
    overall = _ratios(_metrics(rows))
    evaluated = overall["coverage"]["numerator"]
    passed = overall["taskPass"]["numerator"]
    return {
        "strategyPublicFormatVersion": 1,
        **_pick(plan, ("strategyPlanFormatVersion", "source", "modelCalled", "policySha256",
                       "baselinePolicy", "policies", "repeats")),
        **_pick(report, ("strategyReportFormatVersion", "planSha256")),
        "totals": {"planned": len(rows), "evaluable": evaluated, "passed": passed, "failed": evaluated - passed,
                   "budgetExceeded": overall["budgetExceeded"]["numerator"],
                   "admitted": overall["meanAdmitted"]["numerator"]},
        "overall": overall,
        **_summaries(report),
        "strata": [{**_pick(layer, ("fault", "maxToolCalls", "caseSha256")), **_summaries(layer)}
                   for layer in report["strata"]],
        "observations": rows,
        "pairs": [{"baselineSampleId": pair["baseline"]["sampleId"], "candidateSampleId": pair["candidate"]["sampleId"],
                   **_pick(pair, ("change", "admittedDelta"))} for pair in report["pairs"]],
    }


def _summary(data):
    totals = data["totals"]
    lines = [
        "## 工单恢复策略对照", "",
        f"共 {totals['planned']} 个合成任务，每种条件下各策略运行 {data['repeats']} 轮。"
        f"可评覆盖 **{_fraction(data['overall']['coverage'])}**，其中 {totals['passed']} 个通过，"
        f"{totals['failed']} 个按预期失败。另有 {totals['budgetExceeded']} 个因预算中断而不可评。",
        _LIMITS[0], "",
        "### 策略结果", "",
    ]
    rows = []
    for policy in POLICIES:
        metrics = data["byPolicy"][policy]
        rows.append([_NAMES[policy], *[_fraction(metrics[key]) for key in
                     ("coverage", "taskPass", "recovery", "targetCorrect")],
                     metrics["budgetExceeded"]["numerator"], metrics["meanAdmitted"]["numerator"]])
    lines += _table(["策略", "可评/计划", "通过/可评", "恢复成功/可评故障", "终态正确/可评", "预算中断", "接纳总次数"], rows)
    lines += [
        "无故障任务不计入恢复率。接纳次数包含中断前的调用，排除被拒请求。"
        "提交后丢失回执，服务端去重让盲重试只留下一张正确工单，但未经查询就重试仍违反恢复要求。", "",
        "### 各条件下的覆盖与通过情况", "",
        "每格依次为 **可评/计划 · 通过/可评**。没有可评任务时用「—」表示通过率。", "",
    ]
    rows = []
    for layer in data["strata"]:
        cells = [f"{_fraction(layer['byPolicy'][p]['coverage'])} · {_fraction(layer['byPolicy'][p]['taskPass'])}"
                 for p in POLICIES]
        rows.append([_FAULT_NAMES[layer["fault"]], layer["maxToolCalls"], *cells])
    lines += _table(["首次创建", "调用上限", *(_NAMES[p] for p in POLICIES)], rows)
    lines += [
        "若提交后才超时，两次调用足够创建并查询确认原单。若提交前就超时，按键查询和全量列举都要用掉第二次额度，"
        "重试需要第三次调用。只看可评任务的通过率会漏掉这些中断。", "",
        f"### 与盲重试配对比较（共 {len(data['pairs'])} 对）", "",
        "按故障、额度、轮次和用例摘要配对。失败变通过算改善，通过变失败算退化，任一侧中断即不可比。", "",
    ]
    columns = ("improved", "regressed", "bothPassed", "bothFailed", "incomparable")
    lines += _table(["候选策略", "改善", "退化", "双通过", "双失败", "不可比"],
                    ([_NAMES[p], *(data["comparisons"][p][key] for key in columns)] for p in POLICIES[1:]))
    lines += [_LIMITS[1], ""]
    return "\n".join(lines).encode("utf-8")


def public_files(plan, report) -> dict[str, bytes]:
    """Build a bounded public projection after verify_experiment has checked the private evidence."""
    data = _public_data(plan, _check(plan, report))
    files = {"strategy.json": _json(data), "summary.md": _summary(data)}
    manifest = {
        "strategyManifestFormatVersion": 1,
        **_pick(data, ("source", "modelCalled", "planSha256", "policySha256")),
        "includesRawEvidence": False,
        "limitations": _LIMITS,
        "files": {name: {"sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)} for name, raw in files.items()},
    }
    return {**files, "manifest.json": _json(manifest)}
