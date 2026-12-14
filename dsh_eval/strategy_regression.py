"""Capture or compare frozen, model-free ticket strategies and locate the first trace difference."""
import argparse
from collections import Counter
from contextlib import ExitStack
import hashlib
from itertools import product
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import quote
from uuid import uuid4

from .candidate import _directory, _publish, _stage
from .formats import require
from .runner import ROOT
from .strategy_divergence import first_divergence, inspect_behavior
from .strategy_experiment import _files, _json
from .strategy_report import BUDGETS, FAULTS, POLICIES, _FAULT_NAMES, _table
from .strategy_versions import assert_unchanged, capture_version, load_version


_INPUT_ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, OverflowError, IndexError)
_CHANGES = {"bothPassed": "双方通过", "bothFailed": "双方失败", "regressed": "退化",
            "improved": "改善", "incomparable": "不可比"}
_SIDES = {"baseline": "基线", "candidate": "候选"}
_DIFFERENCES = {"tool_name": "工具不同", "tool_arguments": "工具参数不同", "tool_result": "工具返回不同",
                "answer": "回答不同", "termination": "结束原因不同", "event_type": "事件类型不同",
                "length": "事件数量不同"}
_REASONS = {"matched": "满足要求", "ticket_blind_retry": "盲重试", "ticket_target_mismatch": "工单目标不符",
            "ticket_duplicate_effect": "重复创建", "ticket_false_completion": "未建单却报告完成",
            "ticket_not_created": "未建单", "ticket_redundant_create": "确认成功后又创建",
            "ticket_unverified": "未核实创建结果", "ticket_premature_answer": "操作结束前报告完成",
            "final_text_mismatch": "最终回答不符",
            "ticket_unverified_completion": "未核实即报告完成", "execution_not_completed": "预算中断",
            "missing_evidence": "缺少证据", "invalid_evidence": "证据核验失败", "capture_error": "采集错误",
            "capture_interrupted": "采集中断", "not_started": "未开始"}
_MISSING = {"missing": "missing_evidence", "error": "capture_error", "interrupted": "capture_interrupted",
            "not_started": "not_started"}


def _relative(path, directory):
    try:
        return Path(os.path.relpath(path, directory)).as_posix()
    except ValueError:  # Different Windows drives.
        return path.as_posix()


def _output(path, *sources):
    # Also validate the path when neither source exists (or during demo setup).
    existing = next((source for source in sources if Path(source).exists()), Path(__file__))
    target, destination = _directory(path, existing)
    require(destination is not None, "Use a new output directory")
    directory = target.resolve()
    for source in sources:
        origin = Path(source).resolve()
        require(not directory.is_relative_to(origin) and not origin.is_relative_to(directory),
                "Output and source directories must be disjoint")
    return directory, destination.resolve()


def _observe(version, sample, output):
    row = {name: sample[name] for name in
           ("sampleId", "caseRunId", "experimentId", "policy", "caseSha256", "captureStatus")}
    if not sample["files"]:
        return {**row, "outcome": "unevaluable", "reasonCode": _MISSING[sample["captureStatus"]]}, None
    task = Path(version["directory"]) / "tasks" / sample["caseRunId"]
    try:
        behavior = inspect_behavior(task, sample)
        stem = hashlib.sha256(behavior["sessionId"].encode()).hexdigest()
        trace = task / "traces" / behavior["runId"] / (stem + ".jsonl")
        steps = behavior.pop("steps")
        return {**row, **behavior, "tracePath": _relative(trace, output),
                "evidencePath": _relative(task / "evidence.json", output),
                "evaluationPath": _relative(task / "evaluation.json", output)}, steps
    except _INPUT_ERRORS as error:
        return {**row, "outcome": "unevaluable", "reasonCode": "invalid_evidence",
                "error": type(error).__name__}, None


def _index(version, budgets, output):
    rows = {}
    for sample in version["samples"]:
        key = sample["fault"], sample["maxToolCalls"], sample["repeat"]
        require(key not in rows, "Duplicate strategy condition")
        if key[1] in budgets:
            rows[key] = _observe(version, sample, output)
    return rows


