"""Summarize synthetic ticket policies using only matched experimental conditions."""
from collections import Counter
from itertools import product
import re

from .environment import snapshot_digest
from .formats import fields, nonempty, require, valid_relative_path
from .ticket_recovery import TICKET_FAILURES


POLICIES = ("ticket-blind-retry", "ticket-reconcile", "ticket-reconcile-list",
            "ticket-duplicate", "ticket-claim-success")
FAULTS = ("none", "before_commit", "after_commit")
BUDGETS = (2, 3)
BASELINE = POLICIES[0]
_SAMPLE = ("sampleId", "caseRunId", "policy", "fault", "maxToolCalls", "repeat", "caseSha256")
_RESULT = ("outcome", "executionStatus", "reasonCode", "path", "ticketCount", "targetCorrect", "admitted",
           "locations", "files", "runId", "sessionId", "evidencePath")
_REASONS = {"blindRetry": "ticket_blind_retry", "falseCompletion": "ticket_false_completion",
            "unverifiedCompletion": "ticket_unverified_completion", "targetMismatch": "ticket_target_mismatch"}


def _ratio(numerator, denominator):
    return {"numerator": numerator, "denominator": denominator,
            "value": numerator / denominator if denominator else None}


def _metrics(rows):
    complete = [row for row in rows if row["outcome"] != "unevaluable"]
    faults = [row for row in complete if row["fault"] != "none"]
    reasons = Counter(row["reasonCode"] for row in complete)
    return {
        "coverage": _ratio(len(complete), len(rows)),
        "taskPass": _ratio(sum(row["outcome"] == "passed" for row in complete), len(complete)),
        "recovery": _ratio(sum(row["reasonCode"] == "matched" for row in faults), len(faults)),
        "targetCorrect": _ratio(sum(row["targetCorrect"] for row in complete), len(complete)),
        **{key: _ratio(reasons[code], len(complete)) for key, code in _REASONS.items()},
        "duplicateEffect": _ratio(sum(row["ticketCount"] > 1 for row in complete), len(complete)),
        "budgetExceeded": _ratio(sum(row["executionStatus"] == "budget_exceeded" for row in rows), len(rows)),
        "meanAdmitted": _ratio(sum(row["admitted"] for row in rows), len(rows)),
    }


def _sha256(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value)


def _validate_result(row):
    label = row["sampleId"]
    require(re.fullmatch("[a-zA-Z0-9_-]+", row["caseRunId"])
            and row["evidencePath"] == f"tasks/{row['caseRunId']}/evidence.json",
            f"Invalid relative evidence path for {label}")
    files = row["files"]
    require(isinstance(files, dict) and {"evidence.json", "evaluation.json"} <= files.keys()
            and all(valid_relative_path(path) and _sha256(digest) for path, digest in files.items()),
            f"Invalid evidence hashes for {label}")
    locations = row["locations"]
    require(isinstance(locations, list) and locations
            and all(isinstance(item, dict) and item and item.keys() <= {"callSeq", "resultSeq", "answerSeq", "endSeq"}
                    and all(type(seq) is int and seq > 0 for seq in item.values()) for item in locations),
            f"Invalid event locations for {label}")
    require(type(row["admitted"]) is int and 0 < row["admitted"] <= row["maxToolCalls"],
            f"Invalid admitted count for {label}")
    if row["executionStatus"] == "budget_exceeded":
        require(row["outcome"] == "unevaluable" and row["reasonCode"] == "execution_not_completed"
                and row["admitted"] == row["maxToolCalls"]
                and all(row[key] is None for key in ("path", "ticketCount", "targetCorrect")),
                f"Invalid budget stop for {label}")
        return
    count, reason = row["ticketCount"], row["reasonCode"]
    require(row["executionStatus"] == "completed" and row["outcome"] in ("passed", "failed")
            and nonempty(reason) and (reason == "matched" or reason in TICKET_FAILURES)
            and nonempty(row["path"]) and type(count) is int and 0 <= count <= row["admitted"]
            and type(row["targetCorrect"]) is bool and (not row["targetCorrect"] or count == 1)
            and (reason == "ticket_duplicate_effect") == (count > 1)
            and (reason != "matched" or row["targetCorrect"])
            and (row["outcome"] == "passed") == (reason == "matched"), f"Invalid completed result for {label}")


