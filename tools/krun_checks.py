"""krun_checks.py - runs every check of a run, judges it, and gives the overall result.

When Codex conducts, ``run_check`` starts the project's own tests, always through ``krun_sandbox.confined``. The report of
a declared runner or the exit code decides, never a worker's word. When Claude Code conducts, checks run as today
and ``op_record_check`` registers their result.

Where a check runs: ``task`` in the worktree of the task's latest attempt, ``starting`` in the folder that ``start-checks``
prepared. ``integration``, ``evaluation`` and ``mutation`` run in a new throwaway worktree of the recorded integration commit, so an
ignored file that someone left in the integration worktree changes nothing. Its results are read before it goes.

``judge`` is pure and holds the rules about skips and tests that are "expected to fix". Everything that it cannot
explain fails the check. When only such expected tests fail, the runner is started again without them: otherwise a
runner that stops at its first failure would hide every other failing test behind an allowed one.

Contract: DESIGN L7 (moves), L18 (what closes a fingerprint), L21, L23, L24, L32 (host table), L33, L43.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import sys
from argparse import Namespace
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath

import disk_space
import krun_documents
import krun_env
import krun_fingerprint
import krun_permission
import krun_record
import krun_sandbox
import krun_worktree
import report_readers
from footprint import manifest
from krun_env import OpResult, Refusal, read_in, remove_in, write_in
from krun_git import git, match_worktree, refs
from krun_plan import Plan
from krun_record import BadMove, Run
from run_result import build_result

LEVELS = ("starting", "task", "integration", "evaluation", "mutation")

#: Seconds that each command of a check may take (L23). Running out of time is a failure.
TIMEOUT = 1800.0

PASS, FAIL = "PASS", "FAIL"

_COUNTS = ("passed", "failed", "skipped")
_NO_TESTS_LEFT = 5  # pytest's exit code when nothing was left to run

#: How ``gate_emit`` recognises a printed test summary.
_PRINTED_COUNT = re.compile(r"\d+\s+(?:passed|failed|skipped)")

#: The states that one integration result moves (L7).
_MERGED_UNCHECKED = ("merged-check-pending", "merged-check-failed")


@dataclass(frozen=True)
class CheckResult:
    """One stored result, with the fields of L21. The output is in ``<run>/results/<id>.log``."""

    id: int
    level: str
    task: str | None
    tree: str | None
    commit: str | None
    profile: str | None  # None when Claude Code ran the check
    holds: bool | None  # whether the sandbox was shown to do what ``profile`` says
    commands: list[dict]
    runners: list[dict]
    tests: dict[str, str]
    fingerprint: int | None
    partial: bool
    notRun: list[str]
    expectedToFix: dict[str, str]
    verdict: str
    reasons: list[str]


# --------------------------------------------------------------------------- #
# Judging (L24). Pure
# --------------------------------------------------------------------------- #


def _chosen(choices: Iterable[Mapping], kind: str) -> set[str]:
    return {choice["name"] for choice in choices if choice["kind"] == kind}


def _expected(choices: Sequence[Mapping]) -> set[str]:
    """The tests that a task is expected to fix. A later skip replaces that choice."""
    return _chosen(choices, "expect-fix") - _chosen(choices, "skip-test")


def _fixed_by(plan: Plan | None, task: str | None) -> set[str]:
    return set(plan.fixes_tests.get(task, ())) if plan is not None else set()


def _excused(
    level: str, task: str | None, tests: Mapping[str, str], choices: Sequence[Mapping], plan: Plan | None, history: Iterable[Mapping]
) -> set[str]:
    """The failing tests that are shown and do not block at this level."""
    failing = {name for name in _expected(choices) if tests.get(name) == "failed"}
    if level == "starting":
        return failing
    if level == "task":
        return failing - _fixed_by(plan, task)
    if level == "integration":  # ordinary once it passed there, whatever that check's verdict was
        passed = [result["tests"] for result in history if result.get("level") == "integration"]
        return {name for name in failing if not any(earlier.get(name) == "passed" for earlier in passed)}
    return set()


def judge(
    level: str,
    task: str | None,
    report: Mapping,
    exits: Sequence[Mapping],
    start: Mapping,
    choices: Sequence[Mapping],
    plan: Plan | None,
    history: Sequence[Mapping],
    *,
    partial: bool = False,
) -> tuple[str, list[str]]:
    """Decide about one finished check. Returns ``("PASS", [])`` or ``("FAIL", reasons)``.

    - ``report``: ``tests`` (id to status, or None when nothing that ran names its tests), ``problems`` (why a report
      does not count) and ``restPassed`` (True when the runners also ran without the excused tests; ``tests`` and
      ``problems`` hold what came of that).
    - ``exits``: one entry per command with ``exit``, ``timedOut`` and ``named``. ``named`` says that an accepted report explains
      the exit code. The exit code of any other command must be 0.
    - ``start``: ``tests`` of the starting check. It only words the reason of an ordinary failure.
    - ``choices``: ``record["choices"]``. ``history``: the stored results before this one. ``plan``: needed for ``task``.
    - ``partial``: a selection of tests ran, so an expected test may be missing.
    """
    if level not in LEVELS or level == "mutation":
        raise ValueError(f"judge does not know the level {level!r}")
    if level == "task" and (plan is None or task is None):
        raise ValueError("a task check is judged with its task and the plan")
    reasons = list(report["problems"])
    if not exits:
        reasons.append("nothing ran")
    for number, one in enumerate(exits, 1):
        if one["timedOut"]:
            reasons.append(f"command {number} was stopped after {TIMEOUT:g} seconds")
        elif one["exit"] and not one["named"]:
            reasons.append(f"command {number} ended with exit code {one['exit']} and names no failed test")
    tests = report["tests"] or {}
    failed = {name for name, status in tests.items() if status == "failed"}
    if any(one["exit"] and one["named"] for one in exits) and not failed:
        reasons.append("a runner failed, but no failed test is named")
    if report["tests"] is not None and all(status == "skipped" for status in tests.values()):
        reasons.append("no test ran")
    for name in sorted(_chosen(choices, "skip-test")):
        if tests.get(name, "skipped") != "skipped":
            reasons.append(f"{name} ran although the operator skipped it")

    must_pass = _expected(choices)
    if level == "task":
        must_pass &= _fixed_by(plan, task)
    elif level != "evaluation" or partial:
        must_pass = set()
    for name in sorted(must_pass):
        if tests.get(name) != "passed":
            what = "fails" if name in failed else "did not run: it is missing, renamed, disabled or not part of this check"
            reasons.append(f"{name} is expected to be fixed, but it {what}")
    excused = _excused(level, task, tests, choices, plan, history)
    for name in sorted(failed - must_pass - excused):
        reasons.append(f"{name} fails{_since(level, name, start)}")
    if excused and not report["restPassed"]:
        reasons.append(f"it was not shown that everything passes without {', '.join(sorted(excused))}")
    return (FAIL if reasons else PASS), reasons


def _since(level: str, name: str, start: Mapping) -> str:
    if level == "starting" or not start.get("tests"):
        return ""
    before = start["tests"].get(name)
    return {"passed": ". It passed at the start", "failed": ". It failed at the start too"}.get(before, ". It was not run at the start")


# --------------------------------------------------------------------------- #
# The folder of a check (L19, L23)
# --------------------------------------------------------------------------- #


@contextmanager
def prepared(run: Run, name: str, commit: str, *, notes: list[str] | None = None, mutants: int = 0) -> Iterator[Path]:
    """A throwaway worktree of ``commit`` with package links, and the sandbox proved for it.

    It is gone after the block, also after an error; read results before. ``name`` says in the record what it is for. The
    folder for mutation copies in it is recorded before anything runs. ``notes`` collects what the operator should know.
    """
    copies = None
    try:
        with krun_worktree.throwaway(run, name, commit, copies=mutants) as root:
            krun_sandbox.ensure_proved(run, root, notes=notes)
            copies = _plan_copies(run, root, name)
            yield root
    finally:
        if copies is not None:
            _finish_copies(run, copies)


def _plan_copies(run: Run, root: Path, why: str) -> tuple[int, Path]:
    path = root / ".kata" / "copies"  # KATA_COPY_ROOT of check_env
    return krun_record.plan_item(run, "copy", str(path), f"mutation copies: {why}"), path


def _finish_copies(run: Run, copies: tuple[int, Path]) -> None:
    """Close the item of the copy folder. A folder that still holds a copy stays recorded for ``sweep``."""
    number, path = copies
    try:
        remove_in(path.parent.parent, ".kata/copies")
    except (OSError, Refusal):
        pass
    if os.path.lexists(path):
        krun_record.set_item(run, number, "created")
    else:
        krun_record.set_item(run, number, "removed", "nothing was left in it")


# --------------------------------------------------------------------------- #
# Running commands
# --------------------------------------------------------------------------- #


@dataclass
class _Part:
    """One runner or plain command of a check, and what came of it."""

    runner: dict | None
    commands: list[dict] = field(default_factory=list)
    output: str = ""
    report: dict | None = None  # {"tests", "passed", "failed", "skipped"}, None when it does not count or there is none
    problems: list[str] = field(default_factory=list)
    saved: str | None = None  # where its results are kept in the record

    @property
    def reads(self) -> bool:
        return self.runner is not None and self.runner["kind"] != "other"


@dataclass
class _Ran:
    """Everything that one check started, in order."""

    parts: list[_Part]
    rest_passed: bool = False

    @property
    def commands(self) -> list[dict]:
        return [{key: one[key] for key in ("argv", "exit", "timedOut")} for part in self.parts for one in part.commands]

    @property
    def exits(self) -> list[dict]:
        return [{**one, "named": part.report is not None} for part in self.parts for one in part.commands]

    @property
    def report(self) -> dict:
        reading = [part for part in self.parts if part.reads]
        tests = report_readers.merge(part.report for part in reading if part.report)["tests"] if reading else None
        return {"tests": tests, "problems": [text for part in self.parts for text in part.problems], "restPassed": self.rest_passed}

    @property
    def output(self) -> str:
        return "".join(part.output for part in self.parts)


class _Checker:
    """Runs commands in one prepared folder."""

    def __init__(self, run: Run, root: Path, history: Sequence[Mapping], notes: list[str], *, builds_once: bool = False) -> None:
        self.run, self.root, self.notes, self.builds_once = run, root, notes, builds_once
        self.known = _known_runners(run, history)

    def start(self, part: _Part, command: list[str] | str, cwd: str | None, env: Mapping[str, str]) -> None:
        argv = krun_env.wrap(command, cwd, self.run.deps.os_name)
        done = krun_sandbox.confined(self.run, self.root, argv, env, TIMEOUT, deps=self.run.deps, notes=self.notes)
        part.commands.append({"argv": argv, "exit": done.exit, "timedOut": done.timed_out})
        ended = f"stopped after {TIMEOUT:g} seconds" if done.timed_out else f"exit code {done.exit}"
        part.output += f"$ {shlex.join(argv)}\n{done.out}{done.err}\n[kata] {ended}\n"

    def env(self, runner: Mapping | None) -> dict[str, str]:
        env = krun_env.check_env(self.run.record, self.root, runner, environ=self.run.deps.environ)
        if self.builds_once:  # what Cargo keeps for a second build would double its output (bounded-disk B10)
            env.setdefault("CARGO_INCREMENTAL", "0")
        if (room := krun_record.config(self.run).get("min_free_gb")) is not None:
            env[disk_space.VARIABLE] = str(room)
        return env

    def command(self, text: str) -> _Part:
        """A command whose exit code decides."""
        part = _Part(None)
        self.start(part, text, None, self.env(None))
        return part

    def documents(self, plan: Plan, tasks: Sequence[str]) -> _Part:
        """The documents of ``tasks``. Kata reads them itself, and the command only says so."""
        names = krun_documents.checked(plan, tasks)
        part = _Part(None, [{"argv": ["(Kata reads)", *names], "exit": 0, "timedOut": False}], problems=krun_documents.problems(self.root, plan, tasks))
        part.output = f"[kata] read {', '.join(names)}\n" + "".join(f"{problem}\n" for problem in part.problems)
        return part

    def runner(self, runner: dict, skips: Collection[str] = (), *, rest: bool = False) -> _Part:
        """One declared runner without the tests in ``skips``. With ``rest`` nothing at all may be left for it."""
        part = _Part(runner)
        path = self.root / ".kata" / "reports" / f"{runner['id']}.json"
        calls, env = report_readers.invocations(runner, path, skips), self.env(runner)
        for call in calls:
            rel = call.report.relative_to(self.root).as_posix()
            if part.reads:  # makes the folder, drops the old report, and follows no link that a worker made
                write_in(self.root, rel, b"")
                remove_in(self.root, rel)
            self.start(part, call.argv, runner.get("cwd"), {**env, **call.env})
        if part.reads:
            self._read(part, calls, skips, rest)
        return part

    def _read(self, part: _Part, calls: Sequence[report_readers.Call], skips: Collection[str], rest: bool) -> None:
        kind, exits = part.runner["kind"], [one["exit"] for one in part.commands]
        try:
            for call in calls:
                self._refuse_link(call.report)
            if rest and kind == "pytest" and exits == [_NO_TESTS_LEFT]:
                part.report = report_readers.read(kind, calls[0].report, self.root, may_be_empty=True)
                if not part.report["tests"]:
                    return
            part.report = report_readers.collect(part.runner, calls, exits, self.root, skips)
        except (report_readers.ReportError, Refusal) as error:
            part.report = None
            part.problems.append(f"runner {part.runner['id']}: {error}")

    def _refuse_link(self, report: Path) -> None:
        try:
            read_in(self.root, report.relative_to(self.root))
        except FileNotFoundError:
            pass  # collect says so

    def skips_for(self, runner: dict, skips: Iterable[str]) -> set[str]:
        """The skipped ids that belong to ``runner``. Another runner of the same folder would find no test for them."""
        paths = _paths_in(self.root, runner["args"])
        return {
            name for name in skips
            if runner["id"] in self.known.get(name, (runner["id"],))
            and (not paths or runner["kind"] == "pytest" or any(PurePosixPath(name.partition("::")[0]).is_relative_to(path) for path in paths))
        }


def _known_runners(run: Run, history: Iterable[Mapping]) -> dict[str, set[str]]:
    """Which declared runners listed a test id in an earlier check."""
    declared = {runner["id"] for runner in _runners(run)}
    known: dict[str, set[str]] = {}
    for result in history:
        for entry in result.get("runners") or ():
            if entry["id"] in declared and entry["report"]:
                try:
                    tests = json.loads(read_in(run.dir, os.path.relpath(entry["report"], run.dir)))["tests"]
                except (OSError, ValueError, Refusal):
                    continue  # then every runner that could hold the test gets the skip
                for name in tests:
                    known.setdefault(name, set()).add(entry["id"])
    return known


# --------------------------------------------------------------------------- #
# What a check runs (L8, L21, L43)
# --------------------------------------------------------------------------- #


def _runners(run: Run) -> list[dict]:
    return krun_record.config(run).get("testRunners", [])


@dataclass(frozen=True)
class _Documents:
    """The documents of these tasks, as one entry of a check."""

    tasks: tuple[str, ...]


def _declared(run: Run) -> list[dict | str]:
    """Every declared runner, or ``target.baselineGate`` when none is declared."""
    if runners := _runners(run):
        return [{**runner, "args": []} for runner in runners]
    target = krun_record.config(run).get("target") or {}
    gate = target.get("baselineGate") if isinstance(target, dict) else None
    if not isinstance(gate, str) or not gate.strip():
        raise Refusal("no-checks", "kata.config declares neither testRunners nor target.baselineGate, so there is nothing to run")
    return [gate]


def _merged_documents(run: Run, plan: Plan) -> list[_Documents]:
    tasks = tuple(task for task in plan.tasks if krun_record.task_state(run, task).startswith("merged"))
    if not tasks:
        raise Refusal("no-checks", "no task is merged yet, so there is no document to check")
    return [_Documents(tasks)]


def _for_task(run: Run, plan: Plan, task: str, root: Path) -> list[dict | str | _Documents]:
    if task not in plan.tasks:
        raise Refusal("unknown-task", f"the plan has no task {task}", (task,))
    if not plan.verify[task]:
        raise Refusal("no-checks", f"the plan has no verify entry for {task}", (task,))
    declared = {runner["id"]: runner for runner in _runners(run)}
    found: list[dict | str | _Documents] = []
    for entry in plan.verify[task]:
        if "documents" in entry:
            found += [] if _Documents((task,)) in found else [_Documents((task,))]
        elif "command" in entry:
            found.append(entry["command"])
        elif entry["runner"] in declared:
            found.append(_with_args(declared[entry["runner"]], entry["args"], root))
        else:
            raise Refusal("unknown-runner", f"verify of {task} names the runner {entry['runner']}, which kata.config does not declare",
                          (entry["runner"],))
    return found


def _with_args(runner: dict, args: Sequence[str], root: Path) -> dict:
    """``runner`` with further arguments. One that names a path of the project gets it in full.

    The plan writes paths from the top of the project, but the runner starts in its own folder.
    """
    if runner.get("cwd", ".") != ".":
        args = [_full(root, arg) or arg for arg in args]
    command = runner["command"]
    if isinstance(command, str):
        command = " ".join([command, krun_env.as_text(args)]) if args else command
    else:
        command = [*command, *args]
    return {**runner, "command": command, "args": list(args)}


def _full(root: Path, arg: str) -> str | None:
    """The absolute form of ``arg`` when it names something below ``root``, with a test name after ``::`` kept."""
    path, colons, name = arg.partition("::")
    if not path or path.startswith(("-", "/")) or ".." in PurePosixPath(path).parts or not os.path.lexists(root / path):
        return None
    return f"{root / path}{colons}{name}"


def _paths_in(root: Path, args: Iterable[str]) -> list[PurePosixPath]:
    """The files and folders of the project that some arguments name, relative to ``root``."""
    named = [arg.partition("::")[0] for arg in args]
    full = [Path(path) if os.path.isabs(path) else root / path for path in named if os.path.isabs(path) or _full(root, path)]
    return [PurePosixPath(path.relative_to(root).as_posix()) for path in full if path.is_relative_to(root)]


def _selected(run: Run, select: Sequence[str], root: Path) -> list[dict | str]:
    """The declared runners, limited to the test files or pytest ids in ``select``."""
    wanted: dict[str, list[str]] = {}
    runners = {runner["id"]: runner for runner in _declared(run) if isinstance(runner, dict) and runner["kind"] != "other"}
    for entry in select:
        path, colons, name = entry.partition("::")
        python = path.endswith(".py")
        holders = 0
        for number, runner in runners.items():
            if (runner["kind"] == "pytest") != python:
                continue
            cwd = PurePosixPath(runner.get("cwd", "."))
            for rel in (PurePosixPath(path), cwd / path):  # pytest ids start at the runner's folder
                full = _full(root, rel.as_posix())
                if full and rel.is_relative_to(cwd) and (root / rel).is_file():
                    wanted.setdefault(number, []).append(full + (colons + name if python else ""))
                    holders += 1
                    break
        if not holders:
            raise Refusal("cannot-select", f"no declared runner holds {entry}. Name a test file or a pytest id", (entry,))
    return [_with_args(runners[number], args, root) for number, args in wanted.items()]


def _run_all(checker: _Checker, level: str, task: str | None, plan: Plan | None, entries: Sequence[dict | str | _Documents], history: Sequence[Mapping]) -> _Ran:
    """Run every entry. When only excused tests fail, run those runners again without them, until everything else passes.

    A runner that stops at its first failure shows the next excused test only then.
    """
    choices = checker.run.record["choices"]
    skipped = _chosen(choices, "skip-test")
    ran = _Ran([
        checker.command(entry) if isinstance(entry, str) else checker.documents(plan, entry.tasks) if isinstance(entry, _Documents)
        else checker.runner(entry, checker.skips_for(entry, skipped)) for entry in entries
    ])

    def excused(tests: Mapping[str, str]) -> set[str]:
        return _excused(level, task, tests, choices, plan, history)

    report = ran.report
    if not excused(report["tests"] or {}):
        return ran
    # Whatever else is wrong already decides. Then a second run would only cost time.
    if judge(level, task, {**report, "restPassed": True}, ran.exits, {}, choices, plan, history)[0] == FAIL:
        return ran
    for part in list(ran.parts):
        left_out = checker.skips_for(part.runner, skipped) if part.reads else set()
        while part.report and (failing := excused(part.report["tests"])):
            left_out |= failing
            part = checker.runner(part.runner, left_out, rest=True)
            ran.parts.append(part)
    ran.rest_passed = True  # whatever else failed in these runs is among the tests and problems now
    return ran


# --------------------------------------------------------------------------- #
# One check (L21)
# --------------------------------------------------------------------------- #


def run_check(
    run: Run,
    level: str,
    *,
    task: str | None = None,
    fingerprint: int | None = None,
    root: str | os.PathLike[str] | None = None,
    select: Sequence[str] | None = None,
    notes: list[str] | None = None,
) -> CheckResult:
    """Run one check confined, judge it, and store it. It moves no task and writes no evidence.

    ``task`` is for the level ``task``, ``root`` for ``starting`` (from ``prepared``), ``fingerprint`` for ``evaluation``. ``select`` limits an
    evaluation to some tests; for ``mutation`` it holds the text of the specs file. ``notes`` collects what the operator should know.
    """
    return _check(run, level, task, fingerprint, root, select, [] if notes is None else notes)[0]


def _check(
    run: Run, level: str, task: str | None, fingerprint: int | None, root: str | os.PathLike[str] | None, select: Sequence[str] | None,
    notes: list[str],
) -> tuple[CheckResult, _Ran, list[dict] | None]:
    if level not in LEVELS:
        raise ValueError(f"unknown level of check: {level!r}")
    for name, value, owner in (("root", root, "starting"), ("task", task, "task"), ("fingerprint", fingerprint, "evaluation")):
        if (value is not None) != (owner == level):
            raise ValueError(f"{name} is needed at the level {owner} and only there, not at {level}")
    if (select is None and level == "mutation") or (select is not None and level not in ("evaluation", "mutation")):
        raise ValueError(f"select is needed for mutation, allowed for evaluation, and wrong at {level}")
    if level in ("integration", "mutation"):
        _refuse_while_judging(run)
    if level == "evaluation":
        _refuse_mismatch(run, fingerprint)

    history = krun_record.results(run)
    if level == "task":
        plan = _plan(run)
        path = _attempt(run, task)
        tree = tree_of(run, path)
        copies = _plan_copies(run, path, f"check of {task}")
        try:
            ran = _in_folder(run, level, task, plan, path, None, history, notes)
        finally:
            _finish_copies(run, copies)
        facts = {"tree": tree, "commit": None}
        records = None
    elif level == "starting":
        path, records = Path(root), None
        facts = _tested(run, git(run.repo, "rev-parse", "--verify", "HEAD^{commit}", worktree=path).out.strip())
        ran = _in_folder(run, level, None, None, path, None, history, notes)
    else:
        _, commit = _integration(run)
        plan, records = _plan(run), None
        facts = _tested(run, commit)
        specs = _read_specs(select) if level == "mutation" else None
        with prepared(run, f"{level} check", commit, notes=notes, mutants=int(level == "mutation")) as path:
            if specs is None:
                ran = _in_folder(run, level, None, plan, path, select, history, notes)
            else:
                ran, records = _prove(_Checker(run, path, history, notes), specs)
    return _store(run, level, task, fingerprint, ran, facts, history, select is not None and level == "evaluation", records), ran, records


def _in_folder(
    run: Run, level: str, task: str | None, plan: Plan | None, root: Path, select: Sequence[str] | None, history: Sequence[Mapping],
    notes: list[str],
) -> _Ran:
    if level == "task":
        entries = _for_task(run, plan, task, root)
    elif krun_permission.writes_documents(run):
        if select is not None:
            raise Refusal("cannot-select", "a run that writes only documents has no tests to select. Check without --select", list(select))
        entries = _merged_documents(run, plan)
    else:
        entries = _declared(run) if select is None else _selected(run, select, root)
    return _run_all(_Checker(run, root, history, notes, builds_once=level != "task"), level, task, plan, entries, history)


def _tested(run: Run, commit: str) -> dict:
    return {"tree": git(run.repo, "rev-parse", "--verify", f"{commit}^{{tree}}").out.strip(), "commit": commit}


def _store(
    run: Run, level: str, task: str | None, fingerprint: int | None, ran: _Ran, facts: Mapping, history: Sequence[Mapping], partial: bool,
    records: list[dict] | None,
) -> CheckResult:
    choices, report = run.record["choices"], ran.report
    tests = report["tests"] or {}
    skipped = sorted(_chosen(choices, "skip-test"))
    if level == "mutation":
        reasons = _why_not_proved(ran, records)
        verdict = FAIL if reasons else PASS
    else:
        plan = _plan(run) if level != "starting" else None
        verdict, reasons = judge(level, task, report, ran.exits, _start(run, history), choices, plan, history, partial=partial)
    folder = f"results/reports/{run.deps.token(8)}"
    runners = []
    for number, part in enumerate(ran.parts):
        if part.runner is None:
            continue
        counts = part.report or dict.fromkeys(_COUNTS)
        if part.report is not None:
            rel = f"{folder}/{number}-{part.runner['id']}.json"
            write_in(run.dir, rel, (json.dumps(part.report, sort_keys=True, indent=2) + "\n").encode())
            part.saved = str(run.dir / rel)
        runners.append({"id": part.runner["id"], "kind": part.runner["kind"], "report": part.saved, **{name: counts[name] for name in _COUNTS}})
    result = {
        "level": level, "task": task, **facts, "profile": run.record["sandbox"]["profile"], "holds": run.record["sandbox"]["holds"],
        "commands": ran.commands, "runners": runners, "tests": tests, "fingerprint": fingerprint, "partial": partial, "notRun": skipped, "expectedToFix": _shown(choices, tests),
        "verdict": verdict, "reasons": reasons,
    }
    return _keep(run, result, ran.output)


def _keep(run: Run, result: dict, log: str) -> CheckResult:
    number = krun_record.add_result(run, result, log)
    run.deps.fault("check-recorded")
    return CheckResult(id=number, **result)


def _shown(choices: Sequence[Mapping], tests: Mapping[str, str]) -> dict[str, str]:
    """Each test that is expected to be fixed. One that did not really run counts as missing."""
    return {name: tests[name] if tests.get(name) in ("passed", "failed") else "missing" for name in sorted(_expected(choices))}


def _start(run: Run, history: Iterable[Mapping]) -> dict:
    number = run.record["startingCheck"]["result"]
    return next((dict(result) for result in history if number is not None and result["id"] == number), {})


# --------------------------------------------------------------------------- #
# What a check needs from the run
# --------------------------------------------------------------------------- #


def _plan(run: Run) -> Plan:
    return krun_worktree._plan(run)


def _integration(run: Run) -> tuple[Path, str]:
    """The integration worktree and its recorded commit, which must still be the tip of its branch."""
    known = run.record["integration"]
    if not known["path"]:
        raise Refusal("no-integration", "this run has no integration worktree")
    tip = refs(run.repo).get(f"refs/heads/{known['branch']}")
    if tip != known["commit"]:
        raise Refusal("integration-moved", f"{known['branch']} is at {tip}, but the record says {known['commit']}", (str(tip), known["commit"]))
    match_worktree(run.repo, known["path"], known["branch"])
    return Path(known["path"]), known["commit"]


def _attempt(run: Run, task: str) -> Path:
    """The worktree of the task's latest attempt."""
    attempts = run.record["tasks"].get(task, {}).get("attempts")
    if not attempts:
        raise Refusal("not-started", f"task {task} has no worktree", (task,))
    match_worktree(run.repo, attempts[-1]["path"], attempts[-1]["branch"])
    return Path(attempts[-1]["path"])


