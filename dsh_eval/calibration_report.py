"""Compare reviewed samples without disclosing the remaining blind cards."""
import json
import re

from .assertion_comparison import _indexed_rows
from .candidate_focus import _locations
from .diagnostics import assertion_causes
from .environment import snapshot_digest
from .formats import nonempty_unicode, require


_LABEL = {"passed": "通过", "failed": "失败", "unevaluable": "不可评"}
_SOURCE = {"live": "真实来源", "synthetic": "合成来源"}
_RECOGNIZED = {"true": "认出旧例", "false": "未标记认出"}
_CHANGE = {"toward": "转为一致", "away": "转为分歧", "stillAgree": "保持一致",
           "stillDisagree": "仍有分歧", "incomparable": "不可比较"}
_NOTICE = "人工判断是参考，未经仲裁不能称误判或准确率。已判样本可能是便利抽样，分歧比例不代表总体。"


def _counts(samples, side):
    matrix = {human: dict.fromkeys(_LABEL, 0) for human in _LABEL}
    for sample in samples:
        matrix[sample["judgment"]["label"]][sample[side]] += 1

    def direction(human, program):
        row = matrix[human]
        denominator = row["passed"] + row["failed"]
        return {"numerator": row[program], "denominator": denominator,
                "value": row[program] / denominator if denominator else None}

    incomparable = {"humanOnly": matrix["unevaluable"]["passed"] + matrix["unevaluable"]["failed"],
                    "programOnly": matrix["passed"]["unevaluable"] + matrix["failed"]["unevaluable"],
                    "both": matrix["unevaluable"]["unevaluable"]}
    return {"count": len(samples), "matrix": matrix, "unevaluable": incomparable,
            "comparable": len(samples) - sum(incomparable.values()),
            "humanFailedProgramPassed": direction("failed", "passed"),
            "humanPassedProgramFailed": direction("passed", "failed")}


def _summary(samples, side):
    def groups(keys, select):
        return {key: _counts(rows, side) for key in keys
                if (rows := [sample for sample in samples if select(sample) == key])}

    return {"overall": _counts(samples, side),
            "bySource": groups(_SOURCE, lambda s: s["source"]),
            "byRecognized": groups(_RECOGNIZED, lambda s: str(s["judgment"]["recognized"]).lower())}


def _diagnostics(evaluation):
    """Project only verified reason codes, local rule numbers and event positions."""
    causes = assertion_causes(evaluation)
    result = {"status": causes["status"], "rootIssues": [], "blockedAssertions": [],
              "globalGates": [], "unclassified": []}
    groups, metadata = {}, {}
    if causes["status"] == "available":
        for role in causes["byRole"].values():
            for group in ("rootIssues", "blockedAssertions", "globalGates"):
                for entry in role[group]:
                    groups[entry["id"]] = group
        metadata = {item["id"]: item for item in evaluation["assertionDiagnostics"]["results"]}
    else:
        result["reasonCode"] = causes["reasonCode"]

    rows = evaluation["assertions"]["results"]
    numbers = {row["id"]: i for i, row in enumerate(rows, 1)}
    for row in rows:
        if row["outcome"] == "passed":
            continue
        key = row["id"]
        info = metadata.get(key, {})
        item = {"position": numbers[key], "type": row["type"], "role": row.get("role", "required"),
                "outcome": row["outcome"], "reasonCode": info.get("reasonCode"),
                "locations": _locations(row.get("evidence"))}
        if "blockedBy" in info:
            item["blockedBy"] = [numbers[identifier] for identifier in info["blockedBy"]]
            item["observedLocations"] = _locations(info.get("observedMatches"))
        result[groups.get(key, "unclassified")].append(item)
    return result


