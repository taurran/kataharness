"""report_readers.py: declared test runners, how to call them, and what their reports say (L43).

Kata reads test results from JSON reports, not from printed text. Vitest and Jest write
their own report. For pytest the small plugin in ``pytest_plugin/`` writes one. Every
report becomes the same shape::

    {"tests": {id: "passed" | "failed" | "skipped"}, "passed": n, "failed": n, "skipped": n}

A Vitest or Jest id is ``<path>::`` plus the group titles and the test title joined with
`` > ``. The path is relative to the project root, with forward slashes. A pytest id is
the node id. Tests of one file with the same full name share an id: that id is ``failed``
when any of them failed. The counts still count every test, as the runner does.

This module starts no process and changes no file. The caller deletes ``Call.report``,
makes its folder, runs the call and hands over the exit code.

Public surface
--------------
invocations(runner, report_path, skips) -> list[Call]    the calls that run one declared runner
collect(runner, calls, exits, root, skips) -> dict       reads those calls and applies every rule
read(kind, path, root) -> dict                           one report
merge(reports) -> dict                                   several reports as one
skip_pattern(names) -> str                               the ``-t`` pattern that leaves out these tests
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

PASSED, FAILED, SKIPPED = "passed", "failed", "skipped"

#: When tests share an id, the later word in this order wins.
_WEIGHT = {SKIPPED: 0, PASSED: 1, FAILED: 2}

#: How Vitest and Jest call the three results. Any other word makes the report malformed.
_JS_STATUS = {
    "passed": PASSED,
    "failed": FAILED,
    "skipped": SKIPPED,
    "pending": SKIPPED,
    "todo": SKIPPED,
    "disabled": SKIPPED,
}

_REGEX_CHARS = frozenset("\\^$.*+?()[]{}|/")
_GLOB_CHARS = frozenset("\\*?()[]{}")


class ReportError(Exception):
    """A report that cannot count as a result. The check fails."""


@dataclass(frozen=True)
class Call:
    """One start of a runner.

    ``file`` is set when the call exists for one test file only: other files in its report
    are ignored. ``may_be_empty`` is set for the call that runs everything except the files
    with skipped tests, because nothing may be left for it.
    """

    argv: list[str] | str
    env: dict[str, str]
    report: Path
    file: str | None = None
    may_be_empty: bool = False


# ---------------------------------------------------------------------------
# Calling a runner
# ---------------------------------------------------------------------------


def _escape(text: str, chars: frozenset[str]) -> str:
    return "".join("\\" + c if c in chars else c for c in text)


def skip_pattern(names: Iterable[str]) -> str:
    """The ``-t`` pattern that runs every test except *names*, the ids after ``::``.

    Vitest 5 matches names joined with `` > ``. Older Vitest and Jest join with a space.
    The pattern accepts both. Python's ``re.escape`` also escapes spaces, so it is not used.
    """
    parts = [_escape(name, _REGEX_CHARS).replace(" > ", "(?: > | )") for name in names]
    if not parts:
        raise ValueError("skip_pattern needs at least one name")
    return f"^(?! ?(?:{'|'.join(parts)})$)"


def _project_root(report_path: Path) -> Path:
    """The project root, from ``<root>/.kata/reports/<id>.json``. No other place is allowed."""
    folder = report_path.parent
    if not report_path.is_absolute() or (folder.parent.name, folder.name) != (".kata", "reports"):
        raise ValueError(f"a report belongs in <root>/.kata/reports/, not {report_path}")
    return folder.parent.parent


def _skips_by_file(runner: dict, root: Path, skips: Iterable[str]) -> dict[str, list[str]]:
    """The skipped names of each test file that this Vitest or Jest runner can hold.

    Left out: files that no longer exist, files outside the runner's folder, and Python
    files. If a dropped id does run after all, :func:`collect` fails.
    """
    cwd = Path(runner.get("cwd") or ".")
    files: dict[str, list[str]] = {}
    for test_id in sorted(set(skips)):
        rel, _, name = test_id.partition("::")
        if name and not rel.endswith(".py") and Path(rel).is_relative_to(cwd) and (root / rel).is_file():
            files.setdefault(rel, []).append(name)
    return files


def invocations(runner: dict, report_path: Path, skips: Iterable[str] = ()) -> list[Call]:
    """The calls that run *runner* (one entry of ``testRunners``) without the tests in *skips*.

    *skips* holds ids of this runner's own tests. The command itself is never changed, only
    extended. For ``other`` there is no report and nothing can be left out.
    """
    root = _project_root(report_path)
    kind, command = runner["kind"], runner["command"]
    if kind == "other":
        return [Call(command, {}, report_path)]
    if kind == "pytest":
        env = {
            "PYTEST_ADDOPTS": "-p kata_pytest_report",
            "KATA_PYTEST_REPORT": str(report_path),
            "KATA_PYTEST_SKIP": json.dumps(sorted(set(skips))),
        }
        return [Call(command, env, report_path)]
    if kind not in ("vitest", "jest"):
        raise ValueError(f"unknown runner kind {kind!r}")

    vitest = kind == "vitest"

    def call(options: list[str], report: Path, **extra) -> Call:
        # The report options come last, so that no list option before them takes a value too many.
        output = ["--reporter=json" if vitest else "--json", f"--outputFile={report}"]
        return Call([*command, *options, *output], {}, report, **extra)

    files = _skips_by_file(runner, root, skips)
    if not files:
        return [call([], report_path)]

    # Absolute names: a relative one would be read from the runner's folder, and could match
    # a file of the same name elsewhere. Links are resolved because the runners do that too.
    paths = {rel: (root / rel).resolve().as_posix() for rel in files}
    if vitest:
        leave_out = [part for path in paths.values() for part in ("--exclude", _escape(path, _GLOB_CHARS))]
    else:
        # This option replaces the default of Jest, so the default is named again.
        leave_out = ["--testPathIgnorePatterns=/node_modules/"]
        leave_out += [f"--testPathIgnorePatterns=^{_escape(path, _REGEX_CHARS)}$" for path in paths.values()]
    calls = [call([*leave_out, "--passWithNoTests"], report_path, may_be_empty=True)]
    for number, (rel, names) in enumerate(files.items(), start=1):
        # "~" cannot occur in a runner id, so this is never the report of another runner.
        report = report_path.with_name(f"{report_path.stem}~{number}.json")
        select = [paths[rel]] if vitest else ["--runTestsByPath", paths[rel]]
        calls.append(call([*select, "-t", skip_pattern(names)], report, file=rel))
    return calls


# ---------------------------------------------------------------------------
# Reading reports
# ---------------------------------------------------------------------------


def _relative(name: str, root: Path) -> str:
    """*name* from a report as a path below *root*, with forward slashes."""
    path = Path(name)
    for base in (root, root.resolve()):
        if path.is_relative_to(base):
            return path.relative_to(base).as_posix()
    raise ReportError(f"the report names a file outside the project: {path.name}")


def _js_results(data: dict, root: Path) -> list[tuple[str, str]]:
    """Every test of a Vitest or Jest report as (id, status)."""
    results: list[tuple[str, str]] = []
    broken: list[str] = []
    for suite in data["testResults"]:
        rel = _relative(suite["name"], root)
        found = []
        for test in suite["assertionResults"]:
            name = " > ".join([*test["ancestorTitles"], test["title"]])
            found.append((f"{rel}::{name}", _JS_STATUS[test["status"]]))
        if suite["status"] == "failed" and not any(status == FAILED for _, status in found):
            broken.append(rel)
        results += found
    if broken:
        raise ReportError(f"failed outside any test, for example while loading: {', '.join(sorted(broken))}")
    return results


def _pytest_results(data: dict) -> list[tuple[str, str]]:
    """Every test of a report of ``kata_pytest_report`` as (id, status)."""
    if data["errors"]:
        raise ReportError(f"pytest could not collect: {', '.join(data['errors'])}")
    results = list(data["tests"].items())
    if any(status not in _WEIGHT for _, status in results):
        raise ValueError("unknown status")
    return results


def _report(results: Sequence[tuple[str, str]]) -> dict:
    report = {"tests": {}, PASSED: 0, FAILED: 0, SKIPPED: 0}
    for test_id, status in results:
        report[status] += 1
        _add(report["tests"], test_id, status)
    return report


def _add(tests: dict[str, str], test_id: str, status: str) -> None:
    tests[test_id] = max(tests.get(test_id, SKIPPED), status, key=_WEIGHT.__getitem__)


def read(
    kind: str,
    path: Path,
    root: Path,
    *,
    exit: int | None = None,
    file: str | None = None,
    may_be_empty: bool = False,
) -> dict:
    """Read one report. Raises :class:`ReportError` when it cannot count as a result.

    With *exit*, the exit code of the runner, a report that disagrees with it is refused.
    With *file*, only the tests of that file are returned. The exit code belongs to the
    whole report, so it is compared before that.
    """
    path, root = Path(path), Path(root)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ReportError(f"the runner wrote no report ({path.name})") from None
    except (OSError, ValueError, RecursionError) as exc:
        raise ReportError(f"the report {path.name} is not readable JSON: {exc}") from None
    try:
        results = _pytest_results(data) if kind == "pytest" else _js_results(data, root)
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise ReportError(f"the report {path.name} is malformed: {type(exc).__name__} {exc}") from None

    if not results and not may_be_empty:
        raise ReportError(f"the report {path.name} lists zero tests")
    failed = sum(status == FAILED for _, status in results)
    if exit == 0 and failed:
        raise ReportError(f"exit code 0, but the report {path.name} has {failed} failed")
    if exit and not failed:
        raise ReportError(f"exit code {exit}, but the report {path.name} has no failed test")

    if file is not None:
        results = [(test_id, status) for test_id, status in results if test_id.startswith(f"{file}::")]
        if not results:
            raise ReportError(f"the report {path.name} lists zero tests for {file}")
    return _report(results)


def merge(reports: Iterable[dict]) -> dict:
    """Several reports as one. Counts are added. An id in two reports is judged together."""
    merged = _report([])
    for report in reports:
        for count in (PASSED, FAILED, SKIPPED):
            merged[count] += report[count]
        for test_id, status in report["tests"].items():
            _add(merged["tests"], test_id, status)
    return merged


def collect(
    runner: dict, calls: Sequence[Call], exits: Sequence[int], root: Path, skips: Iterable[str] = ()
) -> dict:
    """The result of one runner: read each call's report, then merge.

    *calls* comes from :func:`invocations`, *exits* holds the exit code of each call.
    Raises :class:`ReportError` for every rule of :func:`read`, when nothing at all is
    listed, and when a skipped test ran anyway.
    """
    merged = merge(
        read(runner["kind"], call.report, root, exit=code, file=call.file, may_be_empty=call.may_be_empty)
        for call, code in zip(calls, exits, strict=True)
    )
    if not merged["tests"]:
        raise ReportError("the runner lists zero tests")
    ran = sorted(test_id for test_id in set(skips) if merged["tests"].get(test_id, SKIPPED) != SKIPPED)
    if ran:
        raise ReportError(f"skipped tests ran anyway: {', '.join(ran)}")
    return merged
