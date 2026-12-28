"""Keeps Kata's own tests from overloading the machine, by its real load and heat.

The tests start thousands of short programs, most of them ``git``, and some files start far more than others. How many
test processes a machine can take therefore says little. ``conftest.py`` applies these rules to every pytest process,
whoever starts it and in whichever checkout:

- Before each test it looks at how busy the whole machine is, all programs counted. Above ``BUSY`` percent it waits. So
  heavy and light runs share what there is, and any number of them can be started.
- One process, the first, goes on even then, so that tests still finish while the operator's own programs keep the machine busy.
- When macOS reports heat, all but that one wait. When it reports heavy heat, all wait.
- They run with low priority.
- A process stops itself and everything it started when one test works longer than ``TIMEOUT`` seconds, or when the program that
  started it is gone. How long all tests take together does not count, as slower machines need more.

``KATA_TEST_BUSY`` sets another percentage. ``python tests/kata_limits.py`` prints the present load and heat.
``run_all.py`` runs the whole suite. Where the load cannot be read, only the last two rules apply.
"""
from __future__ import annotations

import ctypes
import os
import random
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

BUSY = 50.0
NICE = 10
TIMEOUT = 1800
EXIT_STOPPED = 124

_INSIDE = "KATA_TEST_LIMITED"
_held: list[int] = []  # open files; closing one frees its lock


# --------------------------------------------------------------------------- #
# Load and heat of the machine
# --------------------------------------------------------------------------- #


def _ticks() -> tuple[int, int] | None:
    """(idle, all) processor time since the start of the machine, or None where it cannot be read."""
    try:
        if sys.platform == "darwin":
            system = ctypes.CDLL(None)
            system.mach_host_self.restype = ctypes.c_uint
            values, count = (ctypes.c_uint * 4)(), ctypes.c_uint(4)  # user, system, idle, nice
            if system.host_statistics(system.mach_host_self(), 3, values, ctypes.byref(count)) != 0:
                return None
            return values[2], sum(values)
        if sys.platform.startswith("linux"):
            fields = [int(field) for field in Path("/proc/stat").read_text().splitlines()[0].split()[1:9]]
            return fields[3] + fields[4], sum(fields)
        if os.name == "nt":
            idle, kernel, user = ctypes.c_uint64(), ctypes.c_uint64(), ctypes.c_uint64()
            if ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
                return idle.value, kernel.value + user.value  # the kernel time holds the idle time
    except (OSError, AttributeError, ValueError, IndexError):
        pass
    return None


def heat() -> int:
    """macOS' own level: 0 normal, 1 moderate, 2 heavy, 3 and more critical. 0 where it cannot be read."""
    if sys.platform != "darwin":
        return 0
    try:
        system = ctypes.CDLL(None)
        token, level = ctypes.c_int(), ctypes.c_uint64()
        if system.notify_register_check(b"com.apple.system.thermalpressurelevel", ctypes.byref(token)) != 0:
            return 0
        failed = system.notify_get_state(token, ctypes.byref(level))
        system.notify_cancel(token)
        return 0 if failed else level.value
    except (OSError, AttributeError):
        return 0


class Gauge:
    """How busy the machine was during the last seconds, in percent. A thread keeps it up to date."""

    def __init__(self) -> None:
        self.busy = 0.0
        self.heat = heat()
        self._last = _ticks()

    def update(self) -> None:
        now = _ticks()
        if now and self._last and now[1] > self._last[1]:
            sample = 100.0 * (1 - (now[0] - self._last[0]) / (now[1] - self._last[1]))
            self.busy += 0.5 * (min(max(sample, 0.0), 100.0) - self.busy)
        self._last = now
        self.heat = heat()


def must_wait(busy: float, level: int, first: bool, limit: float) -> bool:
    """The rule. ``first`` is the one process that goes on while the machine is busy or warm."""
    return level >= 2 or (not first and (level == 1 or busy > limit))


# --------------------------------------------------------------------------- #
# Locks that all checkouts share
# --------------------------------------------------------------------------- #


def _lock_file(name: str) -> Path:
    user = os.getuid() if hasattr(os, "getuid") else "user"
    folder = Path(tempfile.gettempdir()) / f"kata-test-limits-{user}"
    folder.mkdir(mode=0o700, exist_ok=True)
    return folder / name


def try_lock(name: str) -> bool:
    """Take the lock until this process ends in any way. False when another process has it."""
    handle = os.open(_lock_file(name), os.O_RDWR | os.O_CREAT, 0o600)  # children do not inherit it
    try:
        if fcntl:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        else:
            msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)
    except OSError:
        os.close(handle)
        return False
    _held.append(handle)
    return True


# --------------------------------------------------------------------------- #
# What conftest.py calls
# --------------------------------------------------------------------------- #


class Limits:
    def __init__(self) -> None:
        self.gauge = Gauge()
        self.limit = float(os.environ.get("KATA_TEST_BUSY") or BUSY)
        self.first = False
        self._test = "the start"
        self._began = time.monotonic()
        self._parent = os.getppid()
        self._screen = os.dup(2)  # pytest keeps to itself what is written to 2 during a test
        threading.Thread(target=self._watch, daemon=True).start()

    def before_test(self, name: str = "a test") -> None:
        """Wait while the machine is busy or warm. Then the time of this test begins."""
        while True:
            self.first = self.first or try_lock("first")
            if not must_wait(self.gauge.busy, self.gauge.heat, self.first, self.limit):
                self._began, self._test = time.monotonic(), name
                return
            time.sleep(random.uniform(0.3, 1.5))  # not all at the same moment
            self._began = time.monotonic()

    def _watch(self) -> None:
        while True:
            time.sleep(1)
            self.gauge.update()
            if os.name != "nt" and os.getppid() != self._parent:
                why = "the program that started it is gone"
                break
            if time.monotonic() - self._began > TIMEOUT:
                why = f"{self._test} worked longer than {TIMEOUT} seconds"
                break
        os.write(self._screen, f"\nkata tests: process {os.getpid()} stops itself, because {why}\n".encode())
        stop_children(os.getpid())
        os._exit(EXIT_STOPPED)


def apply() -> Limits | None:
    """Start keeping the limits. None in a pytest that a test started: its test has waited already."""
    if os.environ.get(_INSIDE):
        return None
    os.environ[_INSIDE] = "1"
    if hasattr(os, "nice"):
        os.nice(max(0, NICE - os.nice(0)))
    return Limits()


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


if __name__ == "__main__":
    before = _ticks()
    time.sleep(3)
    after = _ticks()
    known = before and after and after[1] > before[1]
    print(f"busy {100 * (1 - (after[0] - before[0]) / (after[1] - before[1])):.0f}%" if known else "load unknown", f"heat {heat()}")
