"""Limits for every run of Kata's own tests, on the whole machine.

The tests start thousands of short programs, most of them ``git``. Several sessions, worktrees and scripts that each
run tests in parallel can therefore overheat a laptop, although each one looks harmless alone. ``conftest.py`` applies
these limits to every pytest process, whoever starts it:

- At most ``SLOTS`` test processes run at a time. Further ones wait. The slots are locked files in the user's
  temporary folder, so all checkouts share them, and the system frees a slot when its process ends in any way.
- They run with low priority.
- A process stops itself and everything it started after ``TIMEOUT`` seconds, or when the program that started it is gone.

A pytest that a test starts shares the slot of that test. ``run_all.py`` runs the whole suite within these limits.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt

SLOTS = 4
NICE = 10
TIMEOUT = 1800
EXIT_STOPPED = 124

_INSIDE = "KATA_TEST_SLOT"
_held: list[int] = []  # open files; closing one frees its lock


def folder() -> Path:
    user = os.getuid() if hasattr(os, "getuid") else "user"
    place = Path(tempfile.gettempdir()) / f"kata-test-limits-{user}"
    place.mkdir(mode=0o700, exist_ok=True)
    return place


def try_lock(path: Path) -> int | None:
    """The open file with its lock, or None when another process holds it. Children do not inherit it."""
    handle = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if fcntl:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        else:
            msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)
    except OSError:
        os.close(handle)
        return None
    return handle


def wait_for(names: list[str], what: str) -> int:
    """Wait until one of these locks is free and take it."""
    told = False
    while True:
        for name in names:
            handle = try_lock(folder() / name)
            if handle is not None:
                return handle
        if not told:
            print(f"kata tests: waiting for {what}", file=sys.stderr, flush=True)
            told = True
        time.sleep(0.5)


def apply() -> None:
    """Take a slot, lower the priority and start the watch. Does nothing in a pytest that a test started."""
    if os.environ.get(_INSIDE):
        return
    parent = os.getppid()
    threading.Thread(target=_watch, args=(parent, time.monotonic() + TIMEOUT), daemon=True).start()
    _held.append(wait_for([f"slot-{number}" for number in range(SLOTS)], f"one of {SLOTS} places; other tests are running"))
    os.environ[_INSIDE] = "1"
    if hasattr(os, "nice"):
        os.nice(max(0, NICE - os.nice(0)))


def _watch(parent: int, deadline: float) -> None:
    while time.monotonic() < deadline:
        if os.name != "nt" and os.getppid() != parent:
            why = "the program that started it is gone"
            break
        time.sleep(2)
    else:
        why = f"it ran longer than {TIMEOUT} seconds"
    print(f"kata tests: process {os.getpid()} stops itself, because {why}", file=sys.stderr, flush=True)
    stop_children(os.getpid())
    os._exit(EXIT_STOPPED)


def stop_children(pid: int) -> None:
    """End everything that ``pid`` started, also what its children started. ``pid`` itself goes on."""
    if os.name == "nt":
        return  # a stopped process does not take its children along there
    listing = subprocess.run(["/bin/ps", "-axo", "pid=,ppid="], capture_output=True, text=True).stdout
    children: dict[int, list[int]] = {}
    for line in listing.splitlines():
        child, above = map(int, line.split())
        children.setdefault(above, []).append(child)
    todo, found = [pid], []
    while todo:
        below = children.get(todo.pop(), [])
        found += below
        todo += below
    for child in found:
        try:
            os.kill(child, signal.SIGKILL)
        except OSError:
            pass  # it has ended
