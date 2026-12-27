"""Run Kata's whole test suite in parallel parts. ``kata_limits`` makes them wait while the machine is busy.

Usage, from ``tools/``: ``python tests/run_all.py [--parts N] [--timeout SECONDS] [test file ...]``

Only one such run goes on at a time on this machine, also from other worktrees; a second one waits. When it is
interrupted or takes too long, it stops everything it started. It exits 0 only when every collected test is accounted for.
"""
from __future__ import annotations

import argparse
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

import kata_limits

TOOLS = Path(__file__).resolve().parents[1]
_RESULT = re.compile(r"(\d+) (passed|failed|skipped|error)")


def parts_of(counts: dict[str, int], number: int) -> list[list[str]]:
    """The test files in ``number`` groups of about the same size."""
    groups: list[tuple[int, list[str]]] = [(0, []) for _ in range(number)]
    for file in sorted(counts, key=lambda name: (-os.path.getsize(TOOLS / name), name)):
        place = min(range(number), key=lambda index: groups[index][0])
        size, files = groups[place]
        groups[place] = (size + os.path.getsize(TOOLS / file), [*files, file])
    return [files for _, files in groups if files]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--parts", type=int, default=max(2, (os.cpu_count() or 2) // 3))
    parser.add_argument("--timeout", type=int, default=2 * kata_limits.TIMEOUT)
    parser.add_argument("files", nargs="*")
    args = parser.parse_args()

    signals = [getattr(signal, name) for name in ("SIGINT", "SIGTERM", "SIGHUP") if hasattr(signal, name)]

    def stop(number: int, _frame: object) -> None:
        for each in signals:
            signal.signal(each, signal.SIG_IGN)  # a second one must not interrupt the cleanup
        kata_limits.stop_children(os.getpid())
        print(f"stopped by signal {number}", flush=True)
        sys.exit(128 + number)  # raised in ``main``, so that the temporary folder is removed too

    for each in signals:
        signal.signal(each, stop)

    if not kata_limits.try_lock("full-run"):
        print("waiting for the full test run of another session", flush=True)
        while not kata_limits.try_lock("full-run"):
            time.sleep(1)
    began = time.monotonic()
    # Some tests start "python" by name and need this environment's, as "uv run" gives it.
    os.environ["PATH"] = os.path.dirname(sys.executable) + os.pathsep + os.environ.get("PATH", "")
    pytest = [sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    listing = subprocess.run([*pytest, "--collect-only", *args.files], cwd=TOOLS, capture_output=True, text=True)
    counts = Counter(line.split("::")[0] for line in listing.stdout.splitlines() if "::" in line)
    if listing.returncode != 0:
        print(listing.stdout[-3000:], listing.stderr[-3000:])
        return 1
    total, bad = Counter(), False
    with tempfile.TemporaryDirectory(prefix="kata-run-all-") as scratch:
        running = []
        for index, files in enumerate(parts_of(counts, args.parts)):
            log = Path(scratch, f"{index}.log")
            with open(log, "w") as out:
                argv = [*pytest, f"--basetemp={scratch}/{index}", *files]
                running.append((subprocess.Popen(argv, cwd=TOOLS, stdout=out, stderr=subprocess.STDOUT), log))
        for process, log in running:
            try:
                code = process.wait(max(0.1, args.timeout - (time.monotonic() - began)))
            except subprocess.TimeoutExpired:
                kata_limits.stop_children(os.getpid())
                print(f"stopped after {args.timeout} seconds")
                return kata_limits.EXIT_STOPPED
            text = log.read_text(errors="replace")
            last = text.strip().splitlines()[-1] if text.strip() else ""
            total.update({word: int(number) for number, word in _RESULT.findall(last)})
            if code != 0:
                bad = True
                print(text[-6000:])
    print(f"{dict(total)}, {sum(total.values())} of {sum(counts.values())} collected, {time.monotonic() - began:.0f}s")
    return int(bad or sum(total.values()) != sum(counts.values()))


if __name__ == "__main__":
    sys.exit(main())