def _refuse_while_judging(run: Run) -> None:
    """These checks write evidence, or move tasks, under the eyes of a judge (L18)."""
    judging = [str(one["id"]) for one in krun_record.open_fingerprints(run) if one["role"] in krun_fingerprint.JUDGES]
    if judging:
        raise Refusal("fingerprint-open", f"an evaluation is open, and this would change what it looks at. Fingerprint {', '.join(judging)}",
                      judging)


def _refuse_mismatch(run: Run, number: int) -> None:
    """Compare a judge's fingerprint and refuse when anything that counts has changed. The fingerprint stays open."""
    found = krun_fingerprint.compare(run, number)
    if found.role not in krun_fingerprint.JUDGES:
        raise Refusal("not-a-judge", f"fingerprint {number} belongs to a {found.role}, who judges nothing", (str(number),))
    if not found.matched:
        names = [name for part, changed in found.changed.items() if part not in ("main", "kept") for name in changed]
        raise Refusal("fingerprint-mismatch", f"changed since fingerprint {number} was taken, so no evaluation counts: {', '.join(names)}", names)


def tree_of(run: Run, worktree: str | os.PathLike[str], extra: Iterable[str] = ()) -> str:
    """The tree id that a commit of the worktree's present files would have. Its index is not touched.

    Files that Git ignores count only when they are staged or named in ``extra``. Kata's own files and package links do not count.
    """
    place = Path(worktree)
    index = {"GIT_INDEX_FILE": str(run.dir / f"index-{run.deps.token(16)}")}
    links = run.record["packages"]["links"].get(str(place), {})

    def listed(*options: str, env: Mapping[str, str] | None = None) -> set[str]:
        return {name for name in git(run.repo, "ls-files", "-z", *options, worktree=place, env=env).out.split("\0") if name}

    try:
        git(run.repo, "read-tree", "HEAD", worktree=place, env=index)
        tracked = listed("--cached") | listed("--cached", env=index)
        others = {name for name in listed("--others", "--exclude-standard")
                  if name.split("/", 1)[0] != ".kata" and name != "kata.graph.json" and name not in links}
        names = sorted(tracked | others | set(extra))
        git(run.repo, "update-index", "--add", "--remove", "--replace", "-z", "--stdin", worktree=place, env=index,
            stdin="".join(f"{name}\0" for name in names))
        return git(run.repo, "write-tree", worktree=place, env=index).out.strip()
    finally:
        Path(index["GIT_INDEX_FILE"]).unlink(missing_ok=True)


