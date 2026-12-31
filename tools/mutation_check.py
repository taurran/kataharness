"""Non-vacuity (mutation) proof utilities for KataHarness TDD loop.

These are pure functions; no I/O beyond the subprocess helper.
Run from the ``tools/`` directory so pytest's pythonpath resolves them.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import warnings


def mutation_verdict(baseline_passed: bool, mutated_passed: bool, mutant_parses: bool | None = None) -> dict:
    """Return a verdict dict describing whether a test provides non-vacuous proof.

    A test is *non-vacuous* (it actually bites) if and only if:
    - it passed on the un-mutated source (``baseline_passed`` is True), AND
    - it failed on the mutated source (``mutated_passed`` is False), AND
    - the mutated file is not known to have a syntax error (``mutant_parses`` is not False). Any test
      goes red on a file that cannot be read, so that says nothing about the line.

    Args:
        baseline_passed: True if the test passed before mutation was applied.
        mutated_passed:  True if the test still passed after mutation was applied.
        mutant_parses:   Whether the mutated file still parses; None if that is not known (:func:`parses`).

    Returns:
        A dict with two boolean keys:
        ``testWentRed`` — True iff the test newly failed after mutation.
        ``nonVacuous``  — True iff the test went red and the mutant parses, as far as is known (proof of bite).
    """
    went_red = baseline_passed and not mutated_passed
    return {"testWentRed": went_red, "nonVacuous": went_red and mutant_parses is not False}


def apply_line_removal(source: str, target_line: str) -> str:
    """Return *source* with the first exact occurrence of *target_line* removed.

    The match is line-content exact: ``target_line`` is compared against each
    line with its newline stripped.  The line (including its trailing newline, if
    any) is removed.  Only the *first* matching line is removed.

    Args:
        source:      The full text of the file to mutate (in-memory; not written).
        target_line: The exact content of the line to remove (no newline needed).

    Returns:
        The mutated source string with the matching line excised.

    Raises:
        ValueError: If ``target_line`` is not found in ``source``.
    """
    before, _line, after = _cut(source, target_line)
    return before + after


def _cut(source: str, target_line: str) -> tuple[str, str, str]:
    """*source* before the first exact *target_line*, that line with its ending, and what follows."""
    lines = source.splitlines(keepends=True)
    for idx, line in enumerate(lines):
        if line.rstrip("\n").rstrip("\r") == target_line:
            return "".join(lines[:idx]), line, "".join(lines[idx + 1:])
    raise ValueError(f"Line not found in source: {target_line!r}")


#: Endings that the TypeScript grammars read, with the ending to give to ``ts_parse``. TSX covers JavaScript.
_TYPESCRIPT = {".ts": ".ts", ".mts": ".mts", ".cts": ".cts", ".tsx": ".tsx",
               ".js": ".tsx", ".jsx": ".tsx", ".mjs": ".tsx", ".cjs": ".tsx"}


# What Python has to say about the style of a project's file is no news about the proof.
warnings.filterwarnings("ignore", category=SyntaxWarning, module="<mutant>")


def parses(source: str, suffix: str) -> bool | None:
    """Whether *source* is free of syntax errors. None when Kata cannot tell, as for a language it has no parser for.

    Nothing is run. Python is read by the Python that runs Kata, TypeScript and JavaScript by ``ts_parse``. Names and
    types are not checked: a missing import or a type error still parses.
    """
    suffix = suffix.lower()
    if suffix in (".py", ".pyi"):
        try:
            compile(source.encode("utf-8"), "<mutant>", "exec", dont_inherit=True)
        except (SyntaxError, ValueError):
            return False
        except (RecursionError, MemoryError):
            return None
        return True
    if suffix in _TYPESCRIPT:
        try:
            import ts_parse  # noqa: PLC0415 — needs the grammar packages of Kata's own environment
        except ImportError:
            return None
        try:
            ts_parse.parse(source.encode("utf-8"), _TYPESCRIPT[suffix])
        except ts_parse.ParserMissing:
            return None
        except ts_parse.ParseFailed:
            return False
        return True
    return None


#: The indent of a Python line and, for the head of a block that a condition guards, its keyword.
_HEAD = re.compile(r"(\s*)(?:(if|elif|while)\b)?")


def plant(source: str, target_line: str, suffix: str) -> tuple[str, dict]:
    """Take the first exact *target_line* out of *source*. Returns the mutated text and the facts about it.

    Some Python lines cannot go without a syntax error. Where that parses, another line takes their place, so that the
    test can go red for what the line does: ``pass`` for the only line of a block, and ``if False:`` for the head of an
    ``if``, so that what it guards never happens (the same for ``elif`` and ``while``).

    Facts: ``lineNumber`` (from 1), ``mutantParses`` (:func:`parses`; also None when the unchanged file does not parse
    here, as with syntax that Kata's Python does not know), and ``replacedBy`` only when a line was put in.

    Raises:
        ValueError: If ``target_line`` is not found in ``source``.
    """
    before, line, after = _cut(source, target_line)
    mutated, facts = before + after, {"lineNumber": before.count("\n") + 1, "mutantParses": None}
    if parses(source, suffix):
        facts["mutantParses"] = parses(mutated, suffix)
        if facts["mutantParses"] is False and suffix.lower() in (".py", ".pyi"):
            indent, head = _HEAD.match(target_line).groups()
            for other in (f"{indent}pass", *([f"{indent}{head} False:"] if head else [])):
                instead = f"{before}{other}{line[len(target_line):]}{after}"
                if parses(instead, suffix):
                    return instead, {**facts, "mutantParses": True, "replacedBy": other}
    return mutated, facts


def run_named_test(
    test_path: str,
    test_name: str,
    *,
    cwd: str | None = None,
    timeout: float = 600.0,
) -> bool:
    """Run a single named pytest test via ``uv run pytest`` and return True if it passed.

    When ``KATA_CHECK_PYTHON`` is set, ``<that Python> -m pytest`` runs it instead.

    This is a thin shell around subprocess — not required by the test suite but
    provided for orchestrator use when automating the mutation-proof loop.

    FIX A1 — cwd parameter: when *cwd* is provided, pytest runs from that working
    directory AND *cwd* is prepended to ``PYTHONPATH`` so that a simple
    ``from src import X`` in the control's tests resolves correctly.
    BC: *cwd=None* is the default and preserves exactly the previous behavior
    (no cwd, no PYTHONPATH mutation, env unchanged).

    NOTE: Full per-control dependency-env isolation (a control with its own
    3rd-party deps) is a D5/real-fixture concern.  v1 only needs simple-import
    controls (flat ``src/`` package) to resolve via PYTHONPATH.

    Args:
        test_path: Path to the test file (absolute, or relative to *cwd*).
        test_name: The test function name (no ``::`` prefix).
        cwd:       Optional working directory for pytest subprocess.  When set,
                   *cwd* is also prepended to ``PYTHONPATH`` so imports from the
                   clone root resolve.  Default None = current working directory
                   (BC, unchanged behavior).
        timeout:   Wall-clock bound in seconds for the pytest subprocess
                   (default 600).  On ``subprocess.TimeoutExpired`` this returns
                   **False** — a timeout is a FAILURE-shaped verdict, never a
                   hang and never an exception surfacing as success (D136: no
                   silent-permissive default; the gate goes red).

    Returns:
        True if pytest exits 0 (test passed), False otherwise (including timeout).
    """
    # DET-09 (surgical — adval R1): this is the SCORING path (benchmark dual-gate),
    # so it must not DEFLATE a target's numbers. Strip PYTEST_ADDOPTS (env-injected
    # order/early-exit nondeterminism) but KEEP plugin autoload — blanket-disabling it
    # makes a target's pytest-asyncio/mock/django tests FAIL under the gate when they
    # PASS normally (a gold F2P scored unresolved). We block only the one nondeterminism
    # plugin by argv (`-p no:randomly`, a harmless no-op when it isn't installed).
    # cwd's PYTHONPATH prepend composes on top. (DETERMINISM-DOCTRINE law 8.)
    run_env: dict = os.environ.copy()
    run_env.pop("PYTEST_ADDOPTS", None)
    if cwd is not None:
        existing_pp = run_env.get("PYTHONPATH", "")
        run_env["PYTHONPATH"] = cwd + (os.pathsep + existing_pp if existing_pp else "")

    # A prepared check names the Python of the project's environment (codex-host-parity L29).
    check_python = os.environ.get("KATA_CHECK_PYTHON")
    pytest_cmd = [check_python, "-m", "pytest"] if check_python else ["uv", "run", "pytest"]
    try:
        result = subprocess.run(
            [*pytest_cmd, "-p", "no:randomly", f"{test_path}::{test_name}", "-q"],
            capture_output=True,
            cwd=cwd,
            env=run_env,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        print(
            f"[kata] gate runner timeout after {timeout}s: {test_path}::{test_name}",
            file=sys.stderr,
        )
        return False
    return result.returncode == 0
