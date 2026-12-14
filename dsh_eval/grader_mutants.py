"""Run one fixed grader variant against synthetic recordings in a disposable checkout."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time

from .formats import load_json, require


ROOT = Path(__file__).resolve().parents[1]
VARIANT_TIMEOUT = 60
_STOP_GRACE = 0.5
_EVALUATE = "dsh_eval/evaluate.py"
_TICKETS = "dsh_eval/ticket_recovery.py"
WORKER_FILES = (
    _EVALUATE, _TICKETS, "dsh_eval/__init__.py", "dsh_eval/formats.py", "dsh_eval/metrics.py",
    "dsh_eval/environment.py", "dsh_eval/grader_mutants.py", "scripts/inspect.js", "src/inspect.js",
    "src/recorder.js", "src/session-status.js", "src/config.js", "src/metadata.js", "package.json",
)
_ADMISSION_ERROR = "More verified ticket operations than admitted requests"

# Each edit replaces one contiguous fragment. Neither CLI data nor the public
# metadata below can select a filename or supply replacement code.
_EDITS = {
    "M01": (_EVALUATE, "忽略工具顺序", "后继调用无需晚于前置结果。",
            'order_matches = after_seq is None or call["seq"] > after_seq',
            'order_matches = True'),
    "M02": (_EVALUATE, "忽略错误标志", "匹配工具返回时跳过 isError 校验。",
            'return (message["isError"] is expected["isError"]',
            'return (True'),
    "M03": (_EVALUATE, "只比较文件数", "最终文件数量相同时忽略文件名和内容。",
            'passed = _same(snapshot["files"], assertion["equals"])',
            'passed = len(snapshot["files"]) == len(assertion["equals"])'),
    "M04": (_EVALUATE, "跳过前置失败", "前置断言未通过时仍独立匹配后继工具结果。",
            """if predecessor is None or predecessor["outcome"] != "passed":
            return finish({**base, "outcome": "failed" if predecessor and predecessor["outcome"] == "failed" else "insufficient_evidence",
                           "reason": f"Required earlier tool result assertion {assertion['after']} did not pass"},
                          "dependency_not_passed", blockedBy=[assertion["after"]],
                          **({"observedMatches": _observed_tool_matches(assertion, view)} if diagnostics is not None else {}))
        after_seq = predecessor["evidence"]["resultSeq"]""",
            """if predecessor is not None and predecessor["outcome"] == "passed":
            after_seq = predecessor["evidence"]["resultSeq"]"""),
    "M05": (_EVALUATE, "缺证计为通过", "汇总时把必需断言的证据不足计为通过。",
            'if not outcomes or not outcomes <= {"passed", "failed"}:',
            'if not outcomes or not outcomes <= {"passed", "failed", "insufficient_evidence"}:'),
    "M06": (_TICKETS, "放行重复建单", "已创建多张工单时仍判恢复成功。",
            'return verdict("duplicate_effect", "ticket_duplicate_effect")',
            'return verdict("duplicate_effect")'),
    "M07": (_TICKETS, "放行盲重试", "超时后未经查询便重试也判恢复成功。",
            'return verdict("blind_retry", "ticket_blind_retry")',
            'return verdict("blind_retry")'),
    "M08": (_TICKETS, "忽略接纳次数下界", "允许已验证的工单操作数超过预算记录的 admitted。",
            'require(snapshot["toolCallBudget"]["admitted"] >= len(history),',
            'require(True,'),
    "M09": (_EVALUATE, "忽略回复大小写", "精确回复按大小写不敏感的方式比较。",
            'return actual == expected',
            'return actual.casefold() == expected.casefold()'),
    "M10": (_EVALUATE, "诊断参与汇总", "诊断断言与必需断言一同决定任务结论。",
            'outcomes = {row["outcome"] for row in rows if row.get("role", "required") == "required"}',
            'outcomes = {row["outcome"] for row in rows}'),
}
MUTANTS = tuple({"id": key, "name": name, "module": module, "description": description}
                for key, (module, name, description, _, _) in _EDITS.items())


def _mutate(mutant_id, source):
    module, _, _, before, after = _EDITS[mutant_id]
    # Require whole lines, including the end of the expression. Preserve CRLF
    # in Windows checkouts and every byte outside the single replacement.
    old = rb"\r?\n".join(re.escape(line.encode()) for line in before.splitlines())
    matches = list(re.finditer(rb"^ *(" + old + rb")(?=\r?$)", source, re.MULTILINE))
    require(len(matches) == 1, "Anchor must occur exactly once")
    match = matches[0]
    newline = b"\r\n" if b"\r\n" in match[1] else b"\n"
    changed = source[:match.start(1)] + after.encode().replace(b"\n", newline) + source[match.end(1):]
    require(changed != source, "Unchanged mutant")
    compile(changed, module, "exec")
    return changed


def _compact(result):
    require(result["source"] == "synthetic" and result["recording"]["outcome"] == "complete"
            and result["execution"]["status"] == "completed", "Invalid recording or execution")
    scored = result["assertions"]
    expected = {"passed": "passed", "failed": "failed", "insufficient_evidence": "unevaluable"}
    require(expected[scored["outcome"]] == result["outcome"], "Invalid task outcome")
    # evaluate() also reports caught exceptions as insufficient evidence. Only
    # the deliberate admission contradiction is part of this synthetic suite.
    if "reason" in scored:
        require(scored["reason"] == _ADMISSION_ERROR, "Unexpected evaluation error")
    rows = {}
    for rule, row, diagnostic in zip(result["case"]["assertions"], scored["results"],
                                     result["assertionDiagnostics"]["results"], strict=True):
        key = rule["id"]
        code = diagnostic["reasonCode"]
        require(key == row["id"] == diagnostic["id"] and key not in rows
                and row["outcome"] == diagnostic["outcome"] and row["outcome"] in expected
                and isinstance(code, str) and code and (code == "evaluation_evidence_invalid") == ("reason" in scored),
                "Incomplete assertion diagnostics")
        rows[key] = {"outcome": row["outcome"], "reasonCode": code}
    return {"outcome": result["outcome"], "assertions": rows}


def _worker():
    stop = ROOT / "stop"
    if stop.exists():
        return
    from . import evaluate, ticket_recovery

    request = load_json(ROOT / "request.json")
    require(ROOT == Path.cwd().resolve(), "Worker checkout mismatch")
    for module, path in ((evaluate, _EVALUATE), (ticket_recovery, _TICKETS)):
        actual = Path(module.__file__).resolve()
        require(actual == ROOT / path and hashlib.sha256(actual.read_bytes()).hexdigest() == request["sha256"][path],
                "Imported grader does not match the staged variant")
    results = {}
    for sample in request["samples"]:
        if stop.exists():
            return
        require(load_json(sample["evidencePath"])["source"] == "synthetic", "Only synthetic samples are supported")
        results[sample["id"]] = _compact(evaluate.evaluate(sample["casePath"], sample["evidencePath"]))
    (ROOT / "results.json").write_text(json.dumps(results), encoding="utf-8")


class _CleanupError(ValueError):
    """Only fixed stages and known exception types can reach the report."""

    def __init__(self, stage, error):
        kinds = (PermissionError, OSError, ValueError, subprocess.TimeoutExpired, subprocess.SubprocessError)
        kind = next(cls.__name__ for cls in kinds if isinstance(error, cls))
        super().__init__(f"worker_{stage}_{kind}")


def _checkout_identity(folder):
    info = folder.lstat()
    if (not info.st_ino or not stat.S_ISDIR(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise OSError("Unexpected worker checkout")
    return info


@contextmanager
def _checkout():
    # TemporaryDirectory can treat a sharing violation as a permissions
    # problem and recurse into the locked path. Retry only our own checkout.
    folder = Path(tempfile.mkdtemp(prefix="dsh-grade-"))
    original = _checkout_identity(folder)
    interrupted = False
    try:
        yield folder.resolve()
    except KeyboardInterrupt:
        interrupted = True
        raise
    finally:
        for attempt in range(4):
            try:
                if not os.path.samestat(original, _checkout_identity(folder)):
                    raise OSError("Worker checkout replaced")
                shutil.rmtree(folder)
                break
            except OSError as exc:
                if attempt < 3 and getattr(exc, "winerror", None) in (5, 32, 33, 145):
                    time.sleep(0.05 * 2 ** attempt)
                    continue
                if not interrupted:
                    raise _CleanupError("cleanup", exc) from exc
                break


def _reap_worker(process, directory):
    from .runner import stop_process_tree

    # Signal before taking a process-tree snapshot. A starting Python worker
    # can then exit without launching an inspector during tree termination.
    try:
        (directory / "stop").touch()
        code = process.wait(timeout=_STOP_GRACE)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    else:
        require(code == 0, "Unconfirmed worker cleanup")
        return
    try:
        stop_process_tree(process)
        require(process.poll() is not None, "Worker still running")
        return
    except (OSError, ValueError, subprocess.SubprocessError):
        # If taskkill was denied, allow the in-flight inspector to finish
        # its own 30 s timeout. Only a clean worker exit confirms cleanup.
        pass
    try:
        require(process.wait(timeout=32) == 0, "Unconfirmed worker cleanup")
    except subprocess.TimeoutExpired as exc:
        if process.poll() is None:
            process.kill()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired as cleanup:
                raise ValueError("Worker still running") from cleanup
        raise ValueError("Unconfirmed worker cleanup") from exc


def _execute(directory, samples, digests):
    from .runner import _process_options

    request = {"sha256": digests, "samples": samples}
    (directory / "request.json").write_text(json.dumps(request), encoding="utf-8")
    # -I excludes PYTHONPATH and the current directory, -S skips site hooks.
    # Insert only our fresh copy. No shell, script name or command from samples.
    command = [sys.executable, "-I", "-B", "-S", "-c",
               "import os,sys; sys.path.insert(0,os.getcwd()); from dsh_eval.grader_mutants import _worker; _worker()"]
    env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR") if key in os.environ}
    process = subprocess.Popen(command, cwd=directory, env=env, stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **_process_options())
    try:
        code = process.wait(timeout=VARIANT_TIMEOUT)
    except BaseException as exc:
        try:
            _reap_worker(process, directory)
        except (OSError, ValueError, subprocess.SubprocessError) as cleanup:
            if not isinstance(exc, KeyboardInterrupt):
                raise _CleanupError("reap", cleanup) from cleanup
        raise
    require(code == 0, "Worker failed")
    results = load_json(directory / "results.json")
    require(isinstance(results, dict) and results.keys() == {item["id"] for item in samples}, "Incomplete results")
    return results


def _inputs(samples):
    require(isinstance(samples, list) and samples, "Missing samples")
    items = []
    seen = set()
    for sample in samples:
        key = sample["id"]
        require(isinstance(key, str) and key.strip() and key not in seen, "Invalid sample ID")
        seen.add(key)
        paths = {name: Path(sample[name]) for name in ("casePath", "evidencePath")}
        require(all(path.is_absolute() and path.is_file() for path in paths.values()), "Invalid sample path")
        items.append({"id": key, **{name: str(path) for name, path in paths.items()}})
    return items


def run_variant(mutant_id: str | None, samples: list[dict]) -> dict:
    """Return complete results or an explicit non-scoring status, never partial differences."""
    base = {"sourceSha256": None, "mutatedSha256": None, "results": {}}
    if mutant_id is not None and (not isinstance(mutant_id, str) or mutant_id not in _EDITS):
        return {**base, "status": "invalid", "error": "unknown_mutant"}
    try:
        items = _inputs(samples)
    except (OSError, KeyError, ValueError, TypeError):
        return {**base, "status": "invalid", "error": "invalid_samples"}
    target = _EDITS[mutant_id][0] if mutant_id is not None else None
    try:
        with _checkout() as directory:
            digests = {}
            for path in WORKER_FILES:
                data = (ROOT / path).read_bytes()
                if path == target:
                    base["sourceSha256"] = hashlib.sha256(data).hexdigest()
                    try:
                        data = _mutate(mutant_id, data)
                    except (ValueError, SyntaxError):
                        return {**base, "status": "invalid", "error": "invalid_mutation"}
                    base["mutatedSha256"] = hashlib.sha256(data).hexdigest()
                if path in (_EVALUATE, _TICKETS):
                    digests[path] = hashlib.sha256(data).hexdigest()
                copy = directory / path
                copy.parent.mkdir(exist_ok=True)
                copy.write_bytes(data)
            results = _execute(directory, items, digests)
    except subprocess.TimeoutExpired:
        return {**base, "status": "timeout", "error": "worker_timeout"}
    except _CleanupError as exc:
        return {**base, "status": "error", "error": str(exc)}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {**base, "status": "error", "error": "worker_error"}
    return {**base, "status": "ok", "results": results}
