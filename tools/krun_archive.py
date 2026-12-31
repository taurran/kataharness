"""krun_archive.py - the bulky files of a closed run in one compressed file (bounded-disk B12).

The next run, an evaluator and a person read a few small files of a run by their names; those stay as they are. Logs of checks, commit
messages, copies of hooks and saved files are looked at rarely and repeat each other, so one archive holds them.
"""
from __future__ import annotations

import contextlib
import os
import tarfile
from pathlib import Path

import krun_worktree as kw
from fs_atomic import patiently
from krun_env import read_in, remove_in
from krun_record import Run

NAME = "archive.tar.xz"
_FOLDERS = ("messages", "hooks", "diffs")


def _bulky(run: Run) -> list[str]:
    folders = [name for name in _FOLDERS if kw._is_real_folder(run.dir / name)]
    logs = [name for name in kw._files_below(run.dir, "results") if name.endswith(".log")] if kw._is_real_folder(run.dir / "results") else []
    return sorted([*logs, *(name for folder in folders for name in kw._files_below(run.dir, folder))])


def pack(run: Run) -> int:
    """Put the bulky files into ``<run>/archive.tar.xz`` and delete them. Returns the bytes that this saved.

    The archive is read back and compared with every file before the first one is deleted. An archive that is there already stays, and
    then nothing is packed, so a closed run is never packed twice.
    """
    names, archive = _bulky(run), run.dir / NAME
    if not names or os.path.lexists(archive):
        return 0
    before, draft = sum(os.lstat(run.dir / name).st_size for name in names), archive.with_name(f"{NAME}-{run.deps.token(4)}")
    try:
        with tarfile.open(draft, "x:xz") as packed:
            for name in names:
                read_in(run.dir, name)  # refuses a link
                packed.add(run.dir / name, name, recursive=False)
        with tarfile.open(draft) as packed:
            same = [entry.name for entry in packed if (held := packed.extractfile(entry)) and held.read() == (run.dir / entry.name).read_bytes()]
        if same != names:
            raise OSError("the archive does not hold every file")
        patiently(os.replace, draft, archive)
    finally:
        Path(draft).unlink(missing_ok=True)
    for name in names:
        remove_in(run.dir, name)
    for folder in _FOLDERS:
        for place, _, _ in os.walk(run.dir / folder, topdown=False):
            with contextlib.suppress(OSError):  # a file that came in the meantime keeps its folder
                os.rmdir(place)
    return before - archive.stat().st_size