# --------------------------------------------------------------------------- #
# Mutation proofs (L21, L23)
# --------------------------------------------------------------------------- #

_SPEC_TEXTS = ("source_path", "asserted_line", "test_cmd")
_UNREADABLE = "without the line the file has a syntax error, so every test fails. Name another line of the same behaviour"


def _read_specs(select: Sequence[str]) -> list[dict]:
    """The proofs to run. Paths are relative to the project, because they run in another checkout of it."""
    try:
        specs = json.loads("".join(select))
    except ValueError as error:
        raise Refusal("bad-specs", f"the specs file is not JSON: {error}") from error
    if not isinstance(specs, list) or not specs:
        raise Refusal("bad-specs", "the specs file must hold a list with at least one proof")
    for number, spec in enumerate(specs, 1):
        if not isinstance(spec, dict) or not all(isinstance(spec.get(key), str) and spec[key] for key in _SPEC_TEXTS):
            raise Refusal("bad-specs", f"proof {number} needs a text for each of {', '.join(_SPEC_TEXTS)}", (str(number),))
        for key in ("source_path", "project_root"):
            path = spec.get(key)
            if path is not None and (not isinstance(path, str) or os.path.isabs(path) or ".." in PurePosixPath(path).parts):
                raise Refusal("bad-specs", f"{key} of proof {number} must be a path below the project", (str(path),))
        tests = spec.get("tests", [])
        if not isinstance(tests, list) or not all(isinstance(name, str) for name in tests):
            raise Refusal("bad-specs", f"tests of proof {number} must be a list of test ids", (str(number),))
    return specs


