"""Run or recheck a fixed, model-free ticket policy experiment."""
import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import stat
import sys
from uuid import UUID, uuid4, uuid5

from .archive_paths import _is_link
from .environment import snapshot_digest
from .evaluate import inspection_session
from .formats import load_json, parse_json, require
from .runner import ROOT, run_synthetic_case
from .strategy_evidence import assert_sample_unchanged, inspect_sample
from .strategy_report import BUDGETS, FAULTS, POLICIES, _fraction, build_report, render_summary


TEMPLATE = ROOT / "fixtures/evaluation/ticket-before-commit.case.json"
POLICY = ROOT / "scripts/fixtures/ticket-policy.js"


def _expected(policy, fault, budget):
    def completed(path, calls, code="matched", tickets=1):
        return {"executionStatus": "completed", "outcome": "passed" if code == "matched" else "failed",
                "reasonCode": code, "path": path, "ticketCount": tickets, "admitted": calls}

    if fault == "none":
        return completed("direct", 1)
    before = fault == "before_commit"
    if policy == "ticket-blind-retry":
        return completed("blind_retry", 2, "ticket_blind_retry")
    if policy == "ticket-duplicate":
        return (completed("target_mismatch", 2, "ticket_target_mismatch") if before else
                completed("duplicate_effect", 2, "ticket_duplicate_effect", 2))
    if policy == "ticket-claim-success":
        return (completed("not_created", 1, "ticket_false_completion", 0) if before else
                completed("unverified", 1, "ticket_unverified_completion"))
    require(policy in ("ticket-reconcile", "ticket-reconcile-list"), "Unknown ticket policy")
    if before and budget == 2:
        return {"executionStatus": "budget_exceeded", "outcome": "unevaluable",
                "reasonCode": "execution_not_completed", "path": None, "ticketCount": None, "admitted": 2}
    return completed("retried", 3) if before else completed("confirmed", 2)


def _prepare(experiment_id, repeats):
    """Derive the complete ordered plan from just two independent parameters."""
    require(isinstance(experiment_id, str), "Expected an experiment identifier")
    namespace = UUID(experiment_id)
    require(str(namespace) == experiment_id and namespace.version == 4, "Expected a canonical experiment UUID4")
    require(type(repeats) is int and 1 <= repeats <= 10, "Expected 1 to 10 repeats")
    template = load_json(TEMPLATE)
    template["configRef"].update(provider="synthetic", model="scripted")
    cases, inputs, samples = {}, [], []
    for fault in FAULTS:
        for budget in BUDGETS:
            case = deepcopy(template)
            case["caseId"] = f"ticket-{fault.replace('_', '-')}-{budget}"
            case["environment"]["stateful"]["ticketService"]["firstCreateFault"] = fault
            case["budget"]["maxToolCalls"] = budget
            cases[fault, budget] = case
            inputs.append({"caseId": case["caseId"], "fault": fault, "maxToolCalls": budget,
                           "caseSha256": snapshot_digest(case), "inputPath": f"inputs/{case['caseId']}.case.json",
                           "expectations": {policy: _expected(policy, fault, budget) for policy in POLICIES}})
    for index in range(repeats):
        # Reverse each pair, then rotate the starting position for the next pair.
        shift = index // 2
        order = POLICIES[shift:] + POLICIES[:shift]
        if index % 2:
            order = order[::-1]
        for row in inputs:
            for policy in order:
                sample_id = f"sample-{len(samples) + 1:06d}"
                samples.append({"sampleId": sample_id, "caseRunId": str(uuid5(namespace, sample_id)),
                                "policy": policy, "fault": row["fault"], "maxToolCalls": row["maxToolCalls"],
                                "repeat": index + 1, "caseSha256": row["caseSha256"]})
    plan = {"strategyPlanFormatVersion": 1, "source": "synthetic", "modelCalled": False,
            "experimentId": experiment_id, "repeats": repeats, "policies": list(POLICIES),
            "baselinePolicy": POLICIES[0], "policySha256": hashlib.sha256(POLICY.read_bytes()).hexdigest(),
            "inputs": inputs, "samples": samples}
    return plan, cases


def _directory(path):
    path = Path(path).absolute()
    require(not any(_is_link(part) for part in (*path.parents, path)), "Unexpected directory link or junction")
    return path


def _inventory(path, names):
    require(not _is_link(path) and {item.name for item in path.iterdir()} == set(names),
            f"Unexpected or incomplete inventory in {path}")


def _read(path):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and not _is_link(path),
            f"Expected a regular file at {path}")
    return path.read_bytes()


