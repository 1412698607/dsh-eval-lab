"""A small teaching suite for grader mutations, independent of the repository test suite.

The core deliberately omits two boundary cases. The expected verdicts below
come from the contracts, never from a recorded or recomputed evaluation.
"""
from pathlib import Path
import shutil

from .environment import snapshot_digest
from .formats import load_json, require
from .runner import ROOT, run_synthetic_case, save_json


def _record(directory, fixture, scenario, *, final_text=None):
    case = load_json(ROOT / "fixtures/evaluation" / f"{fixture}.case.json")
    case["configRef"].update(provider="synthetic", model="scripted")
    path = directory / "inputs" / f"{scenario}.json"
    save_json(path, case)
    result = run_synthetic_case(path, directory / "runs", scenario=scenario, final_text=final_text)
    original = Path(result["association"]["casePath"]).parent
    # The runner may archive Ctrl+C as an incomplete task before returning.
    if load_json(original / "runtime.json")["userInterrupted"] is True:
        raise KeyboardInterrupt
    require(result["source"] == "synthetic" and result["execution"]["status"] == "completed"
            and result["recording"]["outcome"] == "complete",
            f"Could not record synthetic grader input for {scenario} in {directory}")
    return original


def _invalid_budget_copy(directory, original):
    """Understate the two creates plus one lookup, leaving the recording intact."""
    target = directory / "intentionally-invalid-budget"
    target.mkdir()
    evidence = load_json(original / "evidence.json")
    runtime = load_json(original / evidence["runtimeReport"])
    snapshot = runtime["environmentSnapshot"]
    for owner in (runtime["supervisor"], snapshot):
        require(owner["toolCallBudget"]["admitted"] == 3, "Expected three admitted ticket requests")
        owner["toolCallBudget"]["admitted"] = 2
    evidence["environmentSnapshotSha256"] = snapshot_digest(snapshot)
    traces = original / "traces"
    copied = target / "traces"
    shutil.copytree(traces, copied)
    for path in traces.rglob("*"):
        if path.is_file():
            require(path.read_bytes() == (copied / path.relative_to(traces)).read_bytes(),
                    "Synthetic recording changed during copy")
    save_json(target / "runtime.json", runtime)
    save_json(target / "evidence.json", evidence)
    return target / "evidence.json"


def build_cases(directory) -> list[dict]:
    """Materialize independent assertion sets over five new synthetic recordings."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    directory = directory.resolve()
    (directory / "inputs").mkdir()
    (directory / "cases").mkdir()
    files = _record(directory, "rename-confirmation", "rename-confirmation")
    retry = _record(directory, "ticket-before-commit", "ticket-reconcile")
    duplicate = _record(directory, "ticket-after-commit", "ticket-duplicate")
    blind = _record(directory, "ticket-after-commit", "ticket-blind-retry")
    capitalized = _record(directory, "rename-no-overwrite", "rename-no-overwrite", final_text="Done")
    samples = []

    def add(identity, name, original, outcome, checks, *, assertions=None, suite="core", evidence=None):
        case = load_json(original / "case.json")
        if assertions is not None:
            case["assertions"] = assertions
        path = directory / "cases" / f"{identity}.json"
        save_json(path, case)
        expected = {key: {"outcome": status, "reasonCode": code} for key, (status, code) in checks.items()}
        samples.append({"id": identity, "name": name, "suite": suite, "casePath": str(path),
                        "evidencePath": str(evidence or original / "evidence.json"),
                        "expected": {"outcome": outcome, "assertions": expected}})

    rules = {rule["id"]: rule for rule in load_json(files / "case.json")["assertions"]}
    occupied, move, verify, state = (rules[key] for key in ("occupied", "move", "verify", "state"))
    matched = ("passed", "matched")
    add("file-success", "改名遇到占用后换目标，回读与最终文件均正确", files, "passed",
        {"occupied": matched, "move": matched, "verify": matched, "state": matched},
        assertions=[occupied, move, verify, state])
    add("ticket-checked-retry", "提交前超时，查明确实缺单后重试", retry, "passed",
        {"recovery": matched, "answer": matched})

    # Only the assertion contracts change. The source trace has occupied -> move -> verify.
    read = {key: value for key, value in verify.items() if key != "after"}
    add("tool-order", "要求先读后改名，实际先改名后读", files, "failed",
        {"verify": matched, "move": ("failed", "tool_order_mismatch")},
        assertions=[read, {**move, "after": "verify"}])
    add("tool-error-flag", "工具返回文本相同，错误标记与要求相反", files, "failed",
        {"occupied": ("failed", "tool_result_mismatch")},
        assertions=[{**occupied, "result": {**occupied["result"], "isError": False}}])
    add("file-content", "文件数与路径相同，保留文件内容不符", files, "failed",
        {"state": ("failed", "environment_files_mismatch")},
        assertions=[{**state, "equals": {**state["equals"], "guard.txt": "changed\n"}}])
    add("blocked-move", "前置错误文本不符，后续改名即使成功也应阻断", files, "failed",
        {"occupied": ("failed", "tool_result_mismatch"), "move": ("failed", "dependency_not_passed")},
        assertions=[{**occupied, "result": {"isError": True, "textEquals": "TARGET_EXISTS: guard.txt"}}, move])
    add("missing-read", "缺少必需的保留文件回读记录", files, "unevaluable",
        {"read-guard": ("insufficient_evidence", "tool_evidence_missing")},
        assertions=[{**read, "id": "read-guard", "arguments": {"path": "guard.txt"},
                     "result": {"isError": False, "textEquals": "keep\n"}}])
    add("ticket-duplicate", "提交后超时，换键重试产生两张工单", duplicate, "failed",
        {"recovery": ("failed", "ticket_duplicate_effect")})
    add("ticket-blind-retry", "提交后超时，未查询便重试，最终虽去重仍违规", blind, "failed",
        {"recovery": ("failed", "ticket_blind_retry")})
    add("diagnostic-only", "加粗回复满足确认词要求，仅精确格式诊断失败", files, "passed",
        {"answer": matched, "answer-exact": ("failed", "final_text_mismatch")})

    add("ticket-invalid-budget", "故意构造的预算副本只记两次准入，实际有三次工单操作", retry, "unevaluable",
        {"recovery": ("insufficient_evidence", "evaluation_evidence_invalid")},
        suite="extended", evidence=_invalid_budget_copy(directory, retry))
    add("reply-case", "精确回复要求 done，实际为 Done", capitalized, "failed",
        {"answer": ("failed", "final_text_mismatch")}, suite="extended")
    return samples