def _relies_on(spec: Mapping, name: str) -> bool:
    """True when a proof uses this test: its ``tests`` names it, or a word of its command is the pytest id."""
    if name in spec.get("tests", ()):
        return True
    try:
        words = shlex.split(spec["test_cmd"])
    except ValueError:
        words = spec["test_cmd"].split()
    return any(word == name or word.endswith(f"/{name}") or ("::" in word and name.endswith(f"/{word}")) for word in words)


def _prove(checker: _Checker, specs: Sequence[dict]) -> tuple[_Ran, list[dict] | None]:
    """Run the proofs with ``mutation_run.py`` in the sandbox. Returns its records in the order of ``specs``, or None.

    A proof that relies on a skipped test is left out and named. Proofs of projects with different environments need one start each.
    """
    skipped = sorted(_chosen(checker.run.record["choices"], "skip-test"))
    kept = []
    for number, spec in enumerate(specs, 1):
        if because := [name for name in skipped if _relies_on(spec, name)]:
            checker.notes.append(f"Proof {number} for {spec['source_path']} was not run, because the operator skipped {', '.join(because)}.")
        else:
            kept.append(spec)
    if not kept:
        raise Refusal("nothing-to-prove", "every proof relies on a test that the operator skipped")
    groups: dict[tuple, list[int]] = {}
    for number, spec in enumerate(kept):
        env = checker.env({"cwd": spec.get("project_root") or PurePosixPath(spec["source_path"]).parent.as_posix()})
        groups.setdefault(tuple(sorted(env.items())), []).append(number)
    part, records = _Part(None), {}
    program = Path(__file__).resolve().parent / "mutation_run.py"
    for count, (env, numbers) in enumerate(groups.items(), 1):
        given, out = f".kata/mutation-specs-{count}.json", f".kata/mutation-records-{count}.json"
        write_in(checker.root, given, json.dumps([kept[number] for number in numbers]).encode())
        checker.start(part, [sys.executable, "-I", "-B", str(program), "--specs", given, "--out", out], None, dict(env))
        if part.commands[-1]["exit"] == disk_space.EXIT:
            raise Refusal("disk-low", "the drive has too little room for the copy that the proofs need. Nothing was judged, and older proofs stay. krun sweep removes what "
                          "is finished, and krun reclaim shows what old worktrees of this repository take", ("mutation copy",))
        found = _read_records(checker.root, out, len(numbers), part.commands[-1])
        if found is None:
            part.problems.append(f"mutation_run.py gave no usable records (exit code {part.commands[-1]['exit']})")
        else:
            records.update(zip(numbers, found, strict=True))
    ran = _Ran([part])
    return ran, None if part.problems else [records[number] for number in range(len(kept))]