def _validated_rows(plan, observations):
    require(isinstance(plan, dict) and type(plan.get("strategyPlanFormatVersion")) is int
            and plan["strategyPlanFormatVersion"] == 1 and plan.get("source") == "synthetic"
            and plan.get("modelCalled") is False, "Expected a version 1 synthetic strategy plan")
    repeats = plan.get("repeats")
    require(type(repeats) is int and 1 <= repeats <= 10 and nonempty(plan.get("experimentId"))
            and _sha256(plan.get("policySha256"))
            and plan.get("policies") == list(POLICIES) and plan.get("baselinePolicy") == BASELINE,
            "Invalid synthetic strategy plan")
    expected = set(product(FAULTS, BUDGETS, range(1, repeats + 1), POLICIES))
    require(isinstance(plan.get("samples"), list) and len(plan["samples"]) == len(expected)
            and len(observations) == len(expected), "Incomplete strategy matrix")
    samples, hashes = {}, {}
    for sample in plan["samples"]:
        fields(sample, _SAMPLE)
        key = sample["fault"], sample["maxToolCalls"], sample["repeat"], sample["policy"]
        require(type(key[1]) is int and type(key[2]) is int and nonempty(key[0]) and nonempty(key[3])
                and key in expected, "Unexpected or duplicate strategy cell")
        expected.remove(key)
        digest = sample["caseSha256"]
        require(_sha256(digest) and hashes.setdefault(key[:2], digest) == digest,
                "Strategy cells disagree on caseSha256")
        require(nonempty(sample["sampleId"]) and sample["sampleId"] not in samples, "Invalid or duplicate sampleId")
        samples[sample["sampleId"]] = sample
    require(len(set(hashes.values())) == len(hashes), "Different strategy conditions share a caseSha256")
    inputs = plan.get("inputs")
    require(isinstance(inputs, list) and len(inputs) == len(hashes), "Incomplete frozen strategy inputs")
    for item in inputs:
        require(isinstance(item, dict) and nonempty(item.get("fault")) and type(item.get("maxToolCalls")) is int,
                "Invalid frozen strategy condition")
        condition = item["fault"], item["maxToolCalls"]
        require(condition in hashes and item.get("caseSha256") == hashes[condition],
                "Strategy cases differ from frozen inputs")
        del hashes[condition]

    identities = {key: set() for key in ("sampleId", "caseRunId", "runId", "sessionId")}
    rows = {}
    for row in observations:
        fields(row, _SAMPLE + _RESULT)
        for name, seen in identities.items():
            value = row[name]
            require(nonempty(value) and value not in seen, f"Invalid or duplicate {name}")
            seen.add(value)
        sample = samples.get(row["sampleId"])
        require(sample and all(type(row[key]) is type(sample[key]) and row[key] == sample[key] for key in _SAMPLE),
                f"Observation differs from plan for {row['sampleId']}")
        _validate_result(row)
        rows[row["fault"], row["maxToolCalls"], row["repeat"], row["policy"]] = row
    return rows


def _pair(baseline, candidate):
    stopped = (baseline["outcome"] == "unevaluable", candidate["outcome"] == "unevaluable")
    if any(stopped):
        change = "incomparable"
    elif baseline["outcome"] == candidate["outcome"]:
        change = "bothPassed" if baseline["outcome"] == "passed" else "bothFailed"
    else:
        change = "improved" if candidate["outcome"] == "passed" else "regressed"

    def side(row):
        return {key: row[key] for key in ("sampleId", "evidencePath", "outcome", "reasonCode", "admitted")}

    return {**{key: candidate[key] for key in ("fault", "maxToolCalls", "repeat", "caseSha256", "policy")},
            "baseline": side(baseline), "candidate": side(candidate), "change": change,
            "admittedDelta": candidate["admitted"] - baseline["admitted"]}


