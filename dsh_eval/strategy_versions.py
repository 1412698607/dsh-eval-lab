"""Capture one scripted ticket policy, or open its evidence without executing archived code."""
import hashlib
from uuid import UUID, uuid4

from . import runner
from . import strategy_experiment as experiment
from .archive_paths import _is_link
from .environment import snapshot_digest
from .formats import fields, parse_json, require
from .runner import ROOT, run_synthetic_case
from .strategy_evidence import _capture
from .strategy_report import POLICIES, _sha256


_SCRIPT = "policy.js.txt"
_TASK_FILES = {"case.json", "evidence.json", "runtime.json", "evaluation.json", "synthetic.json",
               "host-result.json", "adapter.stdout.jsonl", "adapter.stderr.log"}


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _version_id(policy, digest):
    return snapshot_digest({"policy": policy, "policySha256": digest})


def _plan(experiment_id, repeats, policy, script):
    require(policy in POLICIES, "Expected a supported ticket policy")
    matrix, cases = experiment._prepare(experiment_id, repeats)
    # Use the frozen cases and identities only. The demonstration's predictions
    # describe one implementation and cannot be requirements on future versions.
    digest = _digest(script)
    plan = {"strategyVersionPlanFormatVersion": 1, "source": "synthetic", "modelCalled": False,
            "experimentId": experiment_id, "policy": policy, "policySha256": digest,
            "versionSha256": _version_id(policy, digest), "repeats": repeats,
            "inputs": [{k: v for k, v in row.items() if k != "expectations"} for row in matrix["inputs"]],
            "samples": [row for row in matrix["samples"] if row["policy"] == policy]}
    return plan, cases


def _manifest(plan, records):
    return {"strategyVersionManifestFormatVersion": 1, "planSha256": _digest(experiment._json(plan)),
            "tasks": records}


def _children(directory):
    require(not _is_link(directory) and directory.is_dir(), "Expected an ordinary strategy directory")
    return {item.name for item in directory.iterdir()}


def _trace_names(case_run_id, run_id, partial=()):
    require(str(UUID(run_id)) == run_id, "Invalid recording UUID")
    stem = _digest(f"synthetic-{case_run_id}".encode())
    statuses = {f"traces/{run_id}/{name}" for name in ("run.json", stem + ".status.json")}
    allowed = statuses | {f"traces/{run_id}/{stem}.jsonl"}
    # A process that ends before recorder.close() can leave a pending status
    # replacement. Preserve its bytes only on an errored or interrupted sample.
    for name in partial:
        parts = name.rsplit(".", 2)
        if len(parts) == 3 and parts[0] in statuses and parts[2] == "tmp" and str(UUID(parts[1])) == parts[1]:
            allowed.add(name)
    return allowed


def _task_inventory(root):
    """Hash the files actually present, including partial output after a runner error."""
    names = _children(root)
    require(names <= _TASK_FILES | {"traces", "workspace"}, "Unexpected strategy task entry")
    directories = names & {"traces", "workspace"}
    if "workspace" in names:
        experiment._inventory(root / "workspace", ())
    files = names & _TASK_FILES
    if "traces" in names:
        runs = _children(root / "traces")
        require(len(runs) <= 1, "Unexpected strategy recording count")
        for run in runs:
            directories.add(f"traces/{run}")
            recorded = {f"traces/{run}/{name}" for name in _children(root / "traces" / run)}
            require(recorded <= _trace_names(root.name, run, recorded), "Unexpected recording file")
            files.update(recorded)
    return {"files": {name: _digest(experiment._read(root / name)) for name in sorted(files)},
            "directories": sorted(directories)}


def _inventory(root, kind, task_ids):
    extras = {_SCRIPT, "manifest.json"} if kind == "version" else {"report.json", "summary.md"}
    experiment._inventory(root, {"inputs", "tasks", "plan.json", *extras})
    inputs = _children(root / "inputs")
    names = {"plan.json", *extras, *(f"inputs/{name}" for name in inputs)}
    tasks = _children(root / "tasks")
    require(tasks <= task_ids, "Unexpected strategy task directory")
    return {"files": {name: _digest(experiment._read(root / name)) for name in sorted(names)},
            "tasks": {key: _task_inventory(root / "tasks" / key) for key in sorted(tasks)}}


def assert_unchanged(version):
    """Recheck every file, including unselected policies and incomplete tasks."""
    root = experiment._directory(version["directory"])
    inventory = _inventory(root, version["archiveKind"], version["archiveFiles"]["tasks"].keys())
    require(snapshot_digest(inventory) == version["archiveSha256"], "Strategy archive changed during comparison")