def _read_records(root: Path, rel: str, count: int, command: Mapping) -> list[dict] | None:
    """The records of one start, or None when they are not exactly what its exit code says."""
    try:
        records = json.loads(read_in(root, rel))
    except (OSError, ValueError, Refusal):
        return None
    good = isinstance(records, list) and len(records) == count and all(
        isinstance(record, dict) and all(isinstance(record.get(key), bool) for key in ("testWentRed", "nonVacuous")) for record in records)
    if not good or command["timedOut"] or command["exit"] != (0 if all(record["nonVacuous"] for record in records) else 1):
        return None
    return records


def _why_not_proved(ran: _Ran, records: list[dict] | None) -> list[str]:
    reasons = [text for part in ran.parts for text in part.problems]
    if any(one["timedOut"] for one in ran.commands):
        reasons.append(f"the proofs were stopped after {TIMEOUT:g} seconds")
    if records is None:
        return reasons or ["nothing was proved"]
    return reasons + [f"record {number} proves nothing: " + (
        "its test fails already with the line in place. Look at test_cmd first: it runs in the nearest folder above the source file with a pyproject.toml"
        if not record.get("baselinePassed", True) else _UNREADABLE if record.get("mutantParses") is False else
        "its test does not fail without the line")
                      for number, record in enumerate(records, 1) if not record["nonVacuous"]]


