"""gate_emit.py — thin orchestrator that turns the three KataHarness pure libraries
(run_result, footprint, mutation_check) into an actually-produced artifact set.

COMPOSES; never reimplements the underlying libraries.

Public API
----------
emit_gate_artifacts(...)  -> dict   — writes RESULT.json, footprint.json, mutation.json (opt.)
                                      and returns a summary dict.

CLI
---
python -m gate_emit --gate-name N --command C --footprint A B C \\
                    --baseline SHA --result SHA [--out .kata] [--runners kata.config]

Declared test runners (L43)
---------------------------
``--runners`` runs every entry of ``testRunners`` in the given ``kata.config`` and takes the
counts from their results. Vitest and Jest write a JSON report to
``<root>/.kata/reports/<id>.json``; pytest is read from its printed summary, as before.
``--command`` may then be left out. If it is given, it runs too and must also pass.
Without runners the artifacts are the same bytes as before.

Security note (from PLAN threat model): the ``command`` argument is operator-supplied
and runs via run_result.run_gate (shell=True).  Attacker-reachable only through the
operator/orchestrator — same trust level as the existing gate invocation; no new
external surface introduced.  Declared runners are operator settings too.  They start
without ``shell=True`` and with a timeout: a list as it is, a text through ``/bin/sh -c``.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

import footprint as _footprint
import kata_config
import report_readers
import run_result
from fs_atomic import atomic_write_text

# ---------------------------------------------------------------------------
# Declared test runners (L43)
# ---------------------------------------------------------------------------

#: Seconds each start of a runner may take. A timeout is a failure.
RUNNER_TIMEOUT_S = 1800.0

_COUNTS = ("passed", "failed", "skipped")


def _argv(command: list[str] | str) -> list[str] | str:
    """What to start for *command*: a list as it is, a text through the system's shell program."""
    if isinstance(command, str):
        if os.name == "nt":
            return f'{os.environ.get("ComSpec", "cmd.exe")} /d /s /c "{command}"'
        return ["/bin/sh", "-c", command]
    # Windows does not find "npx.cmd" by the name "npx". Elsewhere this changes nothing.
    return [shutil.which(command[0]) or command[0], *command[1:]]


def _as_text(command: list[str] | str) -> str:
    return command if isinstance(command, str) else shlex.join(command)


