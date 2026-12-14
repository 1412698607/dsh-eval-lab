"""Exercise the real strategy gates on isolated implementations of one synthetic policy."""
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile

from .formats import parse_json, require
from .runner import ROOT, _process_options, stop_process_tree
from .strategy_experiment import _directory, _files, _inventory, _read
from .strategy_versions import assert_unchanged, load_version


SCENARIOS = {
    "unchanged": ("baseline", "restored", 0),
    "regression": ("baseline", "broken", 1),
    "equivalent": ("baseline", "equivalent", 0),
    "incomplete": ("baseline", "incomplete", 2),
    "improvement": ("broken", "restored", 0),
}
_POLICY = "ticket-reconcile"
_TIMEOUT = 180
_SCRIPT = "scripts/fixtures/ticket-policy.js"
_ADAPTER = "scripts/fixtures/mutation-adapter.js"
_MODULES = (
    "__init__", "archive_paths", "assertion_comparison", "candidate", "candidate_focus", "candidate_source",
    "diagnostics", "environment", "evaluate", "formats", "metrics", "output_paths", "runner", "ticket_recovery",
    "strategy_divergence", "strategy_evidence", "strategy_experiment", "strategy_regression", "strategy_report",
    "strategy_versions",
)
_SOURCES = (
    *(f"dsh_eval/{name}.py" for name in _MODULES),
    _SCRIPT, _ADAPTER, "package.json", "fixtures/evaluation/ticket-before-commit.case.json",
    "scripts/case-host.js", "scripts/inspect.js", "scripts/lib/host.js", "scripts/lib/model-providers.js",
    "scripts/lib/tool-bridge.js", "src/config.js", "src/inspect.js", "src/metadata.js", "src/recorder.js",
    "src/session-status.js",
)
_LOOKUP = b'case "ticket-reconcile":'
_LIST = b'case "ticket-reconcile-list":'
_ANCHOR = b"""    case "ticket-reconcile": {
      const found = yield ["get_ticket", { key }];
      if (!found.isError) return confirm(JSON.parse(found.text));
      if (found.text !== `Error: NOT_FOUND: ${key}`) throw new Error("Unexpected lookup result");
      break;
    }
    case "ticket-reconcile-list": {
      const listed = yield ["list_tickets", {}];"""


class DrillProcessError(ValueError):
    """A public diagnostic that never includes child output, paths or evidence."""

    def __init__(self, action, name, code, reason="exit"):
        require(type(action) is type(name) is type(reason) is str
                and (action == "capture" and name in ("baseline", "broken", "equivalent", "restored")
                     or action == "compare" and name in SCENARIOS)
                and (reason == "timeout" and code is None
                     or reason in ("exit", "stdout", "stderr", "report") and type(code) is int),
                "Invalid drill process diagnostic")
        detail = "timed out" if code is None else f"exited {code} ({reason})"
        super().__init__(f"Strategy {action} {name} {detail}")


def variants(source: bytes) -> dict[str, bytes]:
    """Keep checkout line endings and every byte outside the two fixed edits."""
    newline = b"\r\n" if b"\r\n" in source else b"\n"
    anchor = _ANCHOR.replace(b"\n", newline)
    require(source.count(_LOOKUP) == source.count(_LIST) == 1 and newline + anchor + newline in source,
            "Expected the original, unique ticket policy cases")
    left, right = source.index(_LOOKUP), source.index(_LIST)
    broken = source[:left] + _LOOKUP + b" { yield create; return; }" + newline + b"    " + source[right:]
    equivalent = source[:left] + _LIST + source[left + len(_LOOKUP):right] + _LOOKUP + source[right + len(_LIST):]
    return {"baseline": source, "broken": broken, "equivalent": equivalent, "restored": source}


def _sources():
    for parent in {(ROOT / name).parent for name in _SOURCES}:
        _directory(parent)
    files = {name: _read(ROOT / name) for name in _SOURCES}
    require(files[_ADAPTER].splitlines().count(b'import { ticketPolicy } from "./ticket-policy.js";') == 1,
            "Unexpected synthetic adapter policy import")
    return files


def _reap(process):
    if process.poll() is not None:
        return
    # On POSIX the runner's Node adapter owns a separate session. Give the
    # runner a chance to cancel it before force-stopping the CLI group.
    if os.name != "nt":
        try:
            process.send_signal(signal.SIGINT)
            process.wait(timeout=20)
            return
        except (OSError, subprocess.TimeoutExpired):
            pass
    try:
        stop_process_tree(process)
    except (OSError, ValueError, subprocess.SubprocessError):
        # A normal gate can exit 1 or 2. Keep the original timeout on any
        # observed exit, even if taskkill was denied.
        try:
            process.wait(timeout=30)
        except subprocess.TimeoutExpired as error:
            process.kill()
            process.wait(timeout=5)
            raise ValueError("Unconfirmed strategy CLI cleanup") from error


