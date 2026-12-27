"""krun_launch.py - starts a worker's long-running program and records it, so that ``krun`` can find it later.

Usage, from anywhere in the worktree: ``python krun_launch.py -- <program> [argument ...]``

It writes ``<worktree>/.kata/launched/<pid>.json`` with ``pid``, ``startedAt`` and ``argv``, waits for the program and
ends with its exit code. It runs inside the worker's own sandbox and adds no rights. The program is started without
a shell and its arguments are passed on unchanged. The stopped-worker check does not rely on this record.

Standard library only. Contract: DESIGN L36.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

#: Exit codes of the launcher itself. Any other code is the program's.
USAGE, CANNOT_RECORD, CANNOT_START = 2, 125, 127


def worktree_of(folder: Path) -> Path | None:
    """The nearest folder from here upwards that holds ``.git``."""
    return next((level for level in (folder, *folder.parents) if os.path.lexists(level / ".git")), None)


def _record(folder: Path, pid: int, started: datetime, argv: list[str]) -> None:
    """Write the record under a temporary name first, so that a reader never sees half of it."""
    text = json.dumps({"pid": pid, "startedAt": started.isoformat(), "argv": argv}, indent=2, sort_keys=True) + "\n"
    handle, made = tempfile.mkstemp(dir=folder, prefix=f".{pid}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as file:
            file.write(text)
        os.replace(made, folder / f"{pid}.json")
    except BaseException:
        os.unlink(made)
        raise


def launch(argv: list[str]) -> int:
    """Start ``argv``, record it and wait. Returns the exit code."""
    top = worktree_of(Path.cwd())
    if top is None:
        return _fail("the current folder is not in a Git worktree", CANNOT_RECORD)
    folder = top / ".kata" / "launched"
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        return _fail(f"{folder} cannot be made: {error.strerror}", CANNOT_RECORD)

    program: subprocess.Popen | None = None
    early: list[int] = []

    def pass_on(number: int, _frame: object) -> None:
        if program is None:
            early.append(number)
        elif number != signal.SIGINT:  # a terminal sends that one to the program itself
            program.send_signal(number)

    # Handlers, and not SIG_IGN, because the program would inherit that.
    for name in ("SIGINT", "SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), pass_on)
    started = datetime.now(UTC)
    try:
        program = subprocess.Popen(argv)
    except (OSError, ValueError) as error:
        return _fail(f"{argv[0]} could not be started: {getattr(error, 'strerror', None) or error}", CANNOT_START)
    if early:
        program.terminate()
    try:
        _record(folder, program.pid, started, argv)
    except OSError as error:  # an unrecorded program must not go on
        program.kill()
        program.wait()
        return _fail(f"{argv[0]} was stopped, because it could not be recorded: {error.strerror}", CANNOT_RECORD)
    code = program.wait()
    return code if code >= 0 else 128 - code


def _fail(message: str, code: int) -> int:
    print(f"krun_launch: {message}", file=sys.stderr)
    return code


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[0] != "--":
        return _fail("usage: krun_launch.py -- <program> [argument ...]", USAGE)
    return launch(argv[1:])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
