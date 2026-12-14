"""Bind an Actions summary to the exact artifact bytes checked by the generating step."""
import hashlib
import os
from pathlib import Path
import stat

from .environment import snapshot_digest
from .formats import require
from .strategy_experiment import _directory, _inventory, _read


def _digest(files):
    return snapshot_digest({name: hashlib.sha256(data).hexdigest() for name, data in files.items()})


def read_summary(directory, names, *, bundle_sha256):
    """Return the checked bytes only if all files match this workflow's generation."""
    directory = _directory(directory)
    _inventory(directory, names)
    files = {name: _read(directory / name) for name in names}
    require(_digest(files) == bundle_sha256, "Artifact files differ from the verified generation")
    return files["summary.md"]


def step_file(path, root):
    """An Actions command file must not redirect changes into the checked directory."""
    require(str(path).strip(), "Missing Actions file")
    target = _directory(path).resolve()
    if os.name == "nt":
        require(":" not in target.name and not target.is_reserved() and target.name == target.name.rstrip(" ."),
                "Invalid Windows step file")
    require(not target.is_relative_to(root) and not root.is_relative_to(target)
            and (target.parent.is_dir() or root.is_relative_to(target.parent)),
            "Expected a step file outside the checked directory")
    try:
        info = target.lstat()
    except FileNotFoundError:
        return target
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "Expected a regular step file")
    return target


def _append_step(path, root, data):
    # Recheck immediately before appending. A previous record need not end with LF.
    with step_file(path, root).open("a+b") as stream:
        if stream.seek(0, os.SEEK_END):
            stream.seek(-1, os.SEEK_END)
            if stream.read(1) != b"\n":
                data = b"\n" + data
        stream.write(data)


def write_output(path, root, files, names):
    """Pin the verified bytes without trusting another read of the output directory."""
    require(files.keys() == names and all(type(data) is bytes and data for data in files.values()),
            "Unexpected public files")
    _append_step(path, root, f"bundle_sha256={_digest(files)}\n".encode("ascii"))


def publish_summary(directory, names, *, bundle_sha256):
    """Append only the verified bytes to a separate Actions summary file."""
    summary = read_summary(directory, names, bundle_sha256=bundle_sha256)
    _append_step(os.environ["GITHUB_STEP_SUMMARY"], Path(directory).resolve().parent, summary)