def _check_completion(action, name, code, stdout, stderr):
    # A traceback after publishing a regression report also exits 1.
    if stderr.seek(0, os.SEEK_END):
        raise DrillProcessError(action, name, code, "stderr")
    if action == "capture":
        prefix = f"source=synthetic modelCalled=false policy={_POLICY} versionSha256="
    else:
        expected = SCENARIOS[name][2]
        outcome = ("passed", "failed", "unevaluable")[expected]
        prefix = f"{name}: {outcome} exit={expected} comparable="
    stdout.seek(0)
    if stdout.read(len(prefix)) != prefix.encode("ascii"):
        raise DrillProcessError(action, name, code, "stdout")


def _execute(files, *args):
    command = [sys.executable, "-E", "-B", "-S", "-m", "dsh_eval.strategy_regression", *map(str, args)]
    env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR") if key in os.environ}
    action, name = args[0], Path(args[-1]).name
    # File-backed streams cannot stall the child's exit on a full pipe.
    with tempfile.TemporaryDirectory(prefix="dsh-drill-") as folder, \
            tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        work = Path(folder).resolve()
        for parent in {(work / name).parent for name in files}:
            parent.mkdir(parents=True, exist_ok=True)
        _files(work, files, write=True)
        process = subprocess.Popen(command, cwd=work, env=env, stdin=subprocess.DEVNULL,
                                   stdout=stdout, stderr=stderr, **_process_options())
        try:
            code = process.wait(timeout=_TIMEOUT)
        except subprocess.TimeoutExpired as error:
            if action in ("capture", "compare"):
                raise DrillProcessError(action, name, None, "timeout") from error
            raise
        finally:
            interrupted = isinstance(sys.exception(), KeyboardInterrupt)
            try:
                _reap(process)
            except (OSError, ValueError, subprocess.SubprocessError):
                if not interrupted:
                    raise
        if code == 130:
            raise KeyboardInterrupt
        _files(work, files)
        if action in ("capture", "compare"):
            _check_completion(action, name, code, stdout, stderr)
        return code


def _incomplete(root, broken):
    missing, = (sample["caseRunId"] for sample in broken["samples"]
                if sample["fault"] == "before_commit" and sample["maxToolCalls"] == 3)
    # Keep the original plan and manifest, so the absent sample remains visible.
    shutil.copytree(root / "broken", root / "incomplete", symlinks=True, ignore=shutil.ignore_patterns(missing))
    copy = load_version(root / "incomplete", _POLICY)
    require(all(row["captureStatus"] == ("missing" if row["caseRunId"] == missing else "captured")
                for row in copy["samples"]), "Unexpected strategy coverage gap")
    return copy


def _compare(root, files, name):
    left, right, expected = SCENARIOS[name]
    output = root / "comparisons" / name
    code = _execute(files, "compare", "--baseline", root / left, "--candidate", root / right,
                    "--budget", 3, "--output-dir", output)
    if type(code) is not int or code != expected:
        raise DrillProcessError("compare", name, code)
    # Exit 2 can also mean bad input. Only a completed comparison counts.
    try:
        report = parse_json(_read(_directory(output) / "report.json").decode("utf-8"))
    except (OSError, ValueError) as error:
        raise DrillProcessError("compare", name, code, "report") from error
    if not (isinstance(report, dict) and report.get("status") == "compared" and report.get("errors") == []
            and type(report.get("exitCode")) is int and report["exitCode"] == code):
        raise DrillProcessError("compare", name, code, "report")
    return code


def run_drill(root: Path) -> dict[str, int]:
    """Capture four independent runs and return the five measured CLI exit codes."""
    require(root.is_absolute(), "Drill root must be absolute")
    _inventory(_directory(root), ())
    files = _sources()
    versions = {}
    for name, script in variants(files[_SCRIPT]).items():
        output = root / name
        code = _execute({**files, _SCRIPT: script}, "capture", "--policy", _POLICY, "--output-dir", output)
        if type(code) is not int or code != 0:
            raise DrillProcessError("capture", name, code)
        version = load_version(output, _POLICY)
        require(_read(output / "policy.js.txt") == script and version["repeats"] == 1
                and len(version["samples"]) == 6
                and all(row["captureStatus"] == "captured" for row in version["samples"]),
                f"Unexpected strategy capture for {name}")
        versions[name] = version
    versions["incomplete"] = _incomplete(root, versions["broken"])
    exits = {name: _compare(root, files, name) for name in SCENARIOS}
    for version in versions.values():
        assert_unchanged(version)
    require(_sources() == files, "Strategy sources changed during drill")
    return exits
