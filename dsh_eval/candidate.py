"""Prepare or recheck a focused regression candidate against one saved failure, offline."""
import argparse
from contextlib import ExitStack, contextmanager
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import tempfile

from .candidate_focus import build_focus, verify_focus
from .candidate_source import IneligibleFailure, assert_source_unchanged, read_failure
from .evaluate import evaluate
from .formats import require


CASE = "candidate.case.json"
REVIEW = "review.json"
NOT_ELIGIBLE = "not_eligible: select a completed task with a complete recording and a failed required assertion"
INVALID_SOURCE = "invalid_source: check the original task files for missing, changed or conflicting evidence"
INVALID_OUTPUT = "invalid_output: use an ordinary directory outside the task and a fresh path for generation"
VERIFICATION_FAILED = "verification_failed: check both candidate files and their focused verdict against the source"


class _Rejected(ValueError):
    pass


@contextmanager
def _phase(message):
    # Never echo arbitrary parser errors, prompts or tool results to the terminal.
    try:
        yield
    except IneligibleFailure as error:
        raise _Rejected(NOT_ELIGIBLE) from error
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError, OverflowError, IndexError) as error:
        raise _Rejected(message) from error


def _encode(value):
    return (json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def _plain(info):
    return not stat.S_ISLNK(info.st_mode) and not (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _directory(path, source):
    """Return normalized path and first missing component after checking every existing parent."""
    raw = Path(path)
    if os.name == "nt":
        require(all(part == ".." or (":" not in part and part == part.rstrip(" .") and not Path(part).is_reserved())
                    for part in raw.parts if part != raw.anchor), "Invalid Windows path component")
    if ".." in raw.parts:
        for component in raw.absolute().parents:
            require(not component.is_symlink() and not component.is_junction(), "Redirected candidate path")
    target = Path(os.path.abspath(raw))
    for parent in (*reversed(target.parents), target):
        try:
            info = parent.lstat()
        except FileNotFoundError:
            require(parent != parent.parent, "Missing output root")
            return target, parent
        require(_plain(info) and stat.S_ISDIR(info.st_mode), "Expected ordinary directories")
        require(not parent.samefile(source), "Candidate directory must be outside the source task")
    return target, None


def _check_files(directory, files):
    require({path.name for path in directory.iterdir()} == files.keys(), "Unexpected candidate inventory")
    for name, data in files.items():
        path = directory / name
        info = path.lstat()
        require(_plain(info) and stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                and info.st_size == len(data) and path.read_bytes() == data, "Candidate file changed")


def _publish(stage, target):
    # POSIX rename() may silently replace an empty directory created after preflight.
    if os.name == "nt":
        stage.rename(target)
        return
    import ctypes
    libc = ctypes.CDLL(None, use_errno=True)
    old, new = os.fsencode(stage), os.fsencode(target)
    if sys.platform == "linux" and hasattr(libc, "renameat2"):
        result = libc.renameat2(-100, old, -100, new, 1)  # AT_FDCWD, RENAME_NOREPLACE
    elif sys.platform == "darwin" and hasattr(libc, "renamex_np"):
        result = libc.renamex_np(old, new, 4)  # RENAME_EXCL
    else:
        raise OSError("Exclusive directory rename unavailable")
    if result != 0:
        number = ctypes.get_errno()
        raise OSError(number, os.strerror(number))


def _remove_owned(path, original):
    # Never recurse into unexpected files or clean up a replacement directory.
    try:
        if all(_plain(parent.lstat()) for parent in path.parents) and os.path.samestat(path.lstat(), original):
            if stat.S_ISDIR(original.st_mode):
                path.rmdir()
            else:
                path.unlink()
    except FileNotFoundError:
        pass


def _stage(target, destination, files, cleanup):
    # Publish the first missing directory, so even nested parents stay absent on failure.
    stage = Path(tempfile.mkdtemp(prefix=".candidate-", dir=destination.parent))
    cleanup.callback(_remove_owned, stage, stage.lstat())
    directory = stage
    for part in target.relative_to(destination).parts:
        directory = directory / part
        directory.mkdir()
        cleanup.callback(_remove_owned, directory, directory.lstat())
    for name, data in files.items():
        path = directory / name
        with path.open("xb") as stream:
            cleanup.callback(_remove_owned, path, os.fstat(stream.fileno()))
            stream.write(data)
    return stage, directory


def prepare_candidate(evidence_path, *, output_dir=None, verify=None):
    """Rebuild both files from the source. Verification never writes to disk."""
    require((output_dir is None) != (verify is None), "Provide exactly one candidate directory")
    evidence_path = Path(evidence_path)
    with _phase(INVALID_SOURCE):
        evaluation, source = read_failure(evidence_path)
        task = evidence_path.resolve(strict=True).parent
    with _phase(NOT_ELIGIBLE):
        case, focus = build_focus(evaluation)
    with _phase(INVALID_SOURCE):
        case_bytes = _encode(case)
        review = {"candidateFormatVersion": 1, "status": "pending_review", "modelCalled": False,
                  "source": source, "focus": focus, "candidateFileSha256": hashlib.sha256(case_bytes).hexdigest()}
        files = {CASE: case_bytes, REVIEW: _encode(review)}
    with ExitStack() as cleanup:
        with _phase(INVALID_OUTPUT):
            directory, destination = _directory(verify if verify is not None else output_dir, task)
            if verify is None:
                require(destination is not None, "Candidate output already exists")
                stage, directory = _stage(directory, destination, files, cleanup)
            else:
                require(destination is None, "Missing candidate directory")
        with _phase(VERIFICATION_FAILED):
            _check_files(directory, files)
            focused = evaluate(directory / CASE, evidence_path)
            verify_focus(evaluation, focused, focus)
        with _phase(INVALID_SOURCE):
            assert_source_unchanged(evidence_path, source)
        with _phase(VERIFICATION_FAILED):
            _directory(directory, task)
            _check_files(directory, files)
        if verify is None:
            with _phase(INVALID_OUTPUT):
                _publish(stage, destination)
                cleanup.pop_all()
    return review


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--evidence", required=True, type=Path, help="Single task evidence.json")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--output-dir", type=Path, help="New directory outside the task")
    mode.add_argument("--verify", type=Path, help="Recheck an existing candidate directory, read only")
    try:
        args = parser.parse_args(argv)
        review = prepare_candidate(args.evidence, output_dir=args.output_dir, verify=args.verify)
    except KeyboardInterrupt:
        return 130
    except (_Rejected, OSError) as error:
        print(f"Candidate rejected: {error if isinstance(error, _Rejected) else INVALID_OUTPUT}", file=sys.stderr)
        return 2
    action = "verified" if args.verify is not None else "created"
    focus = review["focus"]
    print(f"candidate={action} status=pending_review modelCalled=false omitted={len(focus['omittedAssertionIds'])}")
    for root in focus["roots"]:
        print(f"root={json.dumps(root['id'])} type={root['type']} reasonCode={root['reasonCode']} "
              f"locations={json.dumps(root['locations'], separators=(',', ':'))}")
    print("Manual review required. Same-trace check only. Review inputs and omitted rules before reuse.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