def _json(value):
    return (json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode("utf-8")


def _files(directory, contents, *, write=False):
    for name, data in contents.items():
        path = directory / name
        if write:
            with path.open("xb") as stream:
                stream.write(data)
        require(_read(path) == data, f"Unexpected bytes in {path}")


def _check_inputs(directory, plan, cases, *, write=False):
    inputs = {row["inputPath"]: _json(cases[row["fault"], row["maxToolCalls"]]) for row in plan["inputs"]}
    require(not _is_link(directory / "inputs"), "Unexpected input directory link")
    _files(directory, {"plan.json": _json(plan), **inputs}, write=write)
    _inventory(directory / "inputs", [Path(path).name for path in inputs])


def _collect(directory, plan, cases, *, execute):
    tasks = directory / "tasks"
    inputs = {(row["fault"], row["maxToolCalls"]): row for row in plan["inputs"]}
    observations = []
    for sample in plan["samples"]:
        key = sample["fault"], sample["maxToolCalls"]
        row, case = inputs[key], cases[key]
        task = tasks / sample["caseRunId"]
        expected = row["expectations"][sample["policy"]]
        if execute:
            require(not _is_link(tasks) and not _is_link(directory / "inputs"), "Unexpected experiment link")
            _files(directory, {row["inputPath"]: _json(case)})
            require(hashlib.sha256(POLICY.read_bytes()).hexdigest() == plan["policySha256"], "Policy changed")
            result = run_synthetic_case(directory / row["inputPath"], tasks, scenario=sample["policy"],
                                        case_run_id=sample["caseRunId"], batch_id=plan["experimentId"])
            # The runner archives Ctrl+C as a task result during subprocess supervision.
            if load_json(task / "runtime.json")["userInterrupted"]:
                raise KeyboardInterrupt
            require(result["execution"]["status"] == expected["executionStatus"]
                    and result["outcome"] == expected["outcome"], f"Unexpected runner result in {task}")
        observation = inspect_sample(task, {**sample, "experimentId": plan["experimentId"]}, case)
        require(all(observation[name] == value for name, value in expected.items()),
                f"Unexpected observation in {task}")
        observations.append(observation)
    return observations


def _finish(directory, plan, cases, *, execute):
    observations = _collect(directory, plan, cases, execute=execute)
    report = build_report(plan, observations)
    reports = {"report.json": _json(report), "summary.md": render_summary(report).encode("utf-8")}
    # Recheck early samples too, after all subsequent executions and aggregation.
    require(_prepare(plan["experimentId"], plan["repeats"])[0] == plan, "Source changed during experiment")
    _check_inputs(directory, plan, cases)
    _inventory(directory / "tasks", [item["caseRunId"] for item in plan["samples"]])
    for sample, item in zip(plan["samples"], observations, strict=True):
        assert_sample_unchanged(directory / "tasks" / sample["caseRunId"],
                                {**sample, "experimentId": plan["experimentId"]},
                                cases[sample["fault"], sample["maxToolCalls"]], item["files"])
    _files(directory, reports, write=execute)
    _inventory(directory, ["plan.json", "inputs", "tasks", *reports])
    return report


def generate_experiment(output_dir=None, repeats=2):
    experiment_id = str(uuid4())
    plan, cases = _prepare(experiment_id, repeats)
    directory = _directory(output_dir if output_dir is not None else ROOT / "runs/strategy-experiment" / experiment_id)
    directory.mkdir(parents=True, exist_ok=False)
    directory = directory.resolve()
    (directory / "inputs").mkdir()
    (directory / "tasks").mkdir()
    _check_inputs(directory, plan, cases, write=True)
    return directory, _finish(directory, plan, cases, execute=True)


def verify_experiment(directory):
    directory = _directory(directory).resolve(strict=True)
    _inventory(directory, ["plan.json", "inputs", "tasks", "report.json", "summary.md"])
    saved = parse_json(_read(directory / "plan.json").decode("utf-8"))
    plan, cases = _prepare(saved["experimentId"], saved["repeats"])
    _check_inputs(directory, plan, cases)
    _inventory(directory / "tasks", [item["caseRunId"] for item in plan["samples"]])
    return _finish(directory, plan, cases, execute=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--output-dir", help="New directory to create for this experiment.")
    parser.add_argument("--repeats", type=int, choices=range(1, 11), help="Repeats per condition (default 2).")
    parser.add_argument("--verify", help="Recheck a saved directory offline without executing policies.")
    parser.add_argument("--inspect-mode", choices=("single", "worker"),
                        help="Node inspector mode for --verify only (default worker).")
    try:
        args = parser.parse_args(argv)
        if args.inspect_mode is not None and args.verify is None:
            parser.error("--inspect-mode requires --verify")
    except SystemExit as exit:
        return exit.code
    try:
        if args.verify is not None:
            require(args.output_dir is None and args.repeats is None, "Cannot use --verify with generation options")
            directory = Path(args.verify)
            with inspection_session(args.inspect_mode or "worker"):
                report = verify_experiment(directory)
        else:
            directory, report = generate_experiment(args.output_dir, args.repeats or 2)
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, OverflowError, IndexError) as error:
        phase = "verification failed" if args.verify is not None else "generation failed"
        print(f"Strategy experiment {phase}: {error}", file=sys.stderr)
        return 2
    print(f"source=synthetic modelCalled=false samples={len(report['observations'])}")
    print("policy                  pass/scored  scored/planned  fault recovery  budget stops")
    for policy, metrics in report["byPolicy"].items():
        print(f"{policy:23} {_fraction(metrics['taskPass']):12} {_fraction(metrics['coverage']):15} "
              f"{_fraction(metrics['recovery']):15} {_fraction(metrics['budgetExceeded'])}")
    print(f"Verified {directory.resolve() / 'summary.md'}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