def _rule_change(row, human):
    fresh, candidate = row["fresh"], row["candidate"]
    before, after = fresh["outcome"], candidate["outcome"]
    if "unevaluable" in (human, before, after):
        agreement = "incomparable"
    elif before == after:
        agreement = "stillAgree" if before == human else "stillDisagree"
    else:
        agreement = "toward" if after == human else "away"

    left, right = _indexed_rows(fresh), _indexed_rows(candidate)
    rules = []
    for key in dict.fromkeys([*left, *right]):
        a, b = left.get(key, {}), right.get(key, {})
        old, new = a.get("definition", {}), b.get("definition", {})
        fields = sorted(name for name in (old.keys() | new.keys()) - {"id"}
                        if snapshot_digest(old.get(name)) != snapshot_digest(new.get(name)))
        if fields or a.get("position") != b.get("position"):
            rules.append({"beforePosition": a.get("position"), "afterPosition": b.get("position"),
                          "changedFields": fields})
    return {"id": row["id"], "human": human, "before": before, "after": after,
            "beforeAssertionsSha256": snapshot_digest(fresh["case"]["assertions"]),
            "afterAssertionsSha256": snapshot_digest(candidate["case"]["assertions"]),
            "agreement": agreement, "rules": rules}


def build_report(rows):
    """Rows contain validated source evaluations. Never inspect unjudged outcomes."""
    seen, tasks = set(), set()
    pending, samples, changes = [], [], []
    for row in rows:
        key, judgment = row["id"], row["judgment"]
        require(isinstance(key, str) and re.fullmatch("[0-9]{2,}", key) and key not in seen,
                "Invalid or duplicate blind identifier")
        seen.add(key)
        if judgment is None:
            pending.append(key)
            continue
        require(isinstance(judgment, dict) and judgment.get("label") in _LABEL
                and nonempty_unicode(judgment.get("reason")) and type(judgment.get("recognized")) is bool
                and type(judgment.get("prior", False)) is bool,
                "Invalid human judgment")
        task = row["caseRunId"]
        require(nonempty_unicode(task) and task not in tasks and row["source"] in _SOURCE,
                "Invalid or duplicate calibration task")
        tasks.add(task)
        saved, fresh = row["saved"], row["fresh"]
        for side in ("saved", "fresh", "candidate"):
            evaluation = row.get(side)
            if side == "candidate" and evaluation is None:
                continue
            require(isinstance(evaluation, dict) and evaluation.get("caseRunId") == task
                    and evaluation.get("source") == row["source"] and evaluation.get("outcome") in _LABEL,
                    "Calibration identity or outcome mismatch")
        samples.append({"id": key, "source": row["source"],
                        "judgment": {"label": judgment["label"], "reason": judgment["reason"],
                                     "recognized": judgment["recognized"], "prior": judgment.get("prior", False)},
                        "saved": saved["outcome"], "fresh": fresh["outcome"],
                        "savedDiagnosticsStatus": assertion_causes(saved)["status"],
                        "diagnostics": _diagnostics(fresh)})
        if row.get("candidate") is not None:
            changes.append(_rule_change(row, judgment["label"]))
    return {"calibrationReportFormatVersion": 1, "modelCalled": False, "notice": _NOTICE,
            "total": len(seen), "judged": len(samples), "pending": len(pending), "pendingIds": pending,
            "saved": _summary(samples, "saved"), "fresh": _summary(samples, "fresh"),
            "samples": samples, "ruleChanges": changes}


def _ratio(value):
    if value["value"] is None:
        return "—（无分母）"
    return f"{value['numerator']}/{value['denominator']}（{value['value']:.1%}）"


def _summary_lines(summary):
    groups = [("全部已判", summary["overall"])]
    for key, names in (("bySource", _SOURCE), ("byRecognized", _RECOGNIZED)):
        groups.extend((names[group], counts) for group, counts in summary[key].items())
    yield "| 分组 | 人工判定 | 程序通过 | 程序失败 | 程序不可评 |"
    yield "| --- | --- | ---: | ---: | ---: |"
    for group, counts in groups:
        for human, row in counts["matrix"].items():
            yield f"| {group} | {_LABEL[human]} | {row['passed']} | {row['failed']} | {row['unevaluable']} |"
    yield ""
    yield "| 分组 | 可比 / 已判 | 人失败、程序通过 | 人通过、程序失败 | 仅人不可评 | 仅程序不可评 | 均不可评 |"
    yield "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"
    for group, counts in groups:
        excluded = counts["unevaluable"]
        yield (f"| {group} | {counts['comparable']} / {counts['count']} | "
               f"{_ratio(counts['humanFailedProgramPassed'])} | {_ratio(counts['humanPassedProgramFailed'])} | "
               f"{excluded['humanOnly']} | {excluded['programOnly']} | {excluded['both']} |")