def _start(command: list[str] | str, cwd: Path) -> tuple[str, int, bool]:
    """Run *command* in *cwd*. Returns (output, exit code, timed out).

    The output goes to a file, not to a pipe: a program left over after a timeout could
    keep a pipe open and block Kata. On a timeout the whole process group is stopped (on
    Windows only the started program). A program that cannot start gives exit code 127.
    """
    with tempfile.TemporaryFile() as log:
        try:
            proc = subprocess.Popen(
                _argv(command), cwd=cwd, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        except (OSError, ValueError) as exc:
            return f"[kata] could not start: {exc}\n", 127, False
        timed_out = False
        try:
            code = proc.wait(timeout=RUNNER_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            timed_out = True
            if os.name == "nt":
                proc.kill()
            else:
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            code = 124
        log.seek(0)
        return log.read().decode("utf-8", errors="replace"), code, timed_out


def _run_runner(runner: dict, root: Path) -> tuple[dict, str]:
    """Run one declared runner. Returns (its entry for ``RESULT.json``, its output).

    ``reasons`` is empty exactly when the runner passed. Counts are ``None`` when they are
    unknown: always for ``other``, for pytest without a summary line, and for a report that
    does not count.
    """
    kind, cwd = runner["kind"], root / (runner.get("cwd") or ".")
    entry = {"id": runner["id"], "kind": kind, "report": None, **dict.fromkeys(_COUNTS), "reasons": []}

    if kind in ("vitest", "jest"):
        path = root / ".kata" / "reports" / f"{runner['id']}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        [call] = report_readers.invocations(runner, path)
        path.unlink(missing_ok=True)
        output, code, timed_out = _start(call.argv, cwd)
        entry["report"] = str(path)
        try:
            report = report_readers.collect(runner, [call], [code], root)
            entry |= {name: report[name] for name in _COUNTS}
        except report_readers.ReportError as exc:
            entry["reasons"].append(str(exc))
    else:
        output, code, timed_out = _start(runner["command"], cwd)
        if kind == "pytest" and run_result._PYTEST_COUNT_RE.search(output):
            entry |= run_result._parse_pytest_counts(output)
            if code == 0 and entry["failed"]:
                entry["reasons"].append(f"exit code 0, but pytest printed {entry['failed']} failed")

    entry["exitCode"], entry["timedOut"] = code, timed_out
    if timed_out:
        entry["reasons"].insert(0, f"stopped after {RUNNER_TIMEOUT_S:g} seconds")
    elif code:
        entry["reasons"].insert(0, f"exit code {code}")
    return entry, output


# ---------------------------------------------------------------------------
# Public function
# ---------------------------------------------------------------------------


def emit_gate_artifacts(
    gate_name: str,
    command: str,
    footprint: list[str],
    baseline_sha: str,
    result_sha: str,
    out_dir: str | Path,
    *,
    mutation_records: list[dict] | None = None,
    runner: Callable[[str], tuple] | None = None,
    utc: str | None = None,
    runners: list[dict] | None = None,
    root: str | Path | None = None,
) -> dict:
    """Compose run_result / footprint / mutation_check into the gate artifact set.

    All three artifacts are written atomically (D159, same-dir tmp + ``os.replace``):
    the evaluator and the benchmark scorer read this directory while a gate may still
    be emitting into it, so a truncate-then-write would leave a window in which a
    concurrent reader sees a partial file.  Output bytes are unchanged.

    Parameters
    ----------
    gate_name:
        Human-readable name of the gate (e.g. ``"smoke"``).
    command:
        Shell command to run (passed verbatim to the runner).
    footprint:
        Declared file/directory paths that this gate is allowed to touch.
    baseline_sha:
        Git SHA of the baseline commit (the tip *before* the work).
    result_sha:
        Git SHA of the integration HEAD being evaluated.
    out_dir:
        Directory to write artifacts into.  Created (including parents) if absent.
    mutation_records:
        Optional list of ``{testWentRed, nonVacuous}`` dicts produced by
        ``mutation_check.mutation_verdict``.  Pass ``None`` (default) to skip
        writing ``mutation.json``.  An empty list is valid — ``allNonVacuous``
        is ``True`` (vacuous truth: no counter-evidence; documented choice).
    runner:
        Callable ``(command: str) -> (output: str, exit_code: int)``.
        Defaults to ``run_result.run_gate`` so callers need not import it.
        Injectable so tests are pure (no real subprocess).
    utc:
        ISO-8601 UTC timestamp string.  ``None`` (default) → current wall time.
        Injectable for deterministic tests.
    runners:
        The checked ``testRunners`` of ``kata.config``
        (:func:`kata_config.validate_test_runners`).  Each one runs and is judged on its
        own; the counts are the sum of the known ones.  ``command`` runs before them, or
        not at all when it is empty; the counts it prints are then not used.  With
        ``None`` or an empty list nothing changes.
    root:
        The project root for ``cwd`` and the reports.  Default: the current folder.

    Returns
    -------
    dict with keys:
        ``resultPath``      — absolute path to ``RESULT.json``
        ``footprintPath``   — absolute path to ``footprint.json``
        ``mutationPath``    — absolute path to ``mutation.json``, or ``None``
        ``withinFootprint`` — bool: every changed file was inside the footprint
        ``passed``          — int: test-case passed count
        ``failed``          — int: test-case failed count
        ``skipped``         — int: test-case skipped count
        ``parsedCounts``    — bool: True if a pytest summary line was matched;
                              False means counts are unavailable (not a clean 0/0)
        ``exitCode``        — int: process exit code from the gate command.  With
                              runners: that of the first failure, or 1 when that
                              runner ended with 0 but its report does not count
        ``runners``         — only with runners: one entry each, as in ``RESULT.json``
    """
    if runner is None:
        runner = run_result.run_gate

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # 1. Run the gate and write RESULT.json
    # ------------------------------------------------------------------
    entries: list[dict] = []
    if runners:
        output, exit_code = runner(command) if command else ("", 0)
        project = Path(root if root is not None else ".").resolve()
        for declared in runners:
            entry, printed = _run_runner(declared, project)
            entries.append(entry)
            output += printed
        for entry in entries:
            if entry["reasons"]:
                output += f"\n[kata] runner {entry['id']} failed: {'; '.join(entry['reasons'])}"
                exit_code = exit_code or entry["exitCode"] or 1
        command = command or " && ".join(_as_text(declared["command"]) for declared in runners)
    else:
        output, exit_code = runner(command)

    result = run_result.build_result(
        gate_name=gate_name,
        command=command,
        output=output,
        exit_code=exit_code,
        baseline_sha=baseline_sha,
        result_sha=result_sha,
        utc=utc,
    )
    # Q-10: distinguish "0 passed / 0 failed" that was actually parsed from a
    # pytest summary line from non-pytest gate output where NO count line matched.
    # In the latter case build_result defaults every count to 0 — a success-shaped
    # 0/0 that is NOT truth.  Surface parsedCounts=false so a consumer knows the
    # counts are unavailable rather than reading a fabricated clean result (D136).
    result["parsedCounts"] = bool(run_result._PYTEST_COUNT_RE.search(output))
    if entries:
        known = [entry for entry in entries if entry["passed"] is not None]
        result |= {name: sum(entry[name] for entry in known) for name in _COUNTS}
        result["parsedCounts"] = bool(known)
        result["runners"] = entries
    result_path = out / "RESULT.json"
    run_result.write_result(result, result_path)

    # ------------------------------------------------------------------
    # 2. Compute and write footprint.json
    # ------------------------------------------------------------------
    changed = _footprint.changed_since(baseline_sha)
    diffstat = _footprint.diff_stat(baseline_sha)
    man = _footprint.manifest(changed, footprint, diffstat)

    footprint_path = out / "footprint.json"
    atomic_write_text(footprint_path, json.dumps(man, indent=2), encoding="utf-8")

    # ------------------------------------------------------------------
    # 3. Write mutation.json if mutation_records were supplied
    # ------------------------------------------------------------------
    mutation_path: Path | None = None
    if mutation_records is not None:
        mutation_payload = {
            "records": mutation_records,
            # Vacuous-truth choice: an empty list has no counter-evidence → True.
            # Rationale: "no mutations ran" is not evidence of vacuity; treat as clean.
            "allNonVacuous": all(r["nonVacuous"] for r in mutation_records),
        }
        mutation_path = out / "mutation.json"
        atomic_write_text(
            mutation_path, json.dumps(mutation_payload, indent=2), encoding="utf-8"
        )

    # ------------------------------------------------------------------
    # 4. Return summary dict
    # ------------------------------------------------------------------
    return {
        "resultPath": str(result_path.resolve()),
        "footprintPath": str(footprint_path.resolve()),
        "mutationPath": str(mutation_path.resolve()) if mutation_path is not None else None,
        "withinFootprint": man["withinFootprint"],
        "passed": result["passed"],
        "failed": result["failed"],
        "skipped": result["skipped"],
        "parsedCounts": result["parsedCounts"],
        "exitCode": result["exitCode"],
        **({"runners": entries} if entries else {}),
    }


# ---------------------------------------------------------------------------
# CLI entry-point
# ---------------------------------------------------------------------------

def _safe_path(raw: str) -> Path:
    """Reject path-traversal (CWE-23) in an operator-supplied CLI path, then resolve.

    Blocks any ``..`` segment — the traversal-escape primitive — so a crafted
    argument cannot climb out of the intended tree, while still allowing the
    absolute and nested-relative paths the maintainer legitimately targets.
    Sanitizes the tainted CLI input at the boundary before any filesystem sink.
    """
    p = Path(raw)
    if any(part == ".." for part in p.parts):
        raise ValueError(f"gate_emit: refusing path with '..' traversal: {raw!r}")
    return p.resolve()


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="gate_emit",
        description=(
            "Emit KataHarness gate artifacts (RESULT.json, footprint.json, "
            "mutation.json) by composing run_result / footprint / mutation_check."
        ),
    )
    p.add_argument("--gate-name", required=True, metavar="NAME",
                   help="Human-readable name of the gate (e.g. 'smoke')")
    p.add_argument("--command", metavar="CMD",
                   help="Shell command to run as the gate (required unless --runners declares runners)")
    p.add_argument("--footprint", required=True, nargs="+", metavar="PATH",
                   help="Declared footprint paths / directory prefixes")
    p.add_argument("--baseline", required=True, metavar="SHA",
                   dest="baseline_sha",
                   help="Git SHA of the baseline commit")
    p.add_argument("--result", required=True, metavar="SHA",
                   dest="result_sha",
                   help="Git SHA of the integration HEAD under evaluation")
    p.add_argument("--out", default=".kata", metavar="DIR",
                   help="Output directory for artifacts (default: .kata)")
    p.add_argument("--runners", metavar="KATA_CONFIG",
                   help="kata.config whose testRunners are run in the current folder")
    return p


def _load_runners(raw: str) -> list[dict]:
    """The checked ``testRunners`` of the ``kata.config`` at *raw*. Raises on any bad value."""
    config = json.loads(_safe_path(raw).read_text(encoding="utf-8"))
    if not isinstance(config, dict):
        raise ValueError("kata.config must be a JSON object")
    return kata_config.validate_test_runners(config)


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    runners = _load_runners(args.runners) if args.runners is not None else []
    if args.command is None and not runners:
        parser.error("--command is required unless --runners names a kata.config with testRunners")
    summary = emit_gate_artifacts(
        gate_name=args.gate_name,
        command=args.command or "",
        footprint=args.footprint,
        baseline_sha=args.baseline_sha,
        result_sha=args.result_sha,
        out_dir=_safe_path(args.out),
        runners=runners,
    )
    print(json.dumps(summary, indent=2))
    # Q-10: fail closed (D136).  A nonzero gate exit OR an out-of-footprint change
    # is a gate FAILURE — the CLI must exit nonzero so a caller/CI never reads the
    # printed summary as success while the underlying gate was red.
    return 1 if summary["exitCode"] != 0 or not summary["withinFootprint"] else 0


if __name__ == "__main__":
    sys.exit(main())
