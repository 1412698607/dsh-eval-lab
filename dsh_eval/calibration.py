"""Prepare and judge local evidence cards offline, then report on judged samples only."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys

from .calibration_report import build_report, render_report
from .calibration_source import assert_unchanged, index_sources, read_sample
from .candidate import _check_files, _directory, _encode, _plain, _publish, _remove_owned, _stage
from .evaluate import evaluate
from .formats import fields, nonempty_unicode, parse_json, require


LABELS = ("passed", "failed", "unevaluable")


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _pair(name, value):
    data = _encode(value)
    return {f"{name}.json": data, f"{name}.sha256": (_digest(data) + "\n").encode("ascii")}


def _ordinary(path):
    path = Path(path).absolute()
    for parent in (*reversed(path.parents), path):
        info = parent.lstat()
        require(_plain(info) and stat.S_ISDIR(info.st_mode), "Expected ordinary directories")
    return path.resolve(strict=True)


def _read(path):
    info = path.lstat()
    require(_plain(info) and stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "Expected an ordinary file")
    return path.read_bytes()


def _read_pair(directory, name):
    value = parse_json(_read(directory / f"{name}.json").decode("utf-8"))
    require(all(_read(directory / key) == data for key, data in _pair(name, value).items()),
            "File or digest changed")
    return value


def _write(directory, files, cleanup):
    for name, data in files.items():
        path = directory / name
        with path.open("xb") as stream:
            cleanup.callback(_remove_owned, path, os.fstat(stream.fileno()))
            stream.write(data)


def _tasks(entries):
    return {Path(row["binding"]["evidencePath"]).parent for row in entries}


def _generate(path, protected, files, verify, *, cards=None):
    """Publish only a complete, checked directory. Never merge into existing output."""
    require(protected, "Missing source protection")
    for source in protected:
        target, destination = _directory(path, source)
        require(destination is not None, "Output already exists")
    with ExitStack() as cleanup:
        stage, directory = _stage(target, destination, files, cleanup)
        if cards is not None:
            for name in ("cards", "judgments"):
                folder = directory / name
                folder.mkdir()
                cleanup.callback(_remove_owned, folder, folder.lstat())
            _write(directory / "cards", cards, cleanup)
        verify()
        _ordinary(directory)
        if cards is not None:
            _check_files(_ordinary(directory / "cards"), cards)
            _check_files(_ordinary(directory / "judgments"), {})
            require({p.name for p in directory.iterdir()} == files.keys() | {"cards", "judgments"}
                    and all(_read(directory / key) == data for key, data in files.items()), "Incomplete deck")
        else:
            _check_files(directory, files)
        _publish(stage, destination)
        cleanup.pop_all()


def _check_entries(entries):
    require(isinstance(entries, list) and entries, "Empty deck")
    ids, cases, recordings = set(), set(), set()
    for row in entries:
        fields(row, ("id", "binding", "cardSha256"))
        identifier, binding = row["id"], row["binding"]
        require(re.fullmatch(r"[0-9]{2,}", identifier) and identifier not in ids, "Invalid or duplicate card ID")
        ids.add(identifier)
        require(binding["caseRunId"] not in cases, "Duplicate task")
        cases.add(binding["caseRunId"])
        recording = binding["runId"], binding["sessionId"]
        require(all(recording) and recording not in recordings, "Invalid or duplicate recording")
        recordings.add(recording)
        assert_unchanged(binding)


def _prepare(args):
    if args.index is not None:
        indexed = index_sources(args.index, args.root or Path.cwd())
        sources = [(item["id"], item["evidencePath"], item) for item in indexed]
    else:
        require(args.root is None, "Only an index accepts --root")
        sources = [(f"{i:02d}", path, None) for i, path in enumerate(args.evidence, 1)]
    entries, cards = [], {}
    for identifier, path, index_row in sources:
        binding, card, _, _ = read_sample(path, indexed=index_row)
        data = _encode({"id": identifier, **card})
        cards[f"{identifier}.json"] = data
        entries.append({"id": identifier, "binding": binding, "cardSha256": _digest(data)})
    _check_entries(entries)
    manifest = {"calibrationDeckFormatVersion": 1, "samples": entries}
    _generate(args.output_dir, _tasks(entries), _pair("manifest", manifest), lambda: _check_entries(entries),
              cards=cards)
    return {"total": len(entries), "ids": [item["id"] for item in entries]}


def _record(entry, judgment):
    fields(judgment, ("label", "reason", "recognized", "prior"))
    require(judgment["label"] in LABELS and nonempty_unicode(judgment["reason"])
            and type(judgment["recognized"]) is bool and type(judgment["prior"]) is bool,
            "Invalid human judgment")
    return {"calibrationJudgmentFormatVersion": 1, "id": entry["id"], "cardSha256": entry["cardSha256"],
            "bindingSha256": _digest(_encode(entry["binding"])), "judgment": judgment}


def _load(deck):
    require({p.name for p in _ordinary(deck).iterdir()} ==
            {"manifest.json", "manifest.sha256", "cards", "judgments"}, "Unexpected deck inventory")
    manifest = _read_pair(deck, "manifest")
    fields(manifest, ("calibrationDeckFormatVersion", "samples"))
    version = manifest["calibrationDeckFormatVersion"]
    require(type(version) is int and version == 1, "Unsupported deck")
    entries = manifest["samples"]
    _check_entries(entries)
    require(not any(deck.is_relative_to(task.resolve()) for task in _tasks(entries)), "Deck inside task")
    cards, judgments = _ordinary(deck / "cards"), _ordinary(deck / "judgments")
    require({p.name for p in cards.iterdir()} == {f"{row['id']}.json" for row in entries}, "Card inventory changed")
    names = {p.name for p in judgments.iterdir()}
    records = {}
    for entry in entries:
        key = entry["id"]
        require(_digest(_read(cards / f"{key}.json")) == entry["cardSha256"], "Card changed")
        if f"{key}.json" in names:
            record = _read_pair(judgments, key)
            require(_encode(record) == _encode(_record(entry, record["judgment"])), "Unbound judgment")
            records[key] = record["judgment"]
            names.difference_update((f"{key}.json", f"{key}.sha256"))
    require(not names, "Unexpected judgment inventory")
    return entries, records


def _sample(entry):
    binding, card, saved, fresh = read_sample(entry["binding"]["evidencePath"])
    card = {"id": entry["id"], **card}
    require(_encode(binding) == _encode(entry["binding"]) and _digest(_encode(card)) == entry["cardSha256"],
            "Source no longer matches this card")
    return card, saved, fresh


def _candidate_bytes(path, deck, tasks):
    _ordinary(path.parent)
    if os.name == "nt":
        require(":" not in path.name and path.name == path.name.rstrip(" .") and not path.is_reserved(),
                "Invalid candidate filename")
    resolved = path.resolve(strict=True)
    require(not any(resolved.is_relative_to(root) for root in {*tasks, deck}),
            "Candidate inside a task or deck")
    return _read(path)


def _candidate(path, data, fresh):
    case = parse_json(data.decode("utf-8"))

    def fixed(value):
        return _encode({k: v for k, v in value.items() if k != "assertions"})

    require(fixed(case) == fixed(fresh["case"]), "Only assertions may change")
    revised = evaluate(path, fresh["association"]["evidencePath"])
    require(_encode(revised["case"]) == _encode(case), "Candidate changed")
    for key in ("runId", "sessionId"):
        require(revised["association"][key] == fresh["association"][key], "Comparison recording changed")
    for key in ("caseRunId", "source", "recording", "execution", "metrics", "configuration", "budgetEnforcement"):
        require(_encode(revised[key]) == _encode(fresh[key]), "Comparison evidence changed")
    return revised


def _report(args, deck, entries, records):
    candidates = dict(args.candidate)
    require(len(candidates) == len(args.candidate) and candidates.keys() <= records.keys(),
            "Expected at most one candidate for each judged ID")
    tasks = _tasks(entries)
    frozen = {Path(path): _candidate_bytes(Path(path), deck, tasks) for path in candidates.values()}
    rows = []
    for entry in entries:
        key = entry["id"]
        row = {"id": key, "judgment": records.get(key)}
        if key in records:
            _, saved, fresh = _sample(entry)
            revised = None
            if key in candidates:
                path = Path(candidates[key])
                revised = _candidate(path, frozen[path], fresh)
            row.update(source=fresh["source"], caseRunId=fresh["caseRunId"], saved=saved, fresh=fresh, candidate=revised)
        rows.append(row)
    report = build_report(rows)
    files = {"report.json": _encode(report), "report.md": render_report(report).encode("utf-8")}

    def verify():
        require(_load(deck) == (entries, records), "Deck changed during report generation")
        require(all(_candidate_bytes(path, deck, tasks) == data for path, data in frozen.items()),
                "Candidate changed during report generation")

    _generate(args.output_dir, {*tasks, deck}, files, verify)
    return {key: report[key] for key in ("total", "judged", "pending")}


def _run(args):
    if args.command == "prepare":
        return _prepare(args)
    deck = _ordinary(args.deck)
    entries, records = _load(deck)
    if args.command == "report":
        return _report(args, deck, entries, records)
    if args.id is None:
        args.id = next((item["id"] for item in entries if item["id"] not in records), None)
        if args.id is None:
            return {"pending": 0, "message": "All cards have been judged."}
    entry = next((row for row in entries if row["id"] == args.id), None)
    require(entry is not None, "Unknown card")
    if args.command == "show":
        return _sample(entry)[0]
    require(args.id not in records, "Already judged")
    judgment = {"label": args.label, "reason": args.reason, "recognized": args.recognized, "prior": args.prior}
    record = _record(entry, judgment)
    _, saved, fresh = _sample(entry)
    with ExitStack() as cleanup:
        _write(_ordinary(deck / "judgments"), _pair(args.id, record), cleanup)
        require(_load(deck) == (entries, {**records, args.id: judgment}), "Judgment verification failed")
        cleanup.pop_all()
    return {"id": args.id, "judgment": judgment, "saved": saved["outcome"], "fresh": fresh["outcome"]}


class _Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            parser.error(f"Duplicate option {option_string}")
        setattr(namespace, self.dest, values)


def _arguments(argv):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("prepare", allow_abbrev=False, help="Create a new deck, preserving source order")
    mode = prepare.add_mutually_exclusive_group(required=True)
    mode.add_argument("--index", type=Path, action=_Once)
    mode.add_argument("--evidence", type=Path, action="append")
    prepare.add_argument("--root", type=Path, action=_Once, help="Resolve index paths from here (default: current directory)")
    prepare.add_argument("--output-dir", type=Path, required=True, action=_Once)
    show = commands.add_parser("show", allow_abbrev=False, help="Read a blind card, by default the next unjudged one")
    judge = commands.add_parser("judge", allow_abbrev=False, help="Record a human judgment once before revealing scores")
    report = commands.add_parser("report", allow_abbrev=False, help="Publish a new local report for judged cards")
    for command in (show, judge, report):
        command.add_argument("--deck", type=Path, required=True, action=_Once)
    show.add_argument("--id", action=_Once)
    judge.add_argument("--id", required=True, action=_Once)
    judge.add_argument("--label", choices=LABELS, required=True, action=_Once)
    judge.add_argument("--reason", required=True, action=_Once)
    judge.add_argument("--recognized", action="store_true", help="Mark that the reviewer recognized this sample")
    judge.add_argument("--prior", action="store_true", help="Transcribe an existing judgment")
    report.add_argument("--output-dir", type=Path, required=True, action=_Once)
    report.add_argument("--candidate", nargs=2, metavar=("ID", "CASE"), action="append", default=[])
    return parser.parse_args(argv)


def main(argv=None):
    try:
        args = _arguments(argv)
        result = _run(args)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
        return 0
    except KeyboardInterrupt:
        return 130
    except SystemExit as exit:
        return exit.code
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, OverflowError, IndexError):
        # Parser and evaluator errors can contain raw inputs, paths, IDs or verdicts.
        messages = {"prepare": "check unique source identities, evidence and a new external output directory",
                    "show": "check deck integrity, original evidence and card ID",
                    "judge": "check deck integrity, an unjudged ID and a nonblank reason",
                    "report": "check deck integrity, candidates for judged IDs and a new external output directory"}
        print(f"Calibration {args.command} rejected: {messages[args.command]}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