def _positions(entries):
    return "、".join(" ".join(f"{name}={seq}" for name, seq in entry.items()) for entry in entries) or "无"


def _sample_lines(sample):
    judgment, diagnostics = sample["judgment"], sample["diagnostics"]
    recognized = _RECOGNIZED[str(judgment["recognized"]).lower()]
    provenance = "既有判读转录" if judgment["prior"] else "本轮录入"
    yield f"### {sample['id']} · {_SOURCE[sample['source']]} · {recognized} · {provenance}"
    yield ""
    yield (f"人工{_LABEL[judgment['label']]}，保存结果{_LABEL[sample['saved']]}，"
           f"当前重评{_LABEL[sample['fresh']]}。人工理由如下。")
    yield ""
    # A single indented JSON string keeps line breaks and Markdown delimiters inert.
    reason = json.dumps(judgment["reason"], ensure_ascii=False)
    yield "    " + re.sub(r"[<>\x85\u2028-\u202e\u2066-\u2069]", lambda m: f"\\u{ord(m[0]):04x}", reason)
    yield ""
    if sample["savedDiagnosticsStatus"] != "available":
        yield "保存结果的断言诊断不可用。"
    if diagnostics["status"] != "available":
        yield f"当前断言诊断不可用（{diagnostics['reasonCode']}）。"
    for group, name in (("rootIssues", "独立根因"), ("blockedAssertions", "依赖受阻"),
                        ("globalGates", "全局限制"), ("unclassified", "未归因")):
        for item in diagnostics[group]:
            role = "必需" if item["role"] == "required" else "诊断"
            code = item["reasonCode"] or "无原因码"
            detail = f"事件位置 {_positions(item['locations'])}"
            if group == "blockedAssertions":
                detail = f"受阻于规则 {item['blockedBy'][0]}，仅观察到的匹配位置 {_positions(item['observedLocations'])}"
            yield (f"- {name} · {role}规则 {item['position']}（{item['type']}，{item['outcome']}）"
                   f" · {code} · {detail}")
    yield ""


def render_report(report):
    """Render only the bounded projections from build_report."""
    lines = ["# 人工校准报告", "", report["notice"], "",
             f"共 {report['total']} 条，已判 {report['judged']} 条，待判 {report['pending']} 条。本次未调用模型。",
             "", "待判编号 " + ("、".join(report["pendingIds"]) or "无"), "",
             "两组统计仅纳入已判样本。分歧率按人工失败、人工通过分别计算，仅计入双方均可二分类的样本。"
             "来源和是否认出旧例分别分组，各组不能重复相加。未标记认出不保证独立盲评。", ""]
    for side, title in (("saved", "保存结果"), ("fresh", "当前重评")):
        lines.extend([f"## {title}", "", *_summary_lines(report[side]), ""])
    lines.extend(["## 逐条对照与当前重评诊断", ""])
    if not report["samples"]:
        lines.append("暂无已判样本。")
    for sample in report["samples"]:
        lines.extend(_sample_lines(sample))
    if report["ruleChanges"]:
        lines.extend(["## 同轨迹候选规则", "", "以下变更以当前重评为基准，单独展示，不计入上述统计。", ""])
        for change in report["ruleChanges"]:
            lines.append(f"- {change['id']} · 人工{_LABEL[change['human']]} · {_LABEL[change['before']]} → "
                         f"{_LABEL[change['after']]} · {_CHANGE[change['agreement']]}")
            lines.append(f"  - 原断言 SHA-256 {change['beforeAssertionsSha256']}")
            lines.append(f"  - 候选断言 SHA-256 {change['afterAssertionsSha256']}")
            for rule in change["rules"]:
                fields = "、".join(rule["changedFields"]) or "仅位置变化"
                lines.append(f"  - 规则 {rule['beforePosition'] or '无'} → {rule['afterPosition'] or '无'} · {fields}")
    return "\n".join(lines).rstrip() + "\n"
