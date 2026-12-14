"""Check the grader with a fixed synthetic suite and ten isolated mutations."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import sys
from uuid import uuid4

from .archive_paths import _is_link
from .diagnostics import REASON_CODES
from .formats import nonempty, require
from .grader_cases import build_cases
from .grader_mutants import MUTANTS, WORKER_FILES, run_variant
from .strategy_experiment import ROOT, _directory, _files, _inventory, _json, _read
from .strategy_report import _sha256


_SOURCES = (
    *WORKER_FILES, "dsh_eval/diagnostics.py", "dsh_eval/grader_cases.py", "dsh_eval/grader_mutation.py",
    "dsh_eval/runner.py", "scripts/fixtures/mutation-adapter.js", "scripts/fixtures/ticket-policy.js",
    "scripts/case-host.js", "scripts/lib/tool-bridge.js", "scripts/lib/host.js", "scripts/lib/model-providers.js",
    "fixtures/evaluation/rename-confirmation.case.json", "fixtures/evaluation/rename-no-overwrite.case.json",
    "fixtures/evaluation/ticket-before-commit.case.json", "fixtures/evaluation/ticket-after-commit.case.json",
)
_PROVENANCE = {"source": "synthetic", "modelCalled": False}
_EXCLUDED = ("invalid", "timeout", "error", "not_run", "unverified")


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _sources():
    for parent in {(ROOT / name).parent for name in _SOURCES}:
        _directory(parent)
    return {name: _digest(_read(ROOT / name)) for name in _SOURCES}


def _inputs(root):
    """Include referenced traces, status and runtime files, even when shared by several cases."""
    pending, hashes = [root / "cases"], {}
    while pending:
        directory = pending.pop()
        require(not _is_link(directory), "Unexpected input link")
        for path in sorted(directory.iterdir()):
            require(not _is_link(path), "Unexpected input link")
            if path.is_dir():
                pending.append(path)
            else:
                hashes[path.relative_to(root).as_posix()] = _digest(_read(path))
    return hashes


def _select(result, expected):
    """Project to declared checks only. A missing verdict is a broken run, never a kill."""
    require(result["outcome"] in ("passed", "failed", "unevaluable"), "Invalid task outcome")
    rows = result["assertions"]
    invalid_budget = any(item["reasonCode"] == "evaluation_evidence_invalid"
                         for item in expected["assertions"].values())
    for key, item in rows.items():
        status, code = item["outcome"], item["reasonCode"]
        require(nonempty(key) and code in REASON_CODES
                and code not in ("recording_not_complete", "execution_not_completed"), "Invalid assertion observation")
        require(code != "evaluation_evidence_invalid" or invalid_budget, "Unexpected evaluation failure")
        allowed = (("passed",) if code == "matched" else
                   ("failed", "insufficient_evidence") if code == "dependency_not_passed" else
                   ("insufficient_evidence",) if code in ("environment_snapshot_missing", "tool_evidence_missing",
                                                         "evaluation_evidence_invalid") else ("failed",))
        require(status in allowed, "Invalid assertion outcome for reason code")
    assertions = {key: {"outcome": rows[key]["outcome"], "reasonCode": rows[key]["reasonCode"]}
                  for key in expected["assertions"]}
    require(assertions, "No selected assertions")
    return {"outcome": result["outcome"], "assertions": assertions}


def _prepare(root, suite):
    sources = _sources()
    generated = build_cases(root / "cases")
    _inventory(_directory(root), ("cases",))
    inputs = _inputs(root)
    samples = []
    for row in generated:
        require(row["suite"] in ("core", "extended") and nonempty(row["id"]), "Invalid sample")
        if suite == "core" and row["suite"] != "core":
            continue
        sample = {key: row[key] for key in ("id", "name", "suite")}
        for key in ("casePath", "evidencePath"):
            path = Path(row[key]).relative_to(root).as_posix()
            require(path in inputs, "Unlisted synthetic input")
            sample[key] = path
        sample["expected"] = _select(row["expected"], row["expected"])
        samples.append(sample)
    require(len({row["id"] for row in samples}) == len(samples)
            and {row["suite"] for row in samples} == ({"core"} if suite == "core" else {"core", "extended"}),
            "Incomplete suite or duplicate sample")
    mutants = [{key: row[key] for key in ("id", "name", "module", "description")} for row in MUTANTS]
    require(len({row["id"] for row in mutants}) == len(mutants) == 10
            and all(row["module"] in sources for row in mutants), "Incomplete mutation catalog")
    plan = {"graderMutationPlanFormatVersion": 1, **_PROVENANCE, "suite": suite,
            "samples": samples, "mutants": mutants, "inputsSha256": inputs, "sourcesSha256": sources}
    _files(root, {"plan.json": _json(plan)}, write=True)
    return plan


def _integrity(root, plan):
    try:
        _directory(root)
        _inventory(root, ("cases", "plan.json"))
        if _read(root / "plan.json") != _json(plan):
            return "plan_changed"
        if _inputs(root) != plan["inputsSha256"]:
            return "inputs_changed"
        if _sources() != plan["sourcesSha256"]:
            return "sources_changed"
    except (OSError, ValueError):
        return "inventory_changed"
    return None


def _differences(sample, actual):
    identity = sample["id"]
    expected = sample["expected"]
    if expected["outcome"] != actual["outcome"]:
        yield {"sampleId": identity, "field": "outcome",
               "expected": expected["outcome"], "actual": actual["outcome"]}
    for key, assertion in expected["assertions"].items():
        observed = actual["assertions"][key]
        for field in ("outcome", "reasonCode"):
            if assertion[field] != observed[field]:
                yield {"sampleId": identity, "assertionId": key, "field": field,
                       "expected": assertion[field], "actual": observed[field]}


def _observe(root, plan, mutant):
    # Keep the oracle in this process, out of the worker request.
    samples = [{"id": row["id"], "casePath": str(root / row["casePath"]),
                "evidencePath": str(root / row["evidencePath"])} for row in plan["samples"]]
    hashes = {}
    try:
        observation = run_variant(mutant["id"] if mutant else None, samples)
        source, mutated = observation["sourceSha256"], observation["mutatedSha256"]
        require(all(value is None or _sha256(value) for value in (source, mutated)), "Invalid source hashes")
        hashes = {"sourceSha256": source, "mutatedSha256": mutated}
        status = observation["status"]
        if status in ("invalid", "error", "timeout"):
            code = observation.get("error")
            safe = isinstance(code, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", code)
            return {**hashes, "status": status, "error": code if safe else "worker_failure"}
        require(status == "ok", "Unknown worker status")
        if not mutant and (source is not None or mutated is not None):
            return {**hashes, "status": "error", "error": "unexpected_baseline_mutation"}
        if mutant and (source != plan["sourcesSha256"][mutant["module"]] or not mutated or mutated == source):
            return {**hashes, "status": "error", "error": "mutation_hash_mismatch"}
        raw = observation["results"]
        require(isinstance(raw, dict) and raw.keys() == {row["id"] for row in samples}, "Incomplete result set")
        results, differences, hits = {}, [], []
        for sample in plan["samples"]:
            identity = sample["id"]
            results[identity] = _select(raw[identity], sample["expected"])
            changes = list(_differences(sample, results[identity]))
            if changes:
                level = ("task" if "assertionId" not in changes[0] else
                         "assertion" if any(item["field"] == "outcome" for item in changes) else "reasonCode")
                hits.append({"sampleId": identity, "level": level})
                differences.extend(changes)
        row = {**hashes, "results": results, "differences": differences}
        if not mutant:
            return {**row, "status": "failed" if differences else "passed"}
        return {**row, "status": "killed" if hits else "survived", "killedBy": hits}
    except Exception as error:
        # Treat worker or protocol exceptions as infrastructure failures. Never retain raw worker output.
        return {**hashes, "status": "error", "error": type(error).__name__}


def _suite(samples, mutants, name):
    selected = {row["id"] for row in samples if name == "full" or row["suite"] == "core"}
    counts, survivors = Counter(), []
    for row in mutants:
        status = row["status"]
        if status == "killed" and not any(hit["sampleId"] in selected for hit in row["killedBy"]):
            status = "survived"
        counts[status] += 1
        if status == "survived":
            survivors.append(row["id"])
    denominator = counts["killed"] + counts["survived"]
    complete = denominator == len(mutants)
    return {"samples": len(selected), "planned": len(mutants), "complete": complete,
            **{key: counts[key] for key in ("killed", "survived", *_EXCLUDED)},
            "denominator": denominator, "score": counts["killed"] / denominator if denominator else None,
            "survivors": survivors, "exitCode": int(bool(survivors)) if complete else 2}


def _matrix(root, plan):
    baseline = {"status": "not_run"}
    mutants = [{**item, "status": "not_run"} for item in plan["mutants"]]
    issue = _integrity(root, plan)
    for row in [baseline, *mutants]:
        if issue or (row is not baseline and baseline["status"] != "passed"):
            break
        row.update(_observe(root, plan, None if row is baseline else row))
        issue = _integrity(root, plan)
    if issue:
        # Preserve observations, but revoke every score from a run with unverified source or evidence.
        for row in [baseline, *mutants]:
            if row["status"] not in _EXCLUDED:
                row["status"] = "unverified"
    names = ("core", "full") if plan["suite"] == "full" else ("core",)
    suites = {name: _suite(plan["samples"], mutants, name) for name in names}
    selected = suites[plan["suite"]]
    status = ("integrity_error" if issue else "baseline_failed" if baseline["status"] != "passed"
              else "complete" if selected["complete"] else "incomplete")
    return {"graderMutationReportFormatVersion": 1, **_PROVENANCE, "suite": plan["suite"],
            "planSha256": _digest(_json(plan)), "status": status, "integrityError": issue,
            "baseline": baseline, "mutants": mutants, "suites": suites,
            "exitCode": selected["exitCode"]}


def _summary(plan, report):
    baseline = report["baseline"]
    lines = [
        "# 评分器变异测试", "",
        "仅使用新生成的合成证据，未调用模型。10 个预先选定的非等价缺陷只用于检查这些样本的检出能力。"
        "存活表示所选样本未发现差异，不能据此认定等价。变异分数不代表评分准确率。",
        "见[冻结计划](plan.json)和[逐项观测](report.json)。", "",
        f"选择 {report['suite']}，基线 {baseline['status']}，运行状态 {report['status']}，退出码 {report['exitCode']}。",
        "",
    ]
    if report["integrityError"]:
        lines.append(f"完整性复核失败（{report['integrityError']}）。已取消本轮计分。")
    elif report["status"] == "baseline_failed":
        lines.append(f"基线未通过（{baseline.get('error', '与预期不符')}），未运行变异，不计分。")
    elif report["status"] == "incomplete":
        lines.append("矩阵不完整，分数只描述有完整有效观测的变异。门禁因异常退出。")
    elif report["suite"] == "full":
        lines.append("核心集与全集来自同一轮观测。全集在核心集上增加边界样本。")
    lines += [
        "", "分数为检出数除以检出数与存活数之和。无效、超时、错误、未运行和未核实各自排除。", "",
        "| 集合 | 样本 | 检出 | 存活 | 无效 | 超时 | 错误 | 未运行 | 未核实 | 分数 | 存活编号 | 门禁码 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for name, stats in report["suites"].items():
        score = ("无有效分母" if stats["score"] is None else
                 f"{stats['killed']}/{stats['denominator']}（{stats['score']:.1%}）")
        values = [str(stats[key]) for key in ("samples", "killed", "survived", *_EXCLUDED)]
        lines.append(f"| {name} | {' | '.join(values)} | {score} | {'、'.join(stats['survivors']) or '—'} "
                     f"| {stats['exitCode']} |")
    levels = {"task": "任务总判变化", "assertion": "总判不变，单项结论变化", "reasonCode": "仅原因码变化"}
    lines += ["", "## 各变异在所选集合上的结果", "",
              "| 编号 | 缺陷 | 状态 | 命中样本及最高差异层级 |", "| --- | --- | --- | --- |"]
    for row in report["mutants"]:
        hits = "、".join(f"{hit['sampleId']}（{levels[hit['level']]}）" for hit in row.get("killedBy", []))
        lines.append(f"| {row['id']} | {row['name']} | {row['status']} | {hits or row.get('error', '—')} |")
    lines += ["", "## 与冻结预期的差异", ""]
    details = []
    for row in [baseline, *report["mutants"]]:
        for diff in row.get("differences", []):
            target = diff.get("assertionId", "任务")
            details.append(f"| {row.get('id', '基线')} | {diff['sampleId']} | {target} | {diff['field']} "
                           f"| {diff['expected']} | {diff['actual']} |")
    if details:
        lines += ["| 版本 | 样本 | 对象 | 字段 | 预期 | 实际 |", "| --- | --- | --- | --- | --- | --- |", *details]
    else:
        lines.append("没有可列出的差异。")
    lines += ["", "## 合成样本", ""]
    for sample in plan["samples"]:
        lines.append(f"- {sample['id']}（{sample['suite']}） {sample['name']}"
                     f"　[用例]({sample['casePath']}) · [证据]({sample['evidencePath']})")
    return "\n".join(lines) + "\n"


def run(output_dir=None, suite="full"):
    require(suite in ("core", "full"), "Unknown mutation suite")
    root = _directory(output_dir if output_dir is not None else ROOT / "runs/grader-mutations" / str(uuid4()))
    root.mkdir(parents=True, exist_ok=False)
    root = _directory(root).resolve(strict=True)
    plan = _prepare(root, suite)
    report = _matrix(root, plan)
    files = {"report.json": _json(report), "summary.md": _summary(plan, report).encode("utf-8")}
    _files(_directory(root), files, write=True)
    return root, report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--output-dir", type=Path, help="Create a new directory for this run")
    parser.add_argument("--suite", choices=("core", "full"), default="full")
    try:
        args = parser.parse_args(argv)
        root, report = run(args.output_dir, args.suite)
        print(json.dumps({**_PROVENANCE, "outputDirectory": str(root), "suite": report["suite"],
                          "status": report["status"], "suites": report["suites"], "exitCode": report["exitCode"]},
                         ensure_ascii=False))
        return report["exitCode"]
    except SystemExit as error:
        return error.code
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, RuntimeError, TypeError, AttributeError, KeyError, IndexError, OverflowError) as error:
        print(f"Grader mutation check failed: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