def _check_records(root, plan, inventory):
    data = experiment._read(root / "manifest.json")
    manifest = parse_json(data.decode("utf-8"))
    records = manifest["tasks"]
    require(isinstance(records, list) and len(records) == len(plan["samples"])
            and data == experiment._json(_manifest(plan, records)), "Invalid strategy version manifest")
    captures, seen = {}, set()
    interrupted = False
    for sample, record in zip(plan["samples"], records, strict=True):
        fields(record, ("caseRunId", "status", "files", "directories"))
        key = sample["caseRunId"]
        status, files = record["status"], record["files"]
        require(record["caseRunId"] == key and status in ("captured", "error", "interrupted", "not_started")
                and (status == "not_started") == interrupted and isinstance(files, dict)
                and all(_sha256(value) for value in files.values()), "Invalid task manifest entry")
        directories = record["directories"]
        if directories is None:
            require(not files and key not in inventory["tasks"], "Unexpected output for absent task")
            directories = []
        else:
            require(not interrupted and isinstance(directories, list) and directories == sorted(set(directories)),
                    "Unexpected strategy task directories")
        interrupted = interrupted or status == "interrupted"
        runs = {name.removeprefix("traces/") for name in directories if name.startswith("traces/")}
        require(len(runs) <= 1 and not runs & seen and (not runs or "traces" in directories)
                and set(directories) <= {"workspace", "traces", *(f"traces/{run}" for run in runs)},
                "Duplicate or conflicting strategy recording identity")
        seen.update(runs)
        allowed = set(_TASK_FILES)
        for run in runs:
            allowed.update(_trace_names(key, run, files if status in ("error", "interrupted") else ()))
        observed = inventory["tasks"].get(key, {})
        actual = observed.get("files", {})
        require(files.keys() <= allowed and actual.items() <= files.items()
                and set(observed.get("directories", [])) <= set(directories), "Unexpected strategy task bytes")
        if status == "captured":
            require(runs and files.keys() == allowed, "Incomplete captured task manifest")
            task = root / "tasks" / key
            if "synthetic.json" in actual:
                options = {"syntheticFormatVersion": 1, "source": "synthetic",
                           "modelCalled": False, "scenario": plan["policy"]}
                require(actual["synthetic.json"] == _digest(experiment._json(options)),
                        "Captured scenario differs from strategy plan")
            if "case.json" in actual:
                case = parse_json(experiment._read(task / "case.json").decode("utf-8"))
                require(snapshot_digest(case) == sample["caseSha256"], "Captured strategy case differs from plan")
            if "evidence.json" in actual:
                evidence = parse_json(experiment._read(task / "evidence.json").decode("utf-8"))
                require(evidence["batchId"] == plan["experimentId"] and evidence["caseRunId"] == key
                        and evidence["source"] == "synthetic" and evidence["sessionId"] == f"synthetic-{key}"
                        and evidence["runId"] in runs, "Captured evidence identity differs from plan")
            if actual != files:
                status = "missing"
        captures[key] = (status, files if status == "captured" else {})
    return captures


def _load(root, policy, cache):
    saved = parse_json(experiment._read(root / "plan.json").decode("utf-8"))
    require(isinstance(saved, dict), "Invalid strategy archive plan")
    if "strategyVersionPlanFormatVersion" in saved:
        kind = "version"
        require(policy is None or policy == saved["policy"], "Selected policy differs from captured version")
        policy = saved["policy"]
        script = experiment._read(root / _SCRIPT)
        plan, cases = _plan(saved["experimentId"], saved["repeats"], policy, script)
    else:
        kind = "experiment"
        require(policy in POLICIES, "Select one policy from the strategy experiment")
        plan, cases = experiment._prepare(saved["experimentId"], saved["repeats"])
    inventory = _inventory(root, kind, {row["caseRunId"] for row in plan["samples"]})
    experiment._check_inputs(root, plan, cases)
    if kind == "version":
        captures = _check_records(root, plan, inventory)
    else:
        # A comparison may select two policies from the same verified D matrix.
        # Scope reuse to the caller's comparison and bind it to all source bytes.
        if root not in cache:
            report = experiment.verify_experiment(root)
            cache[root] = (inventory, {item["caseRunId"]: ("captured", item["files"])
                                       for item in report["observations"]})
        original, captures = cache[root]
        require(original == inventory, "Strategy experiment changed between selections")
    samples = []
    for row in plan["samples"]:
        if row["policy"] != policy:
            continue
        case = cases[row["fault"], row["maxToolCalls"]]
        key = row["caseRunId"]
        sample = {**row, "experimentId": plan["experimentId"]}
        status, files = captures[key]
        if files and kind == "version":
            # Reuse only the identity, frozen input and recording inventory checks.
            task = root / "tasks" / key
            require(_capture(task, sample, case)[1] == files, "Strategy sample files changed")
        samples.append({**sample, "case": case, "captureStatus": status, "files": files})
    digest = plan["policySha256"]
    version = {"directory": str(root), "experimentId": plan["experimentId"], "policy": policy,
               "policySha256": digest, "versionSha256": _version_id(policy, digest),
               "repeats": plan["repeats"], "samples": samples, "archiveKind": kind,
               "archiveFiles": inventory, "archiveSha256": snapshot_digest(inventory)}
    assert_unchanged(version)
    return version