# --------------------------------------------------------------------------- #
# Evidence in the integration worktree, in the shape of gate_emit
# --------------------------------------------------------------------------- #


def _write_evidence(folder: Path, name: str, value: dict) -> str:
    write_in(folder, f".kata/{name}", json.dumps(value, indent=2).encode())
    return f".kata/{name}"


def _result_json(run: Run, result: CheckResult, ran: _Ran) -> dict:
    """``RESULT.json``. ``exitCode`` is 0 only when every command ended with 0 and the check passed."""
    entries = []
    for part in ran.parts:
        if part.runner is None:
            continue
        code = next((one["exit"] for one in part.commands if one["exit"]), 0)
        timed_out = any(one["timedOut"] for one in part.commands)
        ended = [f"stopped after {TIMEOUT:g} seconds"] if timed_out else [f"exit code {code}"] if code else []
        entries.append({
            "id": part.runner["id"], "kind": part.runner["kind"], "report": part.saved, **{name: (part.report or {}).get(name) for name in _COUNTS},
            "reasons": [*ended, *part.problems], "exitCode": code, "timedOut": timed_out,
        })
    output = ran.output + "".join(f"[kata] {reason}\n" for reason in result.reasons)
    code = next((one["exit"] for one in result.commands if one["exit"]), 0)
    value = build_result(
        gate_name="integration",
        command=" && ".join(shlex.join(one["argv"]) for one in result.commands),
        output=output,
        exit_code=code or (0 if result.verdict == PASS else 1),
        baseline_sha=run.record["start"]["commit"],
        result_sha=result.commit,
        utc=run.deps.now().isoformat(),
    )
    value["parsedCounts"] = _PRINTED_COUNT.search(ran.output) is not None
    if entries:
        named = [part.report for part in ran.parts if part.report]
        total = _tally(result.tests) if ran.rest_passed else report_readers.merge(named)
        value |= {name: total[name] for name in _COUNTS}
        value["parsedCounts"] = bool(named)
        value["runners"] = entries
    return value


def _tally(tests: Mapping[str, str]) -> dict[str, int]:
    """Counts by id, for a check that started a runner twice."""
    return {name: sum(status == name for status in tests.values()) for name in _COUNTS}


def _footprint_json(run: Run, commit: str) -> dict:
    """``footprint.json``. Allowed is what the plan gives to its tasks, and what Kata's own commits on the integration branch changed."""
    base, plan = run.record["start"]["commit"], _plan(run)

    def names(*args: str) -> set[str]:
        return {name for name in git(run.repo, *args).out.split("\0") if name}

    own = git(run.repo, "rev-list", "--first-parent", "--no-merges", f"{base}..{commit}").out.split()
    allowed = {entry for task in plan.tasks for entry in plan.ownership[task]}
    allowed = allowed.union(*(names("diff-tree", "-r", "--no-commit-id", "--name-only", "-z", one) for one in own))
    stat = git(run.repo, "diff", "--stat=200", "--stat-graph-width=200", base, commit).out.strip()
    return manifest(sorted(names("diff", "--name-only", "-z", base, commit)), sorted(allowed), stat)


# --------------------------------------------------------------------------- #
# The operations
# --------------------------------------------------------------------------- #


def _summary(result: CheckResult) -> dict:
    """A result without its list of tests, which can be long. Failed and skipped ones are named."""
    value = {key: part for key, part in asdict(result).items() if key != "tests"}
    named = {f"{status}Tests": sorted(name for name, found in result.tests.items() if found == status) for status in ("failed", "skipped")}
    return {**value, **named, "log": f"results/{result.id}.log"}


def _finished(result: CheckResult, notes: Iterable[str], files: Sequence[str] = (), **more: object) -> OpResult:
    data = {"result": _summary(result), **more, "commit": None, "files": list(files)}
    return OpResult(data, 0 if result.verdict == PASS else 1, tuple(dict.fromkeys(notes)))


def _refuse_claude(run: Run, op: str) -> None:
    if run.record["host"] != "codex":
        raise Refusal("use-record-check", f"{op} is for a run that Codex conducts. Run the check as usual and register its result with record-check")


def op_integration_check(run: Run, args: Namespace) -> OpResult:
    """Runs every declared runner on the recorded integration commit. One result moves every merged, unchecked task.

    Writes ``RESULT.json`` and ``footprint.json`` into the integration worktree. ``data``: ``result`` (without the tests), ``tasks`` (task to state),
    and ``removed`` and ``kept``: the worktrees that this check finished.
    """
    _refuse_claude(run, "integration-check")
    notes: list[str] = []
    result, ran, _ = _check(run, "integration", None, None, None, None, notes)
    folder, commit = _integration(run)
    footprint = _footprint_json(run, commit)
    if not footprint["withinFootprint"]:
        notes.append(f"Changed outside every task's files: {', '.join(footprint['outOfFootprint'])}")
    files = [_write_evidence(folder, "RESULT.json", _result_json(run, result, ran)), _write_evidence(folder, "footprint.json", footprint)]
    return _finished(result, notes, files, tasks=_after_integration(run, result), **krun_worktree.remove_finished(run))


def _after_integration(run: Run, result: CheckResult) -> dict[str, str]:
    """Record one integration result and move the tasks that waited for it (L7)."""
    passed = result.verdict == PASS
    run.record["integration"].update(check="passed" if passed else "failed", checkResult=result.id)
    moved = {}
    for task, entry in run.record["tasks"].items():
        if entry["state"] in _MERGED_UNCHECKED:
            moved[task] = "merged-and-checked" if passed else "merged-check-failed"
            krun_record.move(run, task, moved[task])
    run.save()  # removing the finished worktrees takes a while, and whatever happens there, this result stands
    return moved


def op_check(run: Run, args: Namespace) -> OpResult:
    """``--level evaluation|mutation [--fingerprint N] [--select ...]`` (``args.select`` is a list or None).

    An evaluation needs the judge's open fingerprint. ``--select`` limits it to test files or pytest ids; then it is partial and does
    not count for ``verdict``. A mutation check needs ``--select`` with the specs file, and writes ``mutation.json`` into the integration worktree.
    """
    _refuse_claude(run, "check")
    notes: list[str] = []
    select = list(args.select or ())
    if args.level == "evaluation":
        number = _number(args.fingerprint, "an evaluation check needs --fingerprint")
        return _finished(_check(run, "evaluation", None, number, None, select or None, notes)[0], notes)
    if args.level != "mutation":
        raise Refusal("bad-arguments", "check runs the level evaluation or mutation")
    if len(select) != 1 or args.fingerprint is not None:
        raise Refusal("bad-arguments", "a mutation check takes one --select, the file with its specs, and no --fingerprint")
    if krun_permission.writes_documents(run):
        raise Refusal("documents-only", "this run writes only documents, so there is no behaviour that a mutation could prove")
    _refuse_while_judging(run)
    folder, _ = _integration(run)
    specs = _given(run, select[0], [folder]).decode("utf-8", "replace")
    result, _, records = _check(run, "mutation", None, None, None, [specs], notes)
    if records is None:  # older proofs must not stand for this failure
        try:
            remove_in(folder, ".kata/mutation.json")
        except FileNotFoundError:
            pass
        return _finished(result, notes, [".kata/mutation.json"])
    # Kata made this checkout itself, and in the sandbox Git may not have been able to look.
    records = [{**record, "commit": result.commit, "uncommitted": False} for record in records]
    evidence = {"records": records, "allNonVacuous": all(record["nonVacuous"] for record in records)}
    return _finished(result, notes, [_write_evidence(folder, "mutation.json", evidence)])


