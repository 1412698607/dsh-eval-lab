"""Generate and independently recheck a fixed synthetic strategy comparison for CI."""
import argparse
from collections import Counter
from contextlib import ExitStack
import hashlib
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

from . import strategy_experiment as experiment
from .candidate import _publish, _stage
from .environment import snapshot_digest
from .evaluate import inspection_session
from .formats import parse_json, require
from .runner import ROOT
from .strategy_public import public_files


PAYLOAD = ("strategy.json", "summary.md")
MEMBERS = {*PAYLOAD, "manifest.json"}


def _checked_manifest(files):
    require(files.keys() == MEMBERS and all(type(data) is bytes and data for data in files.values()),
            "Unexpected public files")
    manifest = parse_json(files["manifest.json"].decode("utf-8"))
    expected = {name: {"sha256": hashlib.sha256(files[name]).hexdigest(), "bytes": len(files[name])}
                for name in PAYLOAD}
    require(type(manifest["strategyManifestFormatVersion"]) is int and manifest["strategyManifestFormatVersion"] == 1
            and manifest["source"] == "synthetic" and manifest["modelCalled"] is False
            and manifest["includesRawEvidence"] is False
            and snapshot_digest(manifest["files"]) == snapshot_digest(expected), "Invalid public manifest")
    return manifest


def read_summary(directory, *, manifest_sha256=None):
    """Check bundle consistency and an optional generation digest. Use --verify for evidence checks."""
    directory = experiment._directory(directory)
    experiment._inventory(directory, MEMBERS)
    files = {name: experiment._read(directory / name) for name in MEMBERS}
    if manifest_sha256 is not None:
        require(hashlib.sha256(files["manifest.json"]).hexdigest() == manifest_sha256,
                "Public manifest differs from the verified generation")
    manifest = _checked_manifest(files)
    strategy = parse_json(files["strategy.json"].decode("utf-8"))
    require(strategy["source"] == "synthetic" and strategy["modelCalled"] is False
            and manifest["planSha256"] == strategy["planSha256"]
            and manifest["policySha256"] == strategy["policySha256"], "Inconsistent public strategy metadata")
    return files["summary.md"]


def _check_artifacts(directory, files):
    experiment._inventory(directory, MEMBERS)
    experiment._files(directory, files)


def _recheck(source, generated_digest):
    plan_path = source / "plan.json"
    original = experiment._read(plan_path)
    report = experiment.verify_experiment(source)
    require(original == experiment._read(plan_path), "Experiment plan changed during verification")
    plan = parse_json(original.decode("utf-8"))
    for item in (plan, report):
        require(item["source"] == "synthetic" and item["modelCalled"] is False
                and type(item["repeats"]) is int and item["repeats"] == 2, "Expected two synthetic rounds")
    require(report["planSha256"] == snapshot_digest(plan)
            and (generated_digest is None or generated_digest == snapshot_digest(report)),
            "Experiment changed during verification")
    return plan, report


def _artifacts(root, files, *, verify):
    artifacts = root / "artifacts"
    if not verify:
        # Never expose partial writes under the directory CI consumes.
        with ExitStack() as cleanup:
            staging, _ = _stage(artifacts, artifacts, files, cleanup)
            _check_artifacts(staging, files)
            experiment._inventory(root, ("experiment", staging.name))
            _publish(staging, artifacts)
            cleanup.pop_all()
    experiment._inventory(root, ("experiment", "artifacts"))
    _check_artifacts(artifacts, files)
    return artifacts


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--output-dir", help="Create this new root for the experiment and public artifacts.")
    mode.add_argument("--verify", help="Recheck an existing output root without executing policies or writing files.")
    parser.add_argument("--inspect-mode", choices=("single", "worker"), default="worker",
                        help="Node inspector mode for the offline recheck only (default worker).")
    parser.add_argument("--github-output", action="store_true",
                        help="Append the verified manifest digest to GITHUB_OUTPUT after generation.")
    try:
        args = parser.parse_args(argv)
        if args.github_output and (args.verify is not None or not os.environ.get("GITHUB_OUTPUT")):
            parser.error("--github-output requires generation and GITHUB_OUTPUT")
    except SystemExit as exit:
        return exit.code
    verify = args.verify is not None
    phase = ("invalid root, expected experiment and artifacts directories" if verify else
             "invalid output, use a new directory without links")
    try:
        directory = args.verify if verify else args.output_dir
        root = experiment._directory(directory if directory is not None else ROOT / "runs/strategy-ci" / str(uuid4()))
        if args.github_output:
            step_output = Path(os.environ["GITHUB_OUTPUT"]).resolve()
            require(not step_output.is_relative_to(root.resolve()), "Step output must be outside the experiment")
        if verify:
            experiment._inventory(root, ("experiment", "artifacts"))
        else:
            root.mkdir(parents=True, exist_ok=False)
        root = root.resolve(strict=True)
        source = experiment._directory(root / "experiment")
        generated_digest = None
        if not verify:
            phase = "generation failed, inspect the retained experiment before retrying in a new directory"
            actual, generated = experiment.generate_experiment(source, repeats=2)
            require(actual == source, "Unexpected experiment directory")
            generated_digest = snapshot_digest(generated)

        phase = "source verification failed, check the plan, task evidence and report"
        with inspection_session(args.inspect_mode):
            plan, report = _recheck(source, generated_digest)
        phase = "public report failed, check the synthetic matrix and manifest"
        counts = Counter(row["outcome"] for row in report["observations"])
        files = public_files(plan, report)
        manifest = _checked_manifest(files)
        require(manifest["planSha256"] == report["planSha256"] and manifest["policySha256"] == plan["policySha256"],
                "Unrelated public manifest")
        phase = ("artifact verification failed, check the three public files" if verify else
                 "artifact publication failed, check output permissions and unexpected files")
        artifacts = _artifacts(root, files, verify=verify)
        if args.github_output:
            phase = "step output failed, check GITHUB_OUTPUT"
            # The exact manifest pins both payload digests and lengths across Actions steps.
            digest = hashlib.sha256(files["manifest.json"]).hexdigest()
            with step_output.open("ab") as stream:
                stream.write(f"manifest_sha256={digest}\n".encode("ascii"))
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, TypeError, LookupError, AttributeError, RuntimeError,
            ArithmeticError, subprocess.SubprocessError) as error:
        # Evidence validation errors can contain arbitrary recorded text.
        print(f"Strategy CI {phase} ({type(error).__name__})", file=sys.stderr)
        return 2
    print(f"source=synthetic modelCalled=false samples={counts.total()} passed={counts['passed']} "
          f"failed={counts['failed']} unevaluable={counts['unevaluable']}")
    print(f"Verified {artifacts}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
