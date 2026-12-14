"""Generate or reopen a complete synthetic strategy demo in the local read-only viewer."""
import argparse
from contextlib import redirect_stdout
import json
from pathlib import Path
import sys
from urllib.parse import quote

from . import browser, strategy_regression
from .archive_paths import _is_link
from .formats import require
from .strategy_experiment import _directory, _inventory, _read
from .strategy_report import FAULTS
from .strategy_versions import load_version


REPORT_ID = "runs:regression/report.json"
_POLICIES = {"baseline": "ticket-reconcile", "candidate": "ticket-blind-retry", "fixed": "ticket-reconcile-list"}
_REPORTS = {
    "regression": ("baseline", "candidate", "3", 1, ("bothPassed", "regressed", "regressed")),
    "equivalent": ("baseline", "fixed", "3", 0, ("bothPassed", "bothPassed", "bothPassed")),
    "incomplete": ("baseline", "candidate", "all", 2,
                   ("bothPassed", "bothPassed", "incomparable", "regressed", "regressed", "regressed")),
    "fixed-check": ("candidate", "fixed", "3", 0, ("bothPassed", "improved", "improved")),
}


def _check_demo(root):
    """Restrict both viewer roots to a complete demo. Do not execute or re-score any task."""
    _inventory(root, {*_POLICIES, *_REPORTS})
    for name in _REPORTS:
        folder = root / name
        _inventory(folder, ("report.json", "summary.md"))
        for path in folder.iterdir():
            require(not _is_link(path) and path.is_file() and path.stat().st_nlink == 1,
                    "Expected ordinary strategy report files")

    versions = {}
    for name, policy in _POLICIES.items():
        folder = root / name
        _inventory(folder, ("inputs", "tasks", "plan.json", "policy.js.txt", "manifest.json"))
        # Omitting a policy selector also excludes the full matrix verification path.
        version = load_version(folder)
        require(version["archiveKind"] == "version" and version["policy"] == policy and version["repeats"] == 1
                and all(sample["captureStatus"] == "captured" for sample in version["samples"]),
                "Expected a complete single-policy demo snapshot")
        versions[name] = version

    roots = {"cases_root": root / "baseline/inputs", "runs_root": root}
    require(len({version["policySha256"] for version in versions.values()}) == 1,
            "Expected three demo policies from the same script")
    viewer = browser.ArtifactBrowser(**roots)
    for name, (left, right, budget, code, changes) in _REPORTS.items():
        document = viewer.document(f"runs:{name}/report.json")
        report = document["data"]
        require(document["kind"] == "strategy_regression" and document["strategyReportConsistent"] is True
                and report["source"] == "synthetic" and report["modelCalled"] is False
                and report["budget"] == budget and report["exitCode"] == code,
                f"Unexpected strategy demo report in {name}")
        for side, source in (("baseline", left), ("candidate", right)):
            require(report[side]["directory"] == "../" + source
                    and report[side]["archiveSha256"] == versions[source]["archiveSha256"],
                    f"Strategy report does not match the demo snapshots in {name}")
        pairs, evidence = report["pairs"], document["strategyEvidence"]
        budgets = (2, 3) if budget == "all" else (3,)
        require(len(pairs) == len(evidence) == len(changes)
                and [(pair["fault"], pair["maxToolCalls"]) for pair in pairs] ==
                [(fault, limit) for fault in FAULTS for limit in budgets]
                and tuple(pair["change"] for pair in pairs) == changes
                and all(item["consistent"] is True for item in evidence),
                f"Unexpected pairs or unavailable trajectories in {name}")
        summary = root / name / "summary.md"
        require(summary.stat().st_size <= browser.MAX_DOCUMENT_BYTES
                and _read(summary) == strategy_regression.render_summary(report).encode("utf-8"),
                f"Strategy summary does not match the report in {name}")
    return roots


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    directories = parser.add_mutually_exclusive_group()
    directories.add_argument("--output-dir", type=Path, help="Generate a new demo in a fresh directory")
    directories.add_argument("--existing", type=Path, help="Read an intact strategy-regression demo root only")
    parser.add_argument("--port", type=int, default=0, help="Loopback port (default 0 selects a free port)")
    parser.add_argument("--generate-only", action="store_true", help="Generate or check the demo without serving")
    try:
        args = parser.parse_args(argv)
        if not 0 <= args.port <= 65535:
            parser.error("--port must be between 0 and 65535")
        root = args.existing
        if root is None:
            with redirect_stdout(sys.stderr):
                root = strategy_regression.run_demo(args.output_dir)
        root = _directory(root).resolve(strict=True)
        roots = _check_demo(root)
        info = {"browserFormatVersion": 1, "source": "synthetic", "modelCalled": False,
                "outputDirectory": str(root), "reportId": REPORT_ID}
        if args.generate_only:
            print(json.dumps(info, ensure_ascii=False), flush=True)
            return 0
        with browser.create_server(**roots, port=args.port) as server:
            url = server.browser_url + "&strategy=" + quote(REPORT_ID, safe="")
            print(json.dumps({**info, "url": url, "readOnly": True, "stop": "Ctrl+C"}, ensure_ascii=False), flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
    except SystemExit as error:
        return error.code
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, OverflowError, IndexError) as error:
        print(f"Strategy browser failed: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