def _number(value: object, message: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        raise Refusal("bad-arguments", message) from None


def _given(run: Run, source: str, worktrees: Iterable[Path]) -> bytes:
    """A file that an argument names: below ``<main>``, or with its absolute path in ``<main>`` or one of ``worktrees``."""
    place = Path(os.path.normpath(run.repo / source))
    root = next((folder for folder in (*worktrees, run.repo) if place.is_relative_to(folder)), None)
    if root is None:
        raise Refusal("outside-project", f"{source} lies neither in the project nor in a worktree of this check", (source,))
    try:
        return read_in(root, place.relative_to(root))
    except FileNotFoundError:
        raise Refusal("file-missing", f"{source} does not exist", (source,)) from None


# --------------------------------------------------------------------------- #
# Results of Claude Code (L21, L32)
# --------------------------------------------------------------------------- #


def op_record_check(run: Run, args: Namespace) -> OpResult:
    """``--level --result F [--task] [--fingerprint N]``. Registers a check that Claude Code ran as usual.

    ``F`` is a ``RESULT.json`` of ``gate_emit``, or its ``mutation.json`` for that level. It passes only with exit code 0 and no failed test.
    Kata checks the commit and the numbers, not how the file was made and not whether the whole suite ran.
    """
    if run.record["host"] == "codex":
        raise Refusal("use-krun-checks", "when Codex conducts, Kata runs the checks itself, with task-commit, integration-check and check")
    level, task = args.level, args.task
    if level not in ("task", "integration", "evaluation", "mutation"):
        raise Refusal("bad-arguments", "record-check takes the level task, integration, evaluation or mutation")
    if (task is not None) != (level == "task") or (args.fingerprint is not None) != (level == "evaluation"):
        raise Refusal("bad-arguments", "--task goes with the level task, and --fingerprint with the level evaluation")
    number, tree, commit, own = None, None, None, False
    if level == "task":
        entry = run.record["tasks"].get(task) or {"state": "not-started"}
        if entry["state"] not in ("unverified", "verified-uncommitted"):
            raise BadMove(task, entry["state"], "verified-uncommitted", "its worker must have ended")
        folder = _attempt(run, task)
        tree = tree_of(run, folder)
        own = entry["attempts"][-1]["worker"] == "claude-native"  # it has committed; the work of a Codex worker is in no commit yet
    else:
        folder, commit = _integration(run)
        if level == "evaluation":
            number = _number(args.fingerprint, "--fingerprint takes a number")
            _refuse_mismatch(run, number)
        else:
            _refuse_while_judging(run)
    data = _json(_given(run, args.result, [folder]), args.result)
    if level == "mutation":
        verdict, reasons, command = _judge_mutation(data, args.result)
        records = data["records"]
        elsewhere = [f"record {place}" for place, one in enumerate(records, 1) if one.get("commit") != commit or one.get("uncommitted") is not False]
        if records and not elsewhere:
            tree = _tested(run, commit)["tree"]
        else:  # each record has to say it, otherwise nobody knows what the file as a whole belongs to
            commit = None
    else:
        verdict, reasons, command = _judge_registered(data, args.result, level)
        if commit is not None:
            _refuse_other_commit(run, folder, commit, data, level)
            tree = _tested(run, commit)["tree"]
        elif own and data.get("resultSha") != (head := git(run.repo, "rev-parse", "HEAD", worktree=folder).out.strip()):
            raise Refusal("other-commit", f"this result is for {data.get('resultSha')}, but the worktree of {task} is at {head}",
                          (str(data.get("resultSha")), head))
    choices = run.record["choices"]
    result = _keep(run, {
        "level": level, "task": task, "tree": tree, "commit": commit, "profile": None, "holds": None, "commands": [command] if command else [],
        "runners": [], "tests": {}, "fingerprint": number, "partial": False, "notRun": sorted(_chosen(choices, "skip-test")),
        "expectedToFix": _shown(choices, {}), "verdict": verdict, "reasons": reasons,
    }, str(data.get("stdoutTail") or ""))
    checked = "numbers and the commit" if commit or own else "numbers"
    notes = [f"Kata checked the {checked} of this result, not {'its commit or ' if not (commit or own) else ''}how it was made."]
    if level == "mutation" and elsewhere:
        notes.append(f"Not made at the integration commit without other changes, or they do not say so: {', '.join(elsewhere)}. "
                     "Compare the file and line that each one names.")
    if level == "integration":
        return _finished(result, notes, tasks=_after_integration(run, result), **krun_worktree.remove_finished(run))
    if level == "task":
        return _finished(result, notes, tasks={task: _after_task(run, task, result)})
    return _finished(result, notes)


def _json(data: bytes, source: str) -> dict:
    try:
        value = json.loads(data)
    except ValueError:
        value = None
    if not isinstance(value, dict):
        raise Refusal("bad-result", f"{source} holds no JSON object", (source,))
    return value


def _judge_registered(data: Mapping, source: str, level: str) -> tuple[str, list[str], dict]:
    """The verdict on a ``RESULT.json``. A file without its numbers is refused, not failed, because it says nothing."""
    numbers = {name: data.get(name) for name in ("exitCode", *_COUNTS)}
    if bad := [name for name, value in numbers.items() if type(value) is not int]:
        raise Refusal("bad-result", f"{source} has no number for {', '.join(bad)}", bad)
    entries = data.get("runners") or []
    if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
        raise Refusal("bad-result", f"{source} has no usable list of runners", ("runners",))
    reasons = [f"exit code {data['exitCode']}"] if data["exitCode"] else []
    if data["failed"]:
        reasons.append(f"{data['failed']} tests failed")
    reasons += [f"runner {entry.get('id')} failed" for entry in entries
                if entry.get("reasons") or entry.get("exitCode") or entry.get("failed") or entry.get("timedOut")]
    if level != "task" and data.get("parsedCounts") and not data["passed"] and not data["failed"]:
        reasons.append("no test ran")
    command = {"argv": [str(data.get("command") or "")], "exit": data["exitCode"], "timedOut": any(entry.get("timedOut") for entry in entries)}
    return (FAIL if reasons else PASS), reasons, command


def _judge_mutation(data: Mapping, source: str) -> tuple[str, list[str], None]:
    records = data.get("records")
    if not isinstance(records, list) or not all(isinstance(one, dict) and isinstance(one.get("nonVacuous"), bool) for one in records):
        raise Refusal("bad-result", f"{source} holds no mutation records", ("records",))
    reasons = [] if records else ["it holds no proof"]
    reasons += [f"record {number} proves nothing" + (f": {_UNREADABLE}" if one.get("mutantParses") is False else "")
                for number, one in enumerate(records, 1) if not one["nonVacuous"] or one.get("mutantParses") is False]
    if data.get("allNonVacuous") is not True and not reasons:
        reasons.append("allNonVacuous is not true")
    return (FAIL if reasons else PASS), reasons, None


def _refuse_other_commit(run: Run, folder: Path, commit: str, data: Mapping, level: str) -> None:
    """A result counts only for the recorded commit, and only when the worktree holds nothing else."""
    if data.get("resultSha") != commit:
        raise Refusal("other-commit", f"this result is for {data.get('resultSha')}, but the integration commit is {commit}",
                      (str(data.get("resultSha")), commit))
    links = run.record["packages"]["links"].get(str(folder), {})
    listing = git(run.repo, "status", "--porcelain", "--no-renames", "-z", worktree=folder).out.split("\0")
    dirty = sorted(name for name in (line[3:] for line in listing if line)
                   if name not in links and name != "kata.graph.json" and name.split("/", 1)[0] != ".kata")
    if dirty:
        raise Refusal("integration-not-clean", f"the integration worktree has uncommitted work, so this {level} result does not "
                      f"show what the commit does: {', '.join(dirty)}", dirty)


def _after_task(run: Run, task: str, result: CheckResult) -> str:
    """Keep the result with the attempt. Only the work of a Claude worker moves here; ``task-commit`` moves that of a Codex worker."""
    entry = run.record["tasks"][task]
    attempt, passed = entry["attempts"][-1], result.verdict == PASS
    attempt.update(result=result.id if passed else None, tree=result.tree if passed else None)
    if passed and entry["state"] == "unverified" and attempt["worker"] == "claude-native":
        krun_record.move(run, task, "verified-uncommitted")
    elif not passed and entry["state"] == "verified-uncommitted":
        krun_record.move(run, task, "unverified")
    return krun_record.task_state(run, task)


# --------------------------------------------------------------------------- #
# The overall result (L24)
# --------------------------------------------------------------------------- #


def op_verdict(run: Run, args: Namespace) -> OpResult:
    """``--fingerprint N --evaluator PASS|NEEDS_WORK [--report F] [--unverified AC]...`` (``args.unverified`` is a list or None).

    ``data["verdict"]`` is ``void``, ``NEEDS_WORK``, ``UNVERIFIED`` or ``PASS``, in this order of precedence. Only ``PASS`` exits 0. Each of the four
    closes the fingerprint; a refusal leaves it open. ``notRun`` and ``skippedTests`` name every test that did not run: a criterion that only
    such a test covers must be given with ``--unverified``, because Kata cannot know which test covers what. The result is kept with the
    fingerprint (``krun_record.last_verdict``).

    ``F`` holds what the evaluator wrote, in the project or the integration worktree. Kata does not read it. It keeps a copy
    next to the fingerprint, and ``data["report"]`` is its path below ``<run>``, so every round keeps its own.
    """
    if args.evaluator not in ("PASS", "NEEDS_WORK"):
        raise Refusal("bad-arguments", "--evaluator is PASS or NEEDS_WORK")
    number = _number(args.fingerprint, "verdict needs --fingerprint")
    found = krun_fingerprint.compare(run, number)
    if found.role != "evaluator":
        raise Refusal("not-an-evaluator", f"fingerprint {number} belongs to a {found.role}. Only the evaluator's gives the overall result",
                      (str(number),))
    commit = run.record["integration"]["commit"]
    full = [result for result in krun_record.results(run)
            if result.get("level") == "evaluation" and result["fingerprint"] == number and not result["partial"]]
    if found.matched and not any(result["commit"] == commit for result in full):
        raise Refusal("no-evaluation-check", f"no full evaluation check of {commit} is stored for fingerprint {number}. It stays open",
                      (str(number),))
    report, source = None, getattr(args, "report", None)
    if source is not None:
        words = _given(run, source, [Path(run.record["integration"]["path"])])  # also when the branch was moved, which voids
        place, top = Path(os.path.normpath(run.repo / source)), Path(run.record["integration"]["path"])
        if place.is_relative_to(top) and not place.is_relative_to(top / ".kata"):
            raise Refusal("report-place", f"{source} would count as a change of the integration worktree and void the evaluation. "
                          "Put it into .kata/reports/evaluation/ there", (source,))
        if not words.strip():
            raise Refusal("empty-report", f"{source} is empty. Put the evaluator's whole answer into it", (source,))
        report = f"fingerprints/{number}.md"
    found = krun_fingerprint.settle(run, number)
    reasons = _reasons_for_work(run, args.evaluator, full)
    if not any(result["commit"] == commit for result in full):  # a change that was gone at the second look hid this from the refusal
        reasons.append(f"no full evaluation check of {commit} is stored")
    unverified = list(args.unverified or ())
    if not found.matched:
        verdict = "void"
        reasons = [f"changed while the evaluator worked: {name}" for part, names in found.changed.items()
                   if part not in ("main", "kept") for name in names]
    elif reasons:
        verdict = "NEEDS_WORK"
    elif unverified:
        verdict, reasons = "UNVERIFIED", [f"not verified: {name}" for name in unverified]
    else:
        verdict = "PASS"
    closed = _json(read_in(run.dir, f"fingerprints/{number}.json"), f"fingerprint {number}")
    data = {
        "verdict": verdict, "reasons": reasons, "fingerprint": number, "tested": commit, "unverified": unverified,
        "notRun": sorted({name for result in full for name in result["notRun"]}),
        "skippedTests": sorted({name for result in full for name, status in result["tests"].items() if status == "skipped"}),
        "checks": [result["id"] for result in full], "changed": found.changed, "then": found.then, "diff": closed["diff"],
        "shown": found.inputs.sha256 if found.inputs.files else None, "question": closed.get("question"), "report": report, "commit": None, "files": [],
    }
    if report:
        write_in(run.dir, report, words)
    # A command killed before this leaves an evaluation without a result, which counts as none.
    kept = {name: data[name] for name in ("verdict", "reasons", "tested", "unverified", "notRun", "skippedTests", "report")}
    write_in(run.dir, f"fingerprints/{number}.json", (json.dumps({**closed, "verdict": kept}, sort_keys=True, indent=2) + "\n").encode())
    notes = found.notes if report else (*found.notes, "The record does not hold what the evaluator wrote. Next time give its answer with --report.")
    if verdict in ("PASS", "UNVERIFIED"):
        notes = (*notes, "Next comes the red team, if this build changes code or a contract: krun fingerprint --role red-team before it, "
                         "krun fingerprint --compare <N> after it.")
    return OpResult(data, 0 if verdict == "PASS" else 1, notes)


def _reasons_for_work(run: Run, evaluator: str, full: Iterable[Mapping]) -> list[str]:
    """Why the result is ``NEEDS_WORK``. One failed full check is enough, also when a later one passed."""
    reasons = ["the evaluator says NEEDS_WORK"] if evaluator != "PASS" else []
    if left := krun_worktree.unfinished(run):
        reasons.append(f"planned, but not merged and checked: {', '.join(left)}")
    expected = sorted(_expected(run.record["choices"]))
    for result in full:
        if result["verdict"] != PASS:
            reasons.append(f"evaluation check {result['id']} failed: {'; '.join(result['reasons'])}")
        reasons += [f"{name} is expected to be fixed, but it is {result['expectedToFix'].get(name, 'missing')} in evaluation check {result['id']}"
                    for name in expected if result["expectedToFix"].get(name) != "passed"]
    return reasons