def load_version(directory, policy=None, *, cache=None):
    """Open a captured version or select one policy from a complete strategy experiment."""
    root = experiment._directory(directory).resolve(strict=True)
    try:
        return _load(root, policy, {} if cache is None else cache)
    except (AttributeError, KeyError, TypeError, IndexError) as error:
        raise ValueError("Malformed strategy archive") from error


def _run(root, plan, sample, case):
    tasks = root / "tasks"
    case_path = root / "inputs" / f"{case['caseId']}.case.json"
    require(not _is_link(tasks) and not _is_link(case_path.parent)
            and experiment._read(case_path) == experiment._json(case), "Strategy input changed")
    key = sample["caseRunId"]
    task = tasks / key
    require(not task.exists() and not _is_link(task), "Strategy task already present")
    try:
        result = run_synthetic_case(case_path, tasks, scenario=plan["policy"],
                                    case_run_id=key, batch_id=plan["experimentId"])
        runtime = parse_json(experiment._read(task / "runtime.json").decode("utf-8"))
        if runtime["userInterrupted"]:
            return "interrupted"
        status = result["execution"]["status"]
        if result["recording"]["outcome"] == "complete" and (
                status == "completed" and result["outcome"] in ("passed", "failed")
                or status == "budget_exceeded" and result["outcome"] == "unevaluable"):
            return "captured"
    except KeyboardInterrupt:
        return "interrupted"
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        # Keep any output and run the other planned conditions. Capture as a
        # whole will fail, but an offline comparison can still show the gaps.
        return "error"
    return "error"


def _policy_source(adapter_bytes):
    # Only the trusted adapter (or a byte-identical copy) has the known
    # relative import. A different adapter may run an unrelated policy.
    adapter = runner.SYNTHETIC_ADAPTER.resolve(strict=True)
    require(adapter.read_bytes() == adapter_bytes, "Unexpected synthetic strategy adapter")
    imported = adapter.with_name("ticket-policy.js").resolve(strict=True)
    require(imported == experiment.POLICY.resolve(strict=True),
            "Policy source differs from the synthetic adapter's import")
    return adapter, imported, imported.read_bytes()


def capture_version(output_dir, policy, repeats=1):
    """Preallocate all conditions and preserve their actual outcomes, including failures."""
    experiment_id = str(uuid4())
    adapter_bytes = (ROOT / "scripts/fixtures/mutation-adapter.js").read_bytes()
    source = _policy_source(adapter_bytes)
    script = source[2]
    plan, cases = _plan(experiment_id, repeats, policy, script)
    default = ROOT / "runs/strategy-versions" / experiment_id
    root = experiment._directory(default if output_dir is None else output_dir)
    root.mkdir(parents=True, exist_ok=False)
    root = root.resolve(strict=True)
    (root / "inputs").mkdir()
    (root / "tasks").mkdir()
    experiment._check_inputs(root, plan, cases, write=True)
    experiment._files(root, {_SCRIPT: script}, write=True)
    records = []
    interrupted = False
    for sample in plan["samples"]:
        key = sample["caseRunId"]
        task = root / "tasks" / key
        status = "not_started"
        if not interrupted:
            require(_policy_source(adapter_bytes) == source, "Policy changed before task")
            status = _run(root, plan, sample, cases[sample["fault"], sample["maxToolCalls"]])
            require(_policy_source(adapter_bytes) == source, "Policy changed during task")
            interrupted = status == "interrupted"
        require(not _is_link(task), "Unexpected task link")
        inventory = _task_inventory(task) if task.exists() else {"files": {}, "directories": None}
        records.append({"caseRunId": key, "status": status, **inventory})
    experiment._check_inputs(root, plan, cases)
    experiment._files(root, {_SCRIPT: script})
    experiment._files(root, {"manifest.json": experiment._json(_manifest(plan, records))}, write=True)
    if interrupted:
        raise KeyboardInterrupt
    version = load_version(root, policy)
    require(all(sample["files"] for sample in version["samples"]), f"Incomplete strategy capture in {root}")
    return version