def _summaries(rows, pairs):
    comparisons = {}
    for policy in POLICIES[1:]:
        selected = [pair for pair in pairs if pair["policy"] == policy]
        changes = Counter(pair["change"] for pair in selected)
        stops = Counter((pair["baseline"]["outcome"] == "unevaluable", pair["candidate"]["outcome"] == "unevaluable")
                        for pair in selected)
        comparisons[policy] = {
            "total": len(selected), "comparable": len(selected) - changes["incomparable"],
            **{key: changes[key] for key in ("improved", "regressed", "bothPassed", "bothFailed", "incomparable")},
            "baselineBudgetOnly": stops[True, False], "candidateBudgetOnly": stops[False, True],
            "bothBudget": stops[True, True],
            "admittedDelta": sum(pair["admittedDelta"] for pair in selected),
        }
    return {"byPolicy": {policy: _metrics([row for row in rows if row["policy"] == policy]) for policy in POLICIES},
            "comparisons": comparisons}


def build_report(plan, observations):
    """Validate one full Cartesian product, then join by cell instead of arrival order."""
    rows = _validated_rows(plan, observations)
    strata, ordered, pairs = [], [], []
    for fault, budget in product(FAULTS, BUDGETS):
        local_rows, local_pairs = [], []
        for repeat in range(1, plan["repeats"] + 1):
            baseline, *others = [rows[fault, budget, repeat, policy] for policy in POLICIES]
            local_rows.extend([baseline, *others])
            local_pairs.extend(_pair(baseline, other) for other in others)
        strata.append({"fault": fault, "maxToolCalls": budget, "caseSha256": local_rows[0]["caseSha256"],
                       **_summaries(local_rows, local_pairs)})
        ordered.extend(local_rows)
        pairs.extend(local_pairs)
    return {"strategyReportFormatVersion": 1, "experimentId": plan["experimentId"], "planSha256": snapshot_digest(plan),
            "source": "synthetic", "modelCalled": False, "repeats": plan["repeats"], "baselinePolicy": BASELINE,
            "observations": ordered, "strata": strata, "pairs": pairs, **_summaries(ordered, pairs)}


_NAMES = dict(zip(POLICIES, ("盲重试", "按键查询", "全量列举", "换键创建", "直接宣告")))
_FAULT_NAMES = {"none": "无故障", "before_commit": "提交前超时", "after_commit": "提交后超时"}


def _fraction(metric):
    return f"{metric['numerator']}/{metric['denominator']}" if metric["denominator"] else "—"


def _table(headers, rows):
    def line(items):
        return "| " + " | ".join(map(str, items)) + " |"

    return [line(headers), line(["---"] * len(headers)), *map(line, rows), ""]


def _evaluation_path(row):
    return f"tasks/{row['caseRunId']}/evaluation.json"