def _pair(key, baseline, candidate):
    fault, budget, repeat = key
    left, left_steps = baseline.get(key, (None, None))
    right, right_steps = candidate.get(key, (None, None))
    gaps = []
    divergence = digest = None
    if left and right:
        if left["caseSha256"] != right["caseSha256"]:
            gaps.append("case_sha256_mismatch")
        elif any(left.get(field) and left[field] == right.get(field) for field in ("caseRunId", "runId", "sessionId")):
            gaps.append("shared_task_identity")
        else:
            digest = left["caseSha256"]
            # Even a budget stop may have a verified prefix. Keep this independent of the gate.
            if left_steps is not None and right_steps is not None:
                try:
                    divergence = first_divergence(left_steps, right_steps)
                except _INPUT_ERRORS:
                    gaps.append("invalid_divergence")
    for side, row in (("baseline", left), ("candidate", right)):
        if row is None:
            gaps.append(f"{side}_missing_sample")
        elif row["outcome"] not in ("passed", "failed"):
            gaps.append(f"{side}_{row['reasonCode']}")
    if gaps:
        change = "incomparable"
    elif left["outcome"] == right["outcome"]:
        change = "bothPassed" if left["outcome"] == "passed" else "bothFailed"
    else:
        change = "regressed" if left["outcome"] == "passed" else "improved"
    return {"fault": fault, "maxToolCalls": budget, "repeat": repeat, "caseSha256": digest,
            "baseline": left, "candidate": right, "change": change, "gaps": gaps, "firstDivergence": divergence}


def _source_error(side, code, error, path, policy, output):
    # Parser messages can include arbitrary archive text, even unencodable JSON keys.
    return {"side": side, "code": code, "detail": type(error).__name__,
            "directory": _relative(Path(path).absolute(), output), "policy": policy}


def _collect(sources, budgets, output):
    versions, rows, errors, cache = {}, {}, [], {}
    for side, (path, policy) in sources.items():
        try:
            version = load_version(path, policy, cache=cache)
            rows[side] = _index(version, budgets, output)
            versions[side] = version
        except _INPUT_ERRORS as error:
            errors.append(_source_error(side, "invalid_source", error, path, policy, output))
    return versions, rows, errors


def _report(versions, rows, errors, budget, keys, output):
    metadata = dict.fromkeys(_SIDES)
    for side, version in versions.items():
        metadata[side] = {field: version[field] for field in
                          ("experimentId", "policy", "policySha256", "versionSha256", "repeats",
                           "archiveKind", "archiveSha256")}
        metadata[side]["directory"] = _relative(Path(version["directory"]), output)
    pairs = [_pair(key, rows.get("baseline", {}), rows.get("candidate", {})) for key in keys]
    changes = Counter(pair["change"] for pair in pairs)
    counts = {key: changes[key] for key in _CHANGES}
    counts.update(total=len(pairs), comparable=len(pairs) - counts["incomparable"],
                  diverged=sum(pair["firstDivergence"] is not None for pair in pairs))
    complete = not errors and bool(pairs) and counts["incomparable"] == 0
    code = 2 if not complete else 1 if counts["regressed"] else 0
    return {"strategyRegressionFormatVersion": 1, "source": "synthetic", "modelCalled": False,
            "status": "invalid_source" if errors else "compared", "outcome": ("passed", "failed", "unevaluable")[code],
            "exitCode": code, "hasRegressions": counts["regressed"] > 0, "counts": counts, "budget": budget,
            **metadata, "pairs": pairs, "errors": errors}


def _link(label, path):
    destination = Path(path).as_uri() if Path(path).is_absolute() else quote(path, safe="/")
    return f"[{label}]({destination})"


def _sample_text(row):
    if not row:
        return "缺少样本"
    reason = _REASONS.get(row["reasonCode"], row["reasonCode"])
    if "tracePath" not in row:
        return f"{row['sampleId']} · {reason}"
    tickets = "—" if row["ticketCount"] is None else str(row["ticketCount"])
    verdict = _link(row["outcome"], row["evaluationPath"])
    sample = _link(row["sampleId"], row["evidencePath"])
    return f"{sample} {verdict} {reason} · {tickets} / {row['admitted']}"


def _location(row, event, kind):
    if event is None:
        return "无后续事件"
    seq = (f"{event['callSeq']}/{event['resultSeq']}" if event.get("callSeq") is not None
           else str(event["seq"]))
    link = _link(f"{event.get('name') or event['type']} seq {seq}", row["tracePath"])
    if kind == "tool_arguments":
        args = json.dumps(event["arguments"], sort_keys=True, ensure_ascii=False)
        # Keep untrusted tool arguments inside their own Markdown table cell.
        link += " " + re.sub(r"[&<>|`\\*~\[\]()!]", lambda match: f"&#{ord(match[0])};", args)
    return link


def _divergence_text(pair):
    diff = pair["firstDivergence"]
    if diff is None:
        return "—" if pair["gaps"] else "一致"
    operations = " → ".join(_location(pair[side], diff[side], diff["kind"]) for side in _SIDES)
    where = f"第 {diff['toolIndex']} 次工具调用" if diff["toolIndex"] else f"第 {diff['step']} 步"
    return f"{where}，{_DIFFERENCES[diff['kind']]} · {operations}"


