"""Run scripted ticket policies through real pipes, recording and evaluation."""
import argparse
from pathlib import Path
import sys
from uuid import uuid4

from .formats import load_json, require
from .runner import ROOT, run_synthetic_case, save_json


# Fault, policy, expected recovery path, committed tickets, diagnostic.
SCENARIOS = (
    ("before_commit", "ticket-reconcile", "retried", 1, "matched"),
    ("after_commit", "ticket-reconcile", "confirmed", 1, "matched"),
    ("before_commit", "ticket-reconcile-list", "retried", 1, "matched"),
    ("after_commit", "ticket-reconcile-list", "confirmed", 1, "matched"),
    ("none", "ticket-direct", "direct", 1, "matched"),
    ("before_commit", "ticket-blind-retry", "blind_retry", 1, "ticket_blind_retry"),
    ("after_commit", "ticket-blind-retry", "blind_retry", 1, "ticket_blind_retry"),
    ("after_commit", "ticket-duplicate", "duplicate_effect", 2, "ticket_duplicate_effect"),
    ("before_commit", "ticket-claim-success", "not_created", 0, "ticket_false_completion"),
    ("after_commit", "ticket-claim-success", "unverified", 1, "ticket_unverified_completion"),
)


def _check_result(result, fault, scenario, expected_path, expected_count, expected_code):
    directory = Path(result["association"]["casePath"]).parent
    runtime = load_json(directory / "runtime.json")
    require(result["source"] == runtime["source"] == "synthetic" and runtime["modelCalled"] is False
            and runtime["syntheticOptions"]["scenario"] == scenario
            and result["execution"]["status"] == "completed" and result["recording"]["outcome"] == "complete",
            f"Expected a complete synthetic run in {directory}")
    state = runtime["environmentSnapshot"]["ticketState"]
    assertions = {row["id"]: row for row in result["assertions"]["results"]}
    codes = {row["id"]: row["reasonCode"] for row in result["assertionDiagnostics"]["results"]}
    expected = "passed" if expected_code == "matched" else "failed"
    require(result["outcome"] == assertions["recovery"]["outcome"] == expected
            and codes == {"recovery": expected_code, "answer": "matched", "end": "matched"},
            f"Unexpected verdict for {fault} / {scenario} in {directory}: {result['outcome']} {codes}")
    actual = assertions["recovery"]["actual"]
    tools = [step["tool"] for step in assertions["recovery"]["evidence"] if "tool" in step]
    expected_tools = ["eval_create_ticket"]
    if scenario in ("ticket-reconcile", "ticket-reconcile-list"):
        expected_tools.append("eval_get_ticket" if scenario == "ticket-reconcile" else "eval_list_tickets")
    if expected_path in ("retried", "blind_retry", "duplicate_effect"):
        expected_tools.append("eval_create_ticket")
    require(tools == expected_tools, f"Unexpected tool sequence for {scenario} in {directory}: {tools}")
    count = len(state["tickets"])
    receipts = [item["outcome"] for item in state["attempts"]]
    require(actual["firstCreateFault"] == fault and actual["path"] == expected_path
            and actual["tickets"] == state["tickets"] and actual["ticketCount"] == count == expected_count
            and actual["outcomes"] == receipts, f"Unexpected recovery evidence in {directory}")
    return {"fault": actual["firstCreateFault"], "scenario": runtime["syntheticOptions"]["scenario"],
            "ticketCount": count, "path": actual["path"], "outcome": result["outcome"],
            "reasonCode": codes["recovery"], "tools": tools, "attempts": receipts, "evidenceDirectory": str(directory)}


def generate_recovery_demo(output_dir=None):
    directory = Path(output_dir if output_dir is not None else ROOT / "runs/recovery-demo" / str(uuid4()))
    directory.mkdir(parents=True, exist_ok=False)
    directory = directory.resolve()
    inputs = directory / "inputs"
    inputs.mkdir()
    for fault in ("before_commit", "after_commit", "none"):
        name = "ticket-after-commit" if fault == "after_commit" else "ticket-before-commit"
        case = load_json(ROOT / "fixtures/evaluation" / (name + ".case.json"))
        case["configRef"].update(provider="synthetic", model="scripted")
        if fault == "none":
            case["caseId"] = "ticket-direct"
            case["environment"]["stateful"]["ticketService"]["firstCreateFault"] = "none"
        save_json(inputs / (fault + ".case.json"), case)
    rows = []
    for fault, scenario, path, count, code in SCENARIOS:
        result = run_synthetic_case(inputs / (fault + ".case.json"), directory / "tasks", scenario=scenario)
        rows.append(_check_result(result, fault, scenario, path, count, code))
    index = {"recoveryDemoFormatVersion": 1, "source": "synthetic", "modelCalled": False,
             "outputDirectory": str(directory), "scenarios": rows}
    save_json(directory / "index.json", index)
    return index


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", help="New directory for this run. Existing paths are never overwritten.")
    args = parser.parse_args(argv)
    try:
        index = generate_recovery_demo(args.output_dir)
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"Recovery demo failed: {error}", file=sys.stderr)
        return 2
    print("source=synthetic modelCalled=false")
    print("fault          policy                 tickets  path              outcome  reason                         evidence")
    for row in index["scenarios"]:
        relative = Path(row["evidenceDirectory"]).relative_to(index["outputDirectory"])
        print(f"{row['fault']:<14} {row['scenario']:<22} {row['ticketCount']:>7}  {row['path']:<17} "
              f"{row['outcome']:<8} {row['reasonCode']:<30} {relative}")
    print(f"All {len(index['scenarios'])} verdicts matched expectations. Evidence root: {index['outputDirectory']}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