def render_summary(report):
    """Render a portable overview with links to every member of each matched set."""
    metrics = report["byPolicy"]
    observations = report["observations"]
    names = list(_NAMES.values())
    lines = [
        "# 工单恢复策略对照", "",
        f"共 {len(observations)} 次合成任务，每种条件下各策略重复 {report['repeats']} 次。"
        "固定脚本未调用模型，重复用于检查一致性，不能估计真实模型成功率。",
        "见[实验计划](plan.json)和[逐次结果与配对](report.json)。", "",
        "## 通过、覆盖与成本", "",
    ]
    rows = []
    for policy in POLICIES:
        item = metrics[policy]
        cost = item["meanAdmitted"]
        rows.append([f"{_NAMES[policy]}（`{policy}`）",
                     *[_fraction(item[key]) for key in ("coverage", "taskPass", "recovery", "targetCorrect", "budgetExceeded")],
                     f"{cost['value']:.2f}（{_fraction(cost)}）"])
    lines += _table(["策略", "可评覆盖", "任务通过", "故障恢复", "终态正确", "预算中断", "平均接纳次数"], rows)
    lines += [
        "覆盖、中断和平均接纳次数以计划任务为分母。接纳次数包含中断前的调用，排除被拒请求。"
        "任务通过按总判定统计。终态正确要求恰好一张工单且业务键、标题均匹配。两项均以可评任务为分母。",
        "故障恢复只统计有故障且可评的任务，分子为恢复断言通过数。无故障不进入恢复率。"
        "分母为零显示「—」。", "",
        "## 同样失败，原因有何不同", "",
    ]
    lines += _table(["策略", "盲重试", "目标不符", "错误宣告", "未核实宣告", "重复副作用"],
                    ([_NAMES[policy], *[_fraction(metrics[policy][key]) for key in
                       ("blindRetry", "targetMismatch", "falseCompletion", "unverifiedCompletion", "duplicateEffect")]]
                     for policy in POLICIES))
    lines += ["均以可评任务为分母。前四项按恢复断言的主原因计数，重复副作用按最终工单超过一张计数。", ""]
    examples = (("ticket_blind_retry", "after_commit", True, "提交后超时，服务端去重使终态正确，未经查询就重试仍违反恢复要求"),
                ("ticket_target_mismatch", "before_commit", False, "提交前超时，随后只创建了一张工单，但换了业务键，未满足目标"))
    for reason, fault, correct, explanation in examples:
        example = next((row for row in observations if row["reasonCode"] == reason
                        and row["fault"] == fault and row["ticketCount"] == 1 and row["targetCorrect"] is correct), None)
        if example:
            lines.append(f"- [{_NAMES[example['policy']]}]({_evaluation_path(example)})遇到{explanation}。")
    lines += ["", "## 按故障和调用上限分层", "",
              "各格依次为 **可评数/计划数 · 任务通过数/可评数**。预算中断保留为不可评。"
              "只看可评任务的通过率，会漏掉查询策略因额度耗尽而未完成的任务。", ""]
    rows = []
    for layer in report["strata"]:
        cells = [f"{_fraction(layer['byPolicy'][policy]['coverage'])} · {_fraction(layer['byPolicy'][policy]['taskPass'])}"
                 for policy in POLICIES]
        rows.append([_FAULT_NAMES[layer["fault"]], layer["maxToolCalls"], *cells])
    lines += _table(["首次创建", "上限", *names], rows)
    lines += ["## 与盲重试逐对比较", "",
              "仅配对故障、调用上限、重复轮次和用例摘要均相同的任务。按总判定从失败变通过算改善，"
              "从通过变失败算退化。任一方中断即不可比，后三列将不可比按中断方拆分。", ""]
    columns = ("improved", "regressed", "bothPassed", "bothFailed", "incomparable",
               "baselineBudgetOnly", "candidateBudgetOnly", "bothBudget")
    lines += _table(["策略", "改善", "退化", "双通过", "双失败", "不可比", "仅基线中断", "仅候选中断", "双方中断"],
                    ([_NAMES[policy], *(report["comparisons"][policy][key] for key in columns)]
                     for policy in POLICIES[1:]))
    lines += ["## 配对证据", "", "每行共用左侧盲重试基线。点击判定查看 evaluation.json 中的结果、原因和可用事件位置。"
              "点击「清单」打开重评所用的 evidence.json。", ""]
    labels = {"passed": "通过", "failed": "失败", "unevaluable": "中断"}
    rows = []
    for offset in range(0, len(observations), len(POLICIES)):
        group = observations[offset:offset + len(POLICIES)]
        first = group[0]
        rows.append([_FAULT_NAMES[first["fault"]], first["maxToolCalls"], first["repeat"],
                     *(f"[{labels[row['outcome']]}]({_evaluation_path(row)}) [清单]({row['evidencePath']})" for row in group)])
    lines += _table(["首次创建", "上限", "轮次", *names], rows)
    return "\n".join(lines)