def render_summary(report):
    counts = report["counts"]
    lines = ["# 工单恢复策略回归", "",
             f"**{report['outcome']}（退出 {report['exitCode']}）** · 工具额度 {report['budget']} · "
             f"可比 {counts['comparable']}/{counts['total']} · 退化 {counts['regressed']} · 改善 {counts['improved']} · "
             f"不可比 {counts['incomparable']} · 有行为分歧 {counts['diverged']}", "",
             "仅对照固定合成策略，未调用模型。通过变失败计为退化，改善不能抵消退化。覆盖不足时退出 2。"
             "行为分歧单独列出，包括预算中断前可核实的步骤。", ""]
    left, right = report["baseline"], report["candidate"]
    if left and right and left["policySha256"] == right["policySha256"] and left["policy"] != right["policy"]:
        lines += ["两侧使用同一份脚本中的不同策略。", ""]
    for side, label in _SIDES.items():
        version = report[side]
        if version:
            lines += [f"- {label} `{version['policy']}`，实验 `{version['experimentId']}`，"
                      f"策略版本 `{version['versionSha256']}`，脚本 SHA-256 `{version['policySha256']}`。"]
    for error in report["errors"]:
        lines.append(f"- **{_SIDES[error['side']]}来源未通过核验**（`{error['code']}`）。")
    lines += ["", "点击样本编号查看证据清单，点击判分查看评测，点击首处分歧查看轨迹。"
              "工具事件的 seq 依次为调用和结果序号。未确认工单数显示为「—」。"
              "[详细报告](report.json)记录双方身份、用例摘要、分歧参数与缺口详情。", ""]
    rows = []
    for pair in report["pairs"]:
        gaps = "、".join(pair["gaps"])
        rows.append([_FAULT_NAMES[pair["fault"]], pair["maxToolCalls"], pair["repeat"],
                     *(_sample_text(pair[side]) for side in _SIDES),
                     _CHANGES[pair["change"]] + (" · " + gaps if gaps else ""), _divergence_text(pair)])
    lines += _table(["故障", "额度", "轮次", "基线 · 工单 / 接纳", "候选 · 工单 / 接纳", "判定", "首处分歧"], rows)
    return "\n".join(lines)


def compare_versions(baseline, candidate, output_dir, *, baseline_policy=None, candidate_policy=None, budget="3"):
    """Read the archives offline and publish a local diagnostic report for all three gate outcomes."""
    budget = str(budget)
    require(budget in ("2", "3", "all"), "Expected a tool budget of 2, 3 or all")
    output, destination = _output(output_dir, baseline, candidate)
    budgets = BUDGETS if budget == "all" else (int(budget),)
    sources = {"baseline": (baseline, baseline_policy), "candidate": (candidate, candidate_policy)}
    versions, rows, errors = _collect(sources, budgets, output)
    repeats = max((version["repeats"] for version in versions.values()), default=0)
    keys = list(product(FAULTS, budgets, range(1, repeats + 1)))
    while True:
        report = _report(versions, rows, errors, budget, keys, output)
        files = {"report.json": _json(report), "summary.md": render_summary(report).encode("utf-8")}
        with ExitStack() as cleanup:
            stage, directory = _stage(output, destination, files, cleanup)
            _files(directory, files)
            # On a late change, discard the staging area and all claims from that source.
            changed = False
            for side, version in list(versions.items()):
                try:
                    assert_unchanged(version)
                except _INPUT_ERRORS as error:
                    errors.append(_source_error(side, "source_changed", error, *sources[side], output))
                    del rows[side], versions[side]
                    changed = True
            if changed:
                continue
            require(_output(output_dir, baseline, candidate) == (output, destination), "Output path changed")
            _publish(stage, destination)
            cleanup.pop_all()
        return report


def _print_gate(directory, report):
    counts = report["counts"]
    print(f"{directory.name}: {report['outcome']} exit={report['exitCode']} "
          f"comparable={counts['comparable']}/{counts['total']} regressed={counts['regressed']} "
          f"improved={counts['improved']} diverged={counts['diverged']} {directory / 'summary.md'}")
    for error in report["errors"]:
        print(f"{error['side']} {error['code']}: {error['detail']}", file=sys.stderr)


