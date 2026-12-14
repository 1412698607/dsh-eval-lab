"""Exercise and recheck the synthetic same-name strategy regression gates."""
import argparse
from contextlib import ExitStack
import os
import subprocess
import sys
from uuid import uuid4

from . import workflow_bundle
from .candidate import _publish, _stage
from .drill_report import checked_files
from .drill_runner import DrillProcessError, run_drill
from .evaluate import inspection_session
from .formats import parse_json, require
from .runner import ROOT
from .strategy_experiment import _directory, _files, _inventory, _json, _read
from .strategy_regression import _output


EVIDENCE = {"baseline", "broken", "equivalent", "restored", "incomplete", "comparisons", "exits.json"}
PUBLIC = {"drill.json", "summary.md"}


def read_summary(directory, *, bundle_sha256):
    return workflow_bundle.read_summary(directory, PUBLIC, bundle_sha256=bundle_sha256)


def publish_summary(directory, *, bundle_sha256):
    workflow_bundle.publish_summary(directory, PUBLIC, bundle_sha256=bundle_sha256)


def _artifacts(root, exits, files, *, verify):
    target = root / "artifacts"
    require(files.keys() == PUBLIC and all(type(data) is bytes and data for data in files.values()),
            "Unexpected public drill files")
    if not verify:
        with ExitStack() as cleanup:
            stage, _ = _stage(target, target, files, cleanup)
            _inventory(stage, PUBLIC)
            _files(stage, files)
            _inventory(root, EVIDENCE | {stage.name})
            _files(root, {"exits.json": _json(exits)})
            _publish(stage, target)
            cleanup.pop_all()
    _inventory(root, EVIDENCE | {"artifacts"})
    _files(root, {"exits.json": _json(exits)})
    _inventory(target, PUBLIC)
    _files(target, files)
    return target


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--output-dir", help="Create a new directory for all drill evidence and public files.")
    mode.add_argument("--verify", help="Recheck a complete drill directory without running policies or writing files.")
    parser.add_argument("--inspect-mode", choices=("single", "worker"), default="worker",
                        help="Node inspector mode for the offline recheck only (default worker).")
    parser.add_argument("--github-output", action="store_true",
                        help="Append the verified two-file digest to GITHUB_OUTPUT after generation.")
    try:
        args = parser.parse_args(argv)
        if args.github_output and (args.verify is not None or not os.environ.get("GITHUB_OUTPUT", "").strip()):
            parser.error("--github-output requires generation and GITHUB_OUTPUT")
    except SystemExit as exit:
        return exit.code

    verify = args.verify is not None
    phase = "invalid drill directory" if verify else "invalid output, use a new directory without links"
    try:
        if verify:
            root = _directory(args.verify).resolve(strict=True)
            _inventory(root, EVIDENCE | {"artifacts"})
            exits = parse_json(_read(root / "exits.json").decode("utf-8"))
        else:
            default = ROOT / "runs/strategy-drill" / str(uuid4())
            root, _ = _output(default if args.output_dir is None else args.output_dir)
            if args.github_output:
                phase = "invalid GITHUB_OUTPUT"
                step_output = workflow_bundle.step_file(os.environ["GITHUB_OUTPUT"], root)
                phase = "invalid output, use a new directory without links"
            root.mkdir(parents=True, exist_ok=False)
            _inventory(_directory(root), ())
            phase = "generation failed, inspect the retained evidence"
            exits = run_drill(root)
            _files(root, {"exits.json": _json(exits)}, write=True)
            _inventory(root, EVIDENCE)

        phase = "verification failed, check snapshots, comparisons and observed exits"
        with inspection_session(args.inspect_mode):
            files = checked_files(root, exits)
        phase = "artifact verification failed" if verify else "artifact publication failed"
        artifacts = _artifacts(root, exits, files, verify=verify)
        if args.github_output:
            phase = "step output failed, check GITHUB_OUTPUT"
            workflow_bundle.write_output(step_output, root, files, PUBLIC)
    except KeyboardInterrupt:
        return 130
    except DrillProcessError as error:
        # The runner limits this diagnostic to known stages, scenarios and exit codes.
        print(error, file=sys.stderr)
        return 2
    except (OSError, ValueError, TypeError, LookupError, AttributeError, RuntimeError,
            ArithmeticError, subprocess.SubprocessError) as error:
        # Errors from saved evidence can include private payload text.
        print(f"Strategy drill {phase} ({type(error).__name__})", file=sys.stderr)
        return 2
    print("source=synthetic modelCalled=false", *(f"{name}={code}" for name, code in exits.items()))
    print(f"Verified {artifacts}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
