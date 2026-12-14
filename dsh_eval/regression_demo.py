"""Exercise the public regression CLI with independent, fully synthetic experiments."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

from . import workflow_bundle
from .evaluate import _same
from .experiment import plan_experiment, run_experiment
from .formats import load_json, parse_json, require
from .regression_demo_check import SCENARIOS, check_comparison as _check_comparison, check_suite
from .runner import ROOT, _process_options, save_json, stop_process_tree
from .strategy_experiment import _directory, _files, _inventory, _json, _read


ARTIFACT_NAMES = frozenset(("no-regression.json", "regression.json", "incomplete.json", "summary.md", "index.json"))
COMPARISON_TIMEOUT = 60


def _digests(directory):
    return {path.relative_to(directory).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(directory.rglob("*")) if path.is_file()}


class _ComparisonError(ValueError):
    """Only disclose the fixed scenario, observed exit and failing check."""


def _compare(baseline, candidate, output, scenario):
    command = [sys.executable, "-m", "dsh_eval", "--compare-baseline", str(baseline),
               "--candidate", str(candidate), "--output", str(output)]
    with subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          **_process_options()) as process:
        try:
            stdout, stderr = process.communicate(timeout=COMPARISON_TIMEOUT)
        finally:
            stop_process_tree(process)
    code = process.returncode
    reason = "nonempty stderr"
    try:
        # A traceback after printing a valid regression also exits 1.
        require(not stderr, reason)
        reason = "invalid stdout"
        result = parse_json(stdout.decode("utf-8"))
        reason = "expected a normal, model-free comparison with the planned samples and exit code"
        _check_comparison(result, scenario, code, baseline=baseline, candidate=candidate)
        reason = "invalid output file or difference from stdout"
        require(_same(parse_json(_read(Path(output)).decode("utf-8")), result), reason)
    except (OSError, ValueError, LookupError, TypeError, AttributeError, RecursionError):
        raise _ComparisonError(f"Regression demo {scenario} comparison failed (exit {code}): {reason}") from None
    return code, result


def _demo_directory(output_dir):
    return Path(output_dir) if output_dir is not None else ROOT / "runs/regression-demo" / str(uuid4())


def generate_regression_demo(output_dir=None, *, on_verified=None):
    """Check all three gates and pass the verified five files to an optional publisher."""
    directory = _demo_directory(output_dir)
    directory.mkdir(parents=True, exist_ok=False)
    directory = directory.resolve()
    inputs, artifacts = directory / "inputs", directory / "artifacts"
    inputs.mkdir()
    artifacts.mkdir()
    config = {"provider": "synthetic", "model": "scripted", "profile": "headless",
              "pluginVersion": load_json(ROOT / "package.json")["version"]}
    case = load_json(ROOT / "fixtures/evaluation/rename-confirmation.case.json")
    case["configRef"] = config.copy()
    save_json(inputs / "rename-confirmation.case.json", case)
    manifest = {"experimentFormatVersion": 1, "experimentName": "synthetic-regression-gates", "repetitions": 2,
                "failurePolicy": "continue", "cases": [{"entryId": "confirmation", "casePath": "rename-confirmation.case.json"}],
                "configurations": [{"configurationId": "scripted", "configRef": config}]}
    manifest_path = inputs / "regression.experiment.json"
    save_json(manifest_path, manifest)
    plan = plan_experiment(manifest_path, max_samples=2)
    replies = {row["sampleId"]: "done" for row in plan["samples"]}
    scripted = {"baseline": replies.copy(), "no-regression": replies.copy(),
                "regression": {**replies, "sample-000001": "WRONG"},
                "incomplete": {**replies, "sample-000001": "WRONG"}}
    save_json(inputs / "scripted-replies.json", scripted)
    paths = {}
    for name, answers in scripted.items():
        experiment = run_experiment(manifest_path, directory / "experiments", max_samples=2,
                                    expected_plan_sha256=plan["planFingerprint"]["sha256"],
                                    stop_after=1 if name == "incomplete" else None, _synthetic_replies=answers)
        require(experiment.get("modelCalled") is False and experiment["executionMode"] == "synthetic",
                "Regression demo must not execute live models")
        require(experiment["status"] == ("stopped" if name == "incomplete" else "completed"),
                "Synthetic experiment did not reach its expected terminal state")
        path = directory / "experiments" / experiment["experimentId"] / "experiment-result.json"
        require(str(path.parent) == experiment["experimentDirectory"] and _same(experiment, load_json(path)),
                "Unexpected saved regression demo experiment")
        paths[name] = path

    source_roots = (inputs, directory / "experiments")
    before = {root.name: _digests(root) for root in source_roots}
    scenarios = []
    reports = {}
    for name, code in SCENARIOS:
        output = artifacts / (name + ".json")
        actual_code, result = _compare(paths["baseline"], paths[name], output, name)
        require(result["baseline"]["sourceResult"] == str(paths["baseline"])
                and result["candidate"]["sourceResult"] == str(paths[name]), "Unexpected regression demo pairing")
        reports[name] = result
        scenarios.append({"id": name, "expectedExitCode": code, "actualExitCode": actual_code,
                          "outcome": result["outcome"], "counts": result["counts"],
                          "comparisonPath": str(output), "candidatePath": str(paths[name])})
    check_suite(reports)
    require(before == {root.name: _digests(root) for root in source_roots}, "Regression comparison modified its source archives")
    index = {"regressionDemoFormatVersion": 1, "demoId": str(uuid4()), "generatedAt": datetime.now(timezone.utc).isoformat(),
             "status": "completed", "source": "synthetic", "modelCalled": False, "outputDirectory": str(directory),
             "artifactsDirectory": str(artifacts), "baselinePath": str(paths["baseline"]),
             "sourceArchivesUnchanged": True, "archiveFilesChecked": sum(len(value) for value in before.values()),
             "archiveSha256": before, "scenarios": scenarios}
    lines = ["# Synthetic regression gate examples", "", "source=synthetic; modelCalled=false.", "",
             "| Scenario | Expected / actual exit | Outcome | Compared / planned | Regressions | Unavailable |",
             "| --- | --- | --- | --- | --- | --- |"]
    for row in scenarios:
        counts = row["counts"]
        lines.append(f"| `{row['id']}.json` | {row['expectedExitCode']} / {row['actualExitCode']} | "
                     f"{row['outcome']} | {counts['compared']} / {counts['total']} | {counts['regression']} | {counts['unavailable']} |")
    lines.extend(["", "Demo success means all expected exit codes and evidence checks matched, not that all tasks passed.",
                  "The incomplete example retains one confirmed regression and one unstarted sample; exit 2 takes priority.",
                  "Real gates must propagate the comparison CLI's original exit code; this demo only checks fixed examples.",
                  "These synthetic observations do not measure model performance. Source archive SHA-256 values stayed unchanged.",
                  "Only these five generated comparison/summary files are CI artifacts. Source archives are not included.", ""])
    files = {"summary.md": "\n".join(lines).encode("utf-8"), "index.json": _json(index)}
    _files(artifacts, files, write=True)
    files.update({name + ".json": _json(report) for name, report in reports.items()})
    _inventory(artifacts, ARTIFACT_NAMES)
    _files(artifacts, files)
    if on_verified is not None:
        on_verified(files)
    return index


def publish_summary(directory, *, bundle_sha256):
    workflow_bundle.publish_summary(directory, ARTIFACT_NAMES, bundle_sha256=bundle_sha256)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--output-dir", help="New output directory; an existing path is never overwritten")
    parser.add_argument("--github-output", action="store_true",
                        help="Append the verified five-file digest to GITHUB_OUTPUT after generation.")
    args = parser.parse_args(argv)
    phase = "Regression demo failed"
    try:
        if args.github_output:
            root = _directory(_demo_directory(args.output_dir)).resolve()
            phase = "Invalid GITHUB_OUTPUT"
            step_output = workflow_bundle.step_file(os.environ["GITHUB_OUTPUT"], root)
            phase = "Regression demo failed"
            verified = []
            index = generate_regression_demo(root, on_verified=verified.append)
            # Do not append anything if generation fails, even after the callback.
            phase = "Regression demo step output failed"
            files, = verified
            workflow_bundle.write_output(step_output, root, files, ARTIFACT_NAMES)
        else:
            index = generate_regression_demo(args.output_dir)
        print(json.dumps(index, ensure_ascii=False), flush=True)
        return 0
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, LookupError, TypeError, AttributeError, RuntimeError, subprocess.SubprocessError) as error:
        detail = str(error) if isinstance(error, _ComparisonError) else f"{phase} ({type(error).__name__})"
        print(json.dumps({"regressionDemoFormatVersion": 1, "source": "synthetic", "modelCalled": False,
                          "status": "error", "error": detail}, ensure_ascii=False), flush=True)
        return 2


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