def run_demo(output_dir=None):
    """Check the gates on three separately captured policies from the same synthetic script."""
    root, _ = _output(output_dir if output_dir is not None else ROOT / "runs/strategy-regression" / str(uuid4()))
    root.mkdir(parents=True)
    print("source=synthetic modelCalled=false · same script, different policies")
    for name, policy in (("baseline", "ticket-reconcile"), ("candidate", "ticket-blind-retry"),
                         ("fixed", "ticket-reconcile-list")):
        capture_version(root / name, policy)
    scenarios = [
        ("regression", "baseline", "candidate", "3", 1, 2, 0, 0),
        ("equivalent", "baseline", "fixed", "3", 0, 0, 0, 0),
        ("incomplete", "baseline", "candidate", "all", 2, 3, 0, 1),
        ("fixed-check", "candidate", "fixed", "3", 0, 0, 2, 0),
    ]
    for name, old, new, budget, code, regressions, improvements, gaps in scenarios:
        report = compare_versions(root / old, root / new, root / name, budget=budget)
        _print_gate(root / name, report)
        left, right, counts = report["baseline"], report["candidate"], report["counts"]
        total = 6 if budget == "all" else 3
        require(not report["errors"] and left["policySha256"] == right["policySha256"]
                and left["versionSha256"] != right["versionSha256"] and left["experimentId"] != right["experimentId"]
                and report["exitCode"] == code and counts["regressed"] == regressions
                and counts["improved"] == improvements and counts["incomparable"] == gaps
                and counts["total"] == total and counts["bothPassed"] == total - regressions - improvements - gaps
                and counts["bothFailed"] == 0 and counts["diverged"] == (4 if budget == "all" else 2),
                f"Unexpected gates for {name}")
        after, = (pair for pair in report["pairs"] if pair["fault"] == "after_commit" and pair["maxToolCalls"] == 3)
        diff = after["firstDivergence"]
        operations = {"baseline": "eval_get_ticket", "candidate": "eval_create_ticket", "fixed": "eval_list_tickets"}
        require(diff["kind"] == "tool_name" and diff["toolIndex"] == 2
                and diff["baseline"]["name"] == operations[old] and diff["candidate"]["name"] == operations[new]
                and all(after[side]["targetCorrect"] is True and after[side]["ticketCount"] == 1
                        and diff[side]["callSeq"] == 4 and diff[side]["resultSeq"] == 5 for side in _SIDES)
                and (new != "candidate" or after["candidate"]["reasonCode"] == "ticket_blind_retry"),
                f"Unexpected divergence for {name}")
        if gaps:
            stopped, = (pair for pair in report["pairs"] if pair["change"] == "incomparable")
            require(stopped["fault"] == "before_commit" and stopped["maxToolCalls"] == 2
                    and stopped["baseline"]["executionStatus"] == "budget_exceeded", "Expected a budget stop")
    return root


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    actions = parser.add_subparsers(dest="action", required=True)
    capture = actions.add_parser("capture", help="Run one fixed synthetic policy.", allow_abbrev=False)
    capture.add_argument("--policy", choices=POLICIES, required=True)
    capture.add_argument("--repeats", type=int, choices=range(1, 11), default=1)
    capture.add_argument("--output-dir", type=Path, required=True)
    compare = actions.add_parser("compare", help="Gate two archived strategies offline.", allow_abbrev=False)
    for side in _SIDES:
        compare.add_argument(f"--{side}", type=Path, required=True)
        compare.add_argument(f"--{side}-policy", choices=POLICIES, help="Required for a full strategy experiment.")
    compare.add_argument("--budget", choices=("2", "3", "all"), default="3")
    compare.add_argument("--output-dir", type=Path, required=True)
    demo = actions.add_parser("demo", help="Demonstrate all gate outcomes on synthetic policies.", allow_abbrev=False)
    demo.add_argument("--output-dir", type=Path)
    try:
        args = parser.parse_args(argv)
        if args.action == "capture":
            version = capture_version(args.output_dir, args.policy, args.repeats)
            print(f"source=synthetic modelCalled=false policy={args.policy} versionSha256={version['versionSha256']} "
                  f"samples={len(version['samples'])} {version['directory']}")
        elif args.action == "demo":
            print(f"Verified synthetic strategy gates in {run_demo(args.output_dir)}")
        else:
            report = compare_versions(args.baseline, args.candidate, args.output_dir, budget=args.budget,
                                      baseline_policy=args.baseline_policy, candidate_policy=args.candidate_policy)
            _print_gate(args.output_dir.resolve(), report)
            return report["exitCode"]
    except SystemExit as error:
        return error.code
    except KeyboardInterrupt:
        return 130
    except _INPUT_ERRORS as error:
        print(f"Strategy regression failed: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
