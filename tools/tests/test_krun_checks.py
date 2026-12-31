"""Tests for krun_checks (plan task T16): the rules of L24 as pure calls, then real runs with real Git.

The sandbox is ``fake_codex``, which confines nothing, except in the tests marked ``codex_local``. Every other module is the real one.
"""
from __future__ import annotations

import contextlib
import inspect
import json
import os
import shutil
import subprocess
import sys
import tempfile
from argparse import Namespace
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from krun_runkit import RUN_ID, SESSION, make_run, put_in_state
from krun_testkit import codex_calls, copy_run, fake_codex, make_deps, plain_git, put_text

import gate_emit
import krun_checks as kc
import krun_env
import krun_fingerprint
import krun_process
import krun_record
import krun_worktree
from krun_env import Refusal
from krun_record import BadMove, Run, open_run

posix = pytest.mark.skipif(os.name == "nt", reason="Windows unverified")

PYTEST = [sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider"]
PY = {"id": "py", "kind": "pytest", "command": PYTEST}
CONFIG = {"mode": "essential", "testRunners": [PY]}

ONE, TWO = "test_a.py::test_one", "test_a.py::test_two"
FILES = {
    ".gitignore": ".kata/\n/INTENT.md\n/kata.config\n__pycache__/\n*.local\n",
    "app.py": "def add(a, b):\n    return a + b\n",
    "two.txt": "bad\n",
    "test_a.py": (
        "from pathlib import Path\n\nfrom app import add\n\n\ndef test_one():\n    assert add(1, 2) == 3\n\n\n"
        "def test_two():\n    assert Path('two.txt').read_text() == 'ok\\n'\n"
    ),
}
ALONE = {"verify": [{"runner": "py", "args": []}]}
TASKS = {
    "T1": {"ownership": ["two.txt", "app.py", "test_a.py"], "fixes_tests": [TWO], **ALONE},
    "T2": {"ownership": ["b.txt", "test_b.py"], **ALONE},
}


def refused(code: str, *items: str):
    return pytest.raises(Refusal, check=lambda refusal: refusal.code == code and refusal.exit == 2
                         and (not items or set(items) <= set(refusal.items)))


def write(path: Path, text: str) -> None:
    put_text(path, text)


def choice(kind: str, name: str, **more) -> dict:
    return {"kind": kind, "name": name, "scope": "run", "reason": None, "shown": None, "answer": "yes", "at": "now", **more}


# --------------------------------------------------------------------------- #
# judge: every row and sentence of L24, without running anything
# --------------------------------------------------------------------------- #

OTHER = "test_a.py::test_other"
FIX, SKIP = choice("expect-fix", TWO), choice("skip-test", TWO)
PLAN = SimpleNamespace(fixes_tests={"T1": (TWO,)})
AT_INTEGRATION = {"level": "integration", "tests": {TWO: "passed"}, "verdict": "PASS"}


def judged(level: str, tests: Mapping | None, *choices: dict, task: str | None = None, exit: int | None = None, named: bool = True,
           timed_out: bool = False, history=(), start: Mapping | None = None, rest: bool = True, problems=(), **more) -> tuple[str, list[str]]:
    """One runner that names its tests, unless ``named`` is false. Its exit code follows from the tests."""
    code = int("failed" in (tests or {}).values()) if exit is None else exit
    report = {"tests": tests, "problems": list(problems), "restPassed": rest}
    exits = [{"argv": ["x"], "exit": code, "timedOut": timed_out, "named": named}]
    if level == "task" and task is None:
        task = "T1"
    return kc.judge(level, task, report, exits, start or {}, choices, PLAN, history, **more)


def passes(*args, **more) -> bool:
    verdict, reasons = judged(*args, **more)
    assert (verdict == "PASS") == (reasons == [])
    return verdict == "PASS"


JUDGED = ("starting", "task", "integration", "evaluation")


@pytest.mark.parametrize("level", JUDGED)
def test_a2_3_all_passed_is_a_pass_and_one_ordinary_failure_is_not(level):
    assert passes(level, {ONE: "passed"})
    assert passes(level, {ONE: "passed", OTHER: "skipped"})
    verdict, reasons = judged(level, {ONE: "passed", OTHER: "failed"})
    assert verdict == "FAIL" and len(reasons) == 1 and OTHER in reasons[0]


@pytest.mark.parametrize("level", JUDGED)
def test_a2_3_a_failure_without_a_named_test_fails(level):
    for code in (1, 2, 127, -9):
        assert not passes(level, None, exit=code, named=False)  # a plain command, or a build
    assert not passes(level, {ONE: "passed"}, exit=1)  # a runner that failed without naming a test
    assert not passes(level, {ONE: "passed"}, exit=2, named=False, problems=["runner py: it wrote no report"])
    assert not passes(level, {ONE: "passed"}, problems=["runner web: it wrote no report"])
    assert passes(level, None, named=False)


@pytest.mark.parametrize("level", JUDGED)
def test_a2_3_an_unnamed_failure_is_not_hidden_behind_an_allowed_one(level):
    tests, task = {ONE: "passed", TWO: "failed"}, "T2" if level == "task" else None
    report = {"tests": tests, "problems": [], "restPassed": True}
    exits = [{"exit": 1, "timedOut": False, "named": True}, {"exit": 1, "timedOut": False, "named": False}]
    assert kc.judge(level, task, report, exits, {}, [FIX], PLAN, [])[0] == "FAIL"
    if level != "evaluation":
        assert kc.judge(level, task, report, exits[:1], {}, [FIX], PLAN, [])[0] == "PASS"


@pytest.mark.parametrize("level", JUDGED)
def test_a2_3_zero_tests_and_nothing_run_fail(level):
    assert not passes(level, {})
    assert not passes(level, {ONE: "skipped"})
    assert kc.judge(level, "T1", {"tests": None, "problems": [], "restPassed": False}, [], {}, [], PLAN, [])[0] == "FAIL"


@pytest.mark.parametrize("level", JUDGED)
def test_a2_4_a_timeout_fails_whatever_the_report_says(level):
    assert not passes(level, {ONE: "passed"}, exit=0, timed_out=True)
    assert not passes(level, None, exit=0, named=False, timed_out=True)


def test_a2_3_row_1_the_task_that_fixes_a_test_must_make_it_pass():
    assert not passes("task", {ONE: "passed", TWO: "failed"}, FIX, task="T1")
    assert passes("task", {ONE: "passed", TWO: "passed"}, FIX, task="T1")


def test_a2_3_row_1_a_test_that_its_own_task_deletes_renames_or_disables_fails_the_check():
    assert not passes("task", {ONE: "passed"}, FIX, task="T1")
    assert not passes("task", {ONE: "passed", "test_a.py::test_two_renamed": "passed"}, FIX, task="T1")
    assert not passes("task", {ONE: "passed", TWO: "skipped"}, FIX, task="T1")
    assert not passes("task", None, FIX, task="T1", named=False)  # a command that names no test proves nothing about it


def test_a2_3_row_2_another_task_is_not_held_back():
    assert passes("task", {ONE: "passed", TWO: "failed"}, FIX, task="T2")
    assert passes("task", {ONE: "passed"}, FIX, task="T2")
    assert not passes("task", {ONE: "failed", TWO: "failed"}, FIX, task="T2")


def test_a2_3_row_2_integration_is_not_held_back_before_the_first_pass_there():
    assert passes("integration", {ONE: "passed", TWO: "failed"}, FIX)
    assert not passes("integration", {ONE: "failed", TWO: "failed"}, FIX)


@pytest.mark.parametrize("level", ["starting", "task", "evaluation", "mutation"])
def test_a2_3_row_2_only_an_integration_pass_makes_it_ordinary(level):
    assert passes("integration", {ONE: "passed", TWO: "failed"}, FIX, history=[{**AT_INTEGRATION, "level": level}, {"level": "hook"}])
    assert passes("integration", {ONE: "passed", TWO: "failed"}, FIX, history=[{**AT_INTEGRATION, "tests": {TWO: "failed", ONE: "passed"}}])


def test_a2_3_row_3_integration_after_it_once_passed_there():
    assert not passes("integration", {ONE: "passed", TWO: "failed"}, FIX, history=[AT_INTEGRATION])
    later = {"level": "integration", "tests": {TWO: "failed"}, "verdict": "FAIL"}
    assert not passes("integration", {ONE: "passed", TWO: "failed"}, FIX, history=[{**AT_INTEGRATION, "verdict": "FAIL"}, later])
    assert passes("integration", {ONE: "passed", TWO: "passed"}, FIX, history=[AT_INTEGRATION])


@pytest.mark.parametrize("found", [{TWO: "failed"}, {TWO: "skipped"}, {}, {"test_a.py::test_renamed": "passed"}])
def test_a2_3_row_4_at_the_evaluation_everything_but_a_pass_fails(found):
    assert not passes("evaluation", {ONE: "passed", **found}, FIX)
    assert passes("evaluation", {ONE: "passed", TWO: "passed"}, FIX)


def test_a2_3_a_selected_evaluation_may_miss_an_expected_test_but_not_fail_it():
    assert passes("evaluation", {ONE: "passed"}, FIX, partial=True)
    assert not passes("evaluation", {ONE: "passed", TWO: "failed"}, FIX, partial=True)


@pytest.mark.parametrize("level", JUDGED)
def test_a2_3_a_skip_after_expect_fix_replaces_it(level):
    assert passes(level, {ONE: "passed"}, FIX, SKIP)
    assert not passes(level, {ONE: "passed", TWO: "failed"}, FIX, SKIP)  # it was not left out


@pytest.mark.parametrize("level", JUDGED)
def test_a2_3_a_skipped_test_is_not_required_and_must_not_run(level):
    assert passes(level, {ONE: "passed"}, SKIP)
    assert passes(level, {ONE: "passed", TWO: "skipped"}, SKIP)
    assert not passes(level, {ONE: "passed", TWO: "passed"}, SKIP)
    assert not passes(level, {TWO: "skipped"}, SKIP)  # the other files must still list a test


def test_a2_3_the_starting_check_with_an_expected_test():
    assert passes("starting", {ONE: "passed", TWO: "failed"}, FIX)
    assert not passes("starting", {ONE: "passed", TWO: "failed"})


@pytest.mark.parametrize("level", ["starting", "integration", "task"])
def test_a2_3_an_allowed_failure_counts_only_when_the_rest_was_shown_to_pass(level):
    task = "T2" if level == "task" else None
    assert not passes(level, {ONE: "passed", TWO: "failed"}, FIX, task=task, rest=False)
    assert passes(level, {ONE: "passed"}, FIX, task=task, rest=False)


def test_a2_3_a_later_failure_is_ordinary_and_the_reason_says_what_it_was_at_the_start():
    def reason(before: Mapping) -> str:
        return judged("integration", {ONE: "failed"}, start={"tests": before})[1][0]
    assert "passed at the start" in reason({ONE: "passed"})
    assert "failed at the start" in reason({ONE: "failed"})
    assert reason({}) == f"{ONE} fails"
    assert "not run at the start" in reason({OTHER: "passed"}) and "not run at the start" in reason({ONE: "skipped"})
    assert judged("starting", {ONE: "failed"})[1] == [f"{ONE} fails"]


def test_a2_3_other_choices_excuse_nothing():
    for kind in ("skip-hook", "unsigned", "accept-inputs"):
        assert not passes("integration", {ONE: "passed", TWO: "failed"}, choice(kind, TWO))


def test_judge_changes_nothing_and_refuses_what_it_cannot_judge():
    given = [{ONE: "failed", TWO: "failed"}, [FIX, SKIP], [AT_INTEGRATION]]
    before = json.dumps(given)
    judged("integration", given[0], *given[1], history=given[2])
    assert json.dumps(given) == before
    report, exits = {"tests": {}, "problems": [], "restPassed": True}, [{"exit": 0, "timedOut": False, "named": True}]
    for level, task, plan in (("mutation", None, PLAN), ("hook", None, PLAN), ("task", None, PLAN), ("task", "T1", None)):
        with pytest.raises(ValueError):
            kc.judge(level, task, report, exits, {}, [], plan, [])


# --------------------------------------------------------------------------- #
# A run to check. Prepared once for each set of arguments, then copied
# --------------------------------------------------------------------------- #

_ready: dict[str, Path] = {}


@pytest.fixture(scope="module", autouse=True)
def ready_folder(tmp_path_factory):
    """Where the prepared runs lie. Making one takes dozens of Git processes, copying one takes none."""
    _ready[""] = tmp_path_factory.mktemp("ready")
    yield
    _ready.clear()


@pytest.fixture(autouse=True)
def nothing_runs(monkeypatch) -> None:
    """No program of the machine counts as a worker that is still at work."""
    monkeypatch.setattr(krun_process, "can_inspect", lambda: True)
    monkeypatch.setattr(krun_process, "list_processes", lambda: [])


class Kit:
    """One run at an integration worktree, and what a conductor does with it."""

    def __init__(self, tmp_path: Path, *choices: dict, tasks: Mapping = TASKS, host: str = "codex", files: Mapping | None = None,
                 config: Mapping = CONFIG, states: Mapping | None = None, environ: Mapping | None = None) -> None:
        self.top = Path(os.path.realpath(tmp_path))
        self.repo = self.top / "main"
        self.calls: list[tuple] = []  # what ``watch`` saw at every start of a program
        self.fake = self.top / "bin"
        path = os.pathsep.join([str(self.fake), os.environ["PATH"]])
        self.deps = make_deps(install_root=self.top / "install", run=self._run, environ={**os.environ, "PATH": path, **(environ or {})})
        self.watch: Callable[[Kit], object] | None = None
        key = json.dumps([tasks, host, files, config], sort_keys=True)
        if key not in _ready:
            _ready[key] = self._prepare(tasks, host, {**FILES, **(files or {})}, config)
        copy_run(_ready[key], self.top, RUN_ID)
        fake_codex(self.fake)
        self.integration = Path(self.record["integration"]["path"])

        def set_up(run: Run) -> None:
            run.record["choices"] += choices
            for task, state in (states or {}).items():
                put_in_state(run, task, state)
        self.do(set_up)

    def _prepare(self, tasks: Mapping, host: str, files: Mapping, config: Mapping) -> Path:
        top = Path(os.path.realpath(_ready[""])) / str(len(_ready))
        deps = make_deps(install_root=top / "install")
        repo = make_run(top, tasks, host, deps=deps, files=files, config=config).repo
        with open_run(repo, RUN_ID, SESSION, write=True, op="test", deps=deps) as run:
            krun_worktree.create_integration(run)
        return top

    def _run(self, argv, **options):
        if self.watch and "sandbox" in argv and "--probe" not in argv:
            self.calls.append(self.watch(self))
        return krun_env.DEFAULT_DEPS.run(argv, **options)

    def do(self, act: Callable, *args, deps=None, **named):
        """Call ``act(run, ...)`` as one operation. An exception keeps the record as it was last saved."""
        with open_run(self.repo, RUN_ID, SESSION, write=True, op="test", deps=deps or self.deps) as run:
            return act(run, *args, **named)

    @property
    def dir(self) -> Path:
        return self.repo / ".git" / "kata" / "runs" / RUN_ID

    @property
    def record(self) -> dict:
        return json.loads((self.dir / "record.json").read_text(encoding="utf-8"))

    @property
    def results(self) -> list[dict]:
        return [json.loads(path.read_text(encoding="utf-8")) for path in sorted((self.dir / "results").glob("*.json"), key=lambda p: int(p.stem))]

    @property
    def commit(self) -> str:
        return self.record["integration"]["commit"]

    @property
    def copies(self) -> list[dict]:
        return [item for item in self.record["items"] if item["type"] == "copy"]

    @property
    def throwaways(self) -> list[Path]:
        """Every throwaway worktree that is there."""
        return [path for path in (self.top / "install").glob("checks/*/*/*") if path.name.isdigit()]

    @property
    def started(self) -> int:
        """How many confined commands ran, without the probes."""
        return sum(call[0] == "sandbox" and "--probe" not in call for call in codex_calls(self.fake))

    def state(self, task: str = "T1") -> str:
        return self.record["tasks"].get(task, {"state": "not-started"})["state"]

    def evidence(self, name: str) -> dict:
        return json.loads((self.integration / ".kata" / name).read_text(encoding="utf-8"))

    def merge(self, files: Mapping[str, str | None], message: str = "work") -> str:
        """A new recorded integration commit, without a task."""
        for rel, text in files.items():
            if text is None:
                (self.integration / rel).unlink()
            else:
                write(self.integration / rel, text)
        plain_git(self.integration, "add", "-A")
        plain_git(self.integration, "commit", "-q", "--allow-empty", "-m", message)
        tip = plain_git(self.integration, "rev-parse", "HEAD")
        self.do(lambda run: run.record["integration"].update(commit=tip, check="pending", checkResult=None))
        return tip

    # the operations

    def integration_check(self, **more) -> krun_env.OpResult:
        return self.do(kc.op_integration_check, Namespace(), **more)

    def check(self, level: str = "evaluation", fingerprint: int | None = None, select: list[str] | None = None) -> krun_env.OpResult:
        return self.do(kc.op_check, Namespace(level=level, fingerprint=fingerprint, select=select))

    def take(self, role: str = "evaluator") -> int:
        return self.do(krun_fingerprint.take, role)

    def verdict(self, fingerprint: int, evaluator: str = "PASS", *unverified: str, report: str | None = None) -> krun_env.OpResult:
        """With every task built: the tests here are about the other reasons."""
        def built(run: Run) -> None:
            for task in krun_worktree._plan(run).tasks:
                if krun_record.task_state(run, task) == "not-started":
                    put_in_state(run, task, "merged-and-checked")
            run.save()
        self.do(built)
        return self.do(kc.op_verdict, Namespace(fingerprint=fingerprint, evaluator=evaluator, unverified=list(unverified) or None, report=report))

    def register(self, level: str, result: Path | str, task: str | None = None, fingerprint: int | None = None) -> krun_env.OpResult:
        return self.do(kc.op_record_check, Namespace(level=level, result=str(result), task=task, fingerprint=fingerprint))

    def fingerprint(self, number: int) -> dict:
        return json.loads((self.dir / "fingerprints" / f"{number}.json").read_text(encoding="utf-8"))

    def start(self, task: str = "T1", worker: str | None = None) -> Path:
        args = {"task": task, "retry": False, "continue": False, "repair": None, "worker": worker}
        return Path(self.do(krun_worktree.op_task_start, Namespace(**args)).data["path"])

    def task_check(self, task: str = "T1") -> kc.CheckResult:
        return self.do(kc.run_check, "task", task=task)


GOOD = {"two.txt": "ok\n"}


# --------------------------------------------------------------------------- #
# integration-check (L7, L21)
# --------------------------------------------------------------------------- #


@posix
def test_l21_an_integration_check_stores_the_result_moves_the_tasks_and_writes_evidence(tmp_path):
    kit = Kit(tmp_path, states={"T1": "merged-check-pending", "T2": "merged-check-failed"})
    commit = kit.merge(GOOD)
    done = kit.integration_check()
    stored = kit.results[-1]
    assert set(stored) == {"id", "level", "task", "tree", "commit", "profile", "holds", "commands", "runners", "tests", "fingerprint", "partial",
                           "notRun", "expectedToFix", "verdict", "reasons"}
    assert stored["commit"] == commit and stored["tree"] == plain_git(kit.repo, "rev-parse", f"{commit}^{{tree}}")
    assert (stored["level"], stored["task"], stored["fingerprint"], stored["partial"]) == ("integration", None, None, False)
    assert (stored["profile"], stored["holds"]) == ("workspace-write", True)
    assert stored["commands"] == [{"argv": PYTEST, "exit": 0, "timedOut": False}]
    assert stored["tests"] == {ONE: "passed", TWO: "passed"}
    (runner,) = stored["runners"]
    assert (runner["id"], runner["kind"], runner["passed"], runner["failed"], runner["skipped"]) == ("py", "pytest", 2, 0, 0)
    assert json.loads(Path(runner["report"]).read_text(encoding="utf-8"))["tests"] == stored["tests"]  # after the worktree is gone
    assert (stored["verdict"], stored["reasons"]) == ("PASS", [])
    assert "2 passed" in (kit.dir / "results" / f"{stored['id']}.log").read_text(encoding="utf-8")

    assert done.exit == 0 and done.data["tasks"] == {"T1": "merged-and-checked", "T2": "merged-and-checked"}
    assert done.data["result"]["id"] == stored["id"] and done.data["commit"] is None
    assert done.data["files"] == [".kata/RESULT.json", ".kata/footprint.json"]
    assert (kit.state("T1"), kit.state("T2")) == ("merged-and-checked", "merged-and-checked")
    assert kit.record["integration"]["check"] == "passed" and kit.record["integration"]["checkResult"] == stored["id"]


@posix
def test_l7_a_failed_check_moves_the_waiting_tasks_only(tmp_path):
    kit = Kit(tmp_path, states={"T1": "merged-check-pending", "T2": "committed"})
    done = kit.integration_check()
    assert done.exit == 1 and done.data["tasks"] == {"T1": "merged-check-failed"} and kit.state("T2") == "committed"
    assert kit.record["integration"]["check"] == "failed"
    assert done.data["result"]["failedTests"] == [TWO] and TWO in done.data["result"]["reasons"][0]
    result = kit.evidence("RESULT.json")
    assert (result["exitCode"], result["passed"], result["failed"]) == (1, 1, 1)


@posix
def test_l21_the_evidence_has_the_shape_of_gate_emit(tmp_path, monkeypatch):
    kit = Kit(tmp_path)
    commit = kit.merge({**GOOD, "b.txt": "b\n"})
    base = kit.record["start"]["commit"]
    kit.integration_check()
    ours = {name: kit.evidence(name) for name in ("RESULT.json", "footprint.json")}
    raw = (kit.integration / ".kata" / "RESULT.json").read_bytes()
    assert raw == json.dumps(ours["RESULT.json"], indent=2).encode()

    monkeypatch.chdir(kit.integration)
    footprint = [*TASKS["T1"]["ownership"], *TASKS["T2"]["ownership"]]
    gate_emit.emit_gate_artifacts("integration", "", sorted(footprint), base, commit, kit.top / "out", runners=[PY], root=kit.integration)
    theirs = {name: json.loads((kit.top / "out" / name).read_text(encoding="utf-8")) for name in ours}
    assert ours["footprint.json"] == theirs["footprint.json"] and ours["footprint.json"]["changed"] == ["b.txt", "two.txt"]
    mine, other = ours["RESULT.json"], theirs["RESULT.json"]
    assert set(mine) == set(other) and set(mine["runners"][0]) == set(other["runners"][0])
    same = ("gateName", "exitCode", "passed", "failed", "skipped", "baselineSha", "resultSha", "parsedCounts")
    assert {name: mine[name] for name in same} == {name: other[name] for name in same}


@posix
def test_the_footprint_names_a_file_that_no_task_owns(tmp_path):
    kit = Kit(tmp_path)
    kit.merge({"freeze.md": "x\n"}, "a freeze commit of Kata itself")
    plain_git(kit.integration, "checkout", "-q", "-b", "side")
    write(kit.integration / "stray.txt", "x\n")
    plain_git(kit.integration, "add", "-A")
    plain_git(kit.integration, "commit", "-q", "-m", "a task")
    plain_git(kit.integration, "checkout", "-q", f"kata/{RUN_ID}/integration")
    plain_git(kit.integration, "merge", "-q", "--no-ff", "-m", "merge", "side")
    kit.merge(GOOD)
    done = kit.integration_check()
    assert kit.evidence("footprint.json")["outOfFootprint"] == ["stray.txt"]
    assert any("stray.txt" in note for note in done.notes) and done.exit == 0


@posix
def test_b_b5_an_ignored_file_in_the_integration_worktree_changes_no_result(tmp_path):
    test = "from pathlib import Path\n\ndef test_local():\n    assert Path('help.local').exists()\n"
    kit = Kit(tmp_path, states={"T1": "merged-check-pending"})
    kit.merge({**GOOD, "test_b.py": test})
    write(kit.integration / "help.local", "x\n")
    assert kit.integration_check().exit == 1
    assert kit.results[-1]["tests"] == {ONE: "passed", TWO: "passed", "test_b.py::test_local": "failed"}
    assert kit.state() == "merged-check-failed"
    assert kit.evidence("RESULT.json")["failed"] == 1 and kit.evidence("footprint.json")["withinFootprint"]


@posix
def test_r_b5_settings_planted_above_the_worktrees_hide_no_failure(tmp_path):
    kit = Kit(tmp_path)
    write(kit.repo / ".kata" / "pytest.ini", "[pytest]\naddopts = --deselect test_a.py --ignore-glob=*\n")
    write(kit.repo / ".kata" / "conftest.py", "def pytest_collection_modifyitems(items):\n    items[:] = []\n")
    assert kit.integration_check().exit == 1 and kit.results[-1]["tests"][TWO] == "failed"


@posix
def test_r_n1_a_check_sees_no_git_variable(tmp_path):
    kit = Kit(tmp_path, environ={"GIT_DIR": "wrong", "GIT_INDEX_FILE": "wrong", "KEEP": "yes"})
    shown = kit.top / "environment.json"
    test = f"import json, os\n\ndef test_shows():\n    open({str(shown)!r}, 'w').write(json.dumps(dict(os.environ)))\n"
    kit.merge({**GOOD, "test_b.py": test})
    assert kit.integration_check().exit == 0
    seen = json.loads(shown.read_text(encoding="utf-8"))
    assert seen["KEEP"] == "yes" and not [name for name in seen if name.startswith("GIT_")]
    assert Path(seen["KATA_COPY_ROOT"]).name == "copies" and "PYTEST_ADDOPTS" not in seen


def look(kit: Kit) -> tuple:
    """What is there when a check starts: throwaway worktrees, and the copy folders in the saved record."""
    return kit.throwaways, kit.copies


@posix
def test_a12_5_a12_10_the_copy_folder_is_recorded_first_and_nothing_stays(tmp_path):
    kit = Kit(tmp_path)
    kit.merge(GOOD)
    kit.watch = look
    kit.integration_check()
    number = kit.take()
    kit.check(fingerprint=number)
    assert kit.verdict(number).exit == 0
    kit.merge({"two.txt": "bad\n"})
    kit.integration_check()
    assert len(kit.calls) == 3
    for there, copies in kit.calls:
        assert len(there) == 1 and copies[-1]["name"] == str(there[0] / ".kata" / "copies") and copies[-1]["state"] == "planned"
    assert len({there[0] for there, _ in kit.calls}) == 3  # each check has a new one
    assert kit.throwaways == [] and {item["state"] for item in kit.copies} == {"removed"}
    assert plain_git(kit.repo, "worktree", "list", "--porcelain").count("worktree ") == 2


def is_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()[:1] not in ("", "Z")


@posix
def test_a2_4_a12_10_a_timeout_fails_stops_the_group_and_leaves_nothing(tmp_path, monkeypatch):
    kit = Kit(tmp_path, states={"T1": "merged-check-pending"})
    pid = kit.top / "pid"
    test = ("import subprocess\n\ndef test_slow():\n    child = subprocess.Popen(['sleep', '300'])\n"
            f"    open({str(pid)!r}, 'w').write(str(child.pid))\n    child.wait()\n")
    kit.merge({**GOOD, "test_b.py": test})
    monkeypatch.setattr(kc, "TIMEOUT", 4.0)
    done = kit.integration_check()
    assert done.exit == 1 and "stopped after 4 seconds" in " ".join(kit.results[-1]["reasons"])
    assert kit.results[-1]["commands"][0]["timedOut"] and kit.state() == "merged-check-failed"
    assert not is_alive(int(pid.read_text()))
    assert kit.throwaways == []
    result = kit.evidence("RESULT.json")
    assert result["exitCode"] != 0 and result["runners"][0]["timedOut"]


def test_a2_4_the_limit_is_1800_seconds():
    assert kc.TIMEOUT == 1800


@posix
def test_l19_a_throwaway_from_a_crash_is_not_joined_by_a_second_one(tmp_path):
    kit = Kit(tmp_path)
    kit.do(lambda run: krun_worktree._make_worktree(run, krun_env.outside_folder(run.repo, run.dir.name, "checks", run.deps) / "1",
                                                    kit.commit, "throwaway: a check"))
    with refused("throwaway-exists"):
        kit.integration_check()
    assert len(kit.throwaways) == 1 and kit.results == []


@posix
def test_fault_check_recorded_comes_after_the_result_and_before_the_moves(tmp_path):
    kit = Kit(tmp_path, states={"T1": "merged-check-pending"})
    seen = []

    def fault(name: str) -> None:
        if name == "check-recorded":
            seen.append((len(kit.results), kit.state(), kit.throwaways))
            raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        kit.integration_check(deps=make_deps(install_root=kit.top / "install", environ=kit.deps.environ, fault=fault))
    assert seen == [(1, "merged-check-pending", [])] and kit.state() == "merged-check-pending"


@posix
def test_l21_a_branch_that_something_else_moved_is_refused(tmp_path):
    kit = Kit(tmp_path)
    plain_git(kit.integration, "commit", "-q", "--allow-empty", "-m", "by hand")
    with refused("integration-moved"):
        kit.integration_check()
    assert kit.started == 0


# --------------------------------------------------------------------------- #
# What runs (L21, L43)
# --------------------------------------------------------------------------- #


@posix
def test_b_b6_the_live_config_is_not_used_until_it_is_accepted(tmp_path):
    kit = Kit(tmp_path)
    kit.merge(GOOD)
    live = {"mode": "essential", "target": {"baselineGate": "exit 7"}}
    write(kit.repo / "kata.config", json.dumps(live))
    assert kit.integration_check().exit == 0 and kit.results[-1]["commands"][0]["argv"] == PYTEST
    shown = kit.do(krun_fingerprint.compare_inputs).sha256
    kit.do(krun_record.op_choice, Namespace(kind="accept-inputs", name=None, scope=None, answer="yes, use it", reason=None, shown=shown))
    assert kit.integration_check().exit == 1
    assert kit.results[-1]["commands"] == [{"argv": ["/bin/sh", "-c", "exit 7"], "exit": 7, "timedOut": False}]


@posix
def test_the_baseline_gate_decides_by_its_exit_code_when_no_runner_is_declared(tmp_path):
    kit = Kit(tmp_path, config={"mode": "essential", "target": {"baselineGate": "test -f app.py && echo 3 passed"}})
    assert kit.integration_check().exit == 0
    assert kit.results[-1]["tests"] == {} and kit.results[-1]["runners"] == []
    result = kit.evidence("RESULT.json")
    assert (result["exitCode"], result["passed"], result["parsedCounts"]) == (0, 3, True) and "runners" not in result
    kit.merge({"app.py": None})
    assert kit.integration_check().exit == 1 and kit.evidence("RESULT.json")["exitCode"] == 1


@posix
def test_a_project_without_any_check_is_refused(tmp_path):
    kit = Kit(tmp_path, config={"mode": "essential"})
    with refused("no-checks"):
        kit.integration_check()
    assert kit.throwaways == [] and kit.results == []


@posix
def test_every_declared_runner_runs_and_one_failure_is_enough(tmp_path):
    lint = {"id": "lint", "kind": "other", "command": "exit 3"}
    kit = Kit(tmp_path, config={"mode": "essential", "testRunners": [lint, PY]})
    kit.merge(GOOD)
    assert kit.integration_check().exit == 1
    stored = kit.results[-1]
    assert [command["exit"] for command in stored["commands"]] == [3, 0]
    assert stored["runners"][0] == {"id": "lint", "kind": "other", "report": None, "passed": None, "failed": None, "skipped": None}
    assert [entry["exitCode"] for entry in kit.evidence("RESULT.json")["runners"]] == [3, 0]


@posix
@pytest.mark.parametrize(("command", "word"), [
    ([sys.executable, "-c", "pass"], "no report"),
    ([*PYTEST, "-k", "nothing_like_this"], "exit code 5"),
])
def test_a2_3_a_runner_without_a_usable_report_or_without_tests_fails(tmp_path, command, word):
    kit = Kit(tmp_path, config={"mode": "essential", "testRunners": [{**PY, "command": command}]})
    kit.merge(GOOD)
    assert kit.integration_check().exit == 1 and word in " ".join(kit.results[-1]["reasons"])
    assert kit.evidence("RESULT.json")["exitCode"] != 0


@posix
def test_an_old_report_in_a_task_worktree_does_not_count(tmp_path):
    kit = Kit(tmp_path, config={"mode": "essential", "testRunners": [{**PY, "command": [sys.executable, "-c", "pass"]}]})
    path = kit.start("T2")
    write(path / ".kata" / "reports" / "py.json", json.dumps({"tests": {ONE: "passed"}, "errors": [], "passed": 1, "failed": 0, "skipped": 0}))
    assert kit.task_check("T2").verdict == "FAIL"


@posix
def test_l33_a_report_folder_that_is_a_link_is_refused(tmp_path):
    kit = Kit(tmp_path)
    path = kit.start("T2")
    outside = kit.top / "elsewhere"
    outside.mkdir()
    write(outside / "py.json", "mine")
    (path / ".kata").mkdir(exist_ok=True)
    (path / ".kata" / "reports").symlink_to(outside)
    with pytest.raises(Refusal):
        kit.task_check("T2")
    assert (outside / "py.json").read_text(encoding="utf-8") == "mine" and kit.results == []


# --------------------------------------------------------------------------- #
# Task checks, skips and expected tests, with real runs (L24)
# --------------------------------------------------------------------------- #


@posix
def test_a2_3_task_checks_with_an_expected_test(tmp_path):
    kit = Kit(tmp_path, FIX)
    one, two = kit.start("T1"), kit.start("T2")
    other = kit.task_check("T2")  # another task: shown, does not block
    assert other.verdict == "PASS" and other.expectedToFix == {TWO: "failed"}
    assert (other.task, other.commit) == ("T2", None) and other.tree == plain_git(two, "rev-parse", "HEAD^{tree}")
    assert len(other.commands) == 2  # the second run shows that the rest passes

    fixing = kit.task_check("T1")
    assert fixing.verdict == "FAIL" and fixing.expectedToFix == {TWO: "failed"} and len(fixing.commands) == 1
    write(one / "two.txt", "ok\n")
    assert kit.task_check("T1").verdict == "PASS"
    good = (one / "test_a.py").read_text(encoding="utf-8")
    disabled = good.replace("def test_two", "import pytest\n\n\n@pytest.mark.skip\ndef test_two")
    for changed in (good.replace("def test_two", "def test_2"), good.split("def test_two")[0], disabled):
        write(one / "test_a.py", changed)
        result = kit.task_check("T1")
        assert result.verdict == "FAIL" and result.expectedToFix == {TWO: "missing"}
    assert kit.state("T1") == "running"  # run_check itself moves nothing
    assert [item["state"] for item in kit.copies] == ["removed"] * len(kit.results)


@posix
def test_a2_3_a_runner_that_stops_early_hides_nothing_behind_an_expected_test(tmp_path):
    """``-x`` stops at the allowed failure, so another broken test is never reached and never reported."""
    kit = Kit(tmp_path, FIX, config={"mode": "essential", "testRunners": [{**PY, "command": [*PYTEST, "-x"]}]})
    kit.merge({"test_b.py": "def test_broken():\n    assert False\n"})
    assert kit.integration_check().exit == 1
    stored = kit.results[-1]
    assert stored["tests"]["test_b.py::test_broken"] == "failed" and "test_b.py::test_broken" in " ".join(stored["reasons"])
    kit.merge({"test_b.py": "def test_broken():\n    pass\n"})
    assert kit.integration_check().exit == 0
    result = kit.evidence("RESULT.json")
    assert result["exitCode"] == 1 and (result["passed"], result["failed"]) == (2, 1)  # the truth, though it does not block


@posix
def test_a2_3_two_expected_tests_and_a_runner_that_stops_early(tmp_path):
    second = "test_b.py::test_later"
    tasks = {**TASKS, "T2": {"ownership": ["b.txt", "test_b.py"], "fixes_tests": [second], **ALONE}}
    files = {"test_b.py": "def test_later():\n    assert 0\n", "test_c.py": "def test_c():\n    pass\n"}
    kit = Kit(tmp_path, FIX, choice("expect-fix", second), tasks=tasks, files=files,
              config={"mode": "essential", "testRunners": [{**PY, "command": [*PYTEST, "-x"]}]})
    assert kit.integration_check().exit == 0 and len(kit.results[-1]["commands"]) == 3
    assert kit.results[-1]["tests"] == {ONE: "passed", TWO: "failed", second: "failed", "test_c.py::test_c": "passed"}
    kit.merge({"test_c.py": "def test_c():\n    assert 0\n"})
    assert kit.integration_check().exit == 1


@posix
def test_a2_3_an_exit_code_that_another_plugin_raises_is_not_excused(tmp_path):
    hook = "def pytest_sessionfinish(session):\n    session.exitstatus = 1\n"
    kit = Kit(tmp_path, FIX, files={"conftest.py": hook})
    assert kit.integration_check().exit == 1 and kit.results[-1]["tests"] == {ONE: "passed", TWO: "failed"}


@posix
def test_a2_3_an_expected_test_alone_in_the_project(tmp_path):
    alone = "from pathlib import Path\n\n\ndef test_two():\n    assert Path('two.txt').read_text() == 'ok\\n'\n"
    kit = Kit(tmp_path, FIX, files={"test_a.py": alone})
    assert kit.integration_check().exit == 0 and kit.results[-1]["expectedToFix"] == {TWO: "failed"}


@posix
def test_a2_3_expected_until_it_passed_at_integration_and_needed_at_the_evaluation(tmp_path):
    kit = Kit(tmp_path, FIX, states={"T1": "merged-check-pending"})
    assert kit.integration_check().exit == 0  # it never passed there
    number = kit.take()
    assert kit.check(fingerprint=number).exit == 1
    done = kit.verdict(number)
    assert done.data["verdict"] == "NEEDS_WORK" and any(TWO in reason for reason in done.data["reasons"])
    kit.merge(GOOD)
    assert kit.integration_check().exit == 0 and kit.results[-1]["expectedToFix"] == {TWO: "passed"}
    kit.merge({"two.txt": "bad\n"})
    assert kit.integration_check().exit == 1


@posix
def test_a2_3_a_skipped_test_is_left_out_and_always_named(tmp_path):
    kit = Kit(tmp_path, FIX, SKIP)
    assert kit.integration_check().exit == 0
    number = kit.take()
    assert kit.check(fingerprint=number).exit == 0
    for stored in kit.results:
        assert stored["tests"] == {ONE: "passed"} and stored["notRun"] == [TWO] and stored["expectedToFix"] == {}
    assert kit.verdict(number).data["notRun"] == [TWO]


@posix
def test_a2_3_all_tests_of_a_file_skipped(tmp_path):
    names = ["test_b.py::test_x", "test_b.py::test_y"]
    kit = Kit(tmp_path, *(choice("skip-test", name) for name in names))
    kit.merge({**GOOD, "test_b.py": "def test_x():\n    assert 0\n\ndef test_y():\n    assert 0\n"})
    assert kit.integration_check().exit == 0 and kit.results[-1]["tests"] == {ONE: "passed", TWO: "passed"}
    only = Kit(tmp_path / "only", *(choice("skip-test", name) for name in (ONE, TWO)))
    assert only.integration_check().exit == 1  # no other file lists a test


@posix
def test_a2_3_a_later_skip_can_name_a_test_of_a_stored_check_and_not_unattended(tmp_path):
    kit = Kit(tmp_path, FIX)
    path = kit.start("T1")
    assert kit.task_check("T1").verdict == "FAIL"
    skip = Namespace(kind="skip-test", name=TWO, scope="run", answer="skip it", reason="fix-limit", shown=None)
    kit.do(lambda run: run.record.update(attended=False))
    with refused("unattended"):
        kit.do(krun_record.op_choice, skip)
    assert kit.task_check("T1").verdict == "FAIL"
    kit.do(lambda run: run.record.update(attended=True))
    kit.do(krun_record.op_choice, skip)
    result = kit.task_check("T1")
    assert result.verdict == "PASS" and result.notRun == [TWO] and path.exists()
    assert [one["kind"] for one in kit.record["choices"]] == ["expect-fix", "skip-test"]  # both stay in the record


@posix
def test_a_skip_goes_to_the_runner_that_listed_the_test(tmp_path):
    """Another runner of the same folder would find no test for it, which counts as a failure."""
    unit = {"id": "unit", "kind": "vitest", "command": ["vitest"], "cwd": "web"}
    kit = Kit(tmp_path, config={"mode": "essential", "testRunners": [unit, {**unit, "id": "e2e"}]})
    listed, new = "web/a.test.ts::x", "web/b.test.ts::y"

    def skips(run: Run, id: str, *args: str) -> set[str]:
        report = run.dir / "results" / "reports" / "x" / "unit.json"
        write(report, json.dumps({"tests": {listed: "failed"}}))
        history = [{"level": "hook"}, {"runners": [{"id": "unit", "report": str(report)}, {"id": "gone", "report": str(report)}]}]
        checker = kc._Checker(run, kit.integration, history, [])
        return checker.skips_for({**unit, "id": id, "args": list(args)}, [listed, new])
    write(kit.integration / "web" / "b.test.ts", "")
    assert kit.do(skips, "unit") == {listed, new} and kit.do(skips, "e2e") == {new}
    assert kit.do(skips, "unit", "web/b.test.ts") == {new} and kit.do(skips, "unit", "web", "-v") == {listed, new}


@posix
def test_two_runners_with_a_skip(tmp_path):
    web = {**PY, "id": "web", "cwd": "web"}
    files = {"web/test_w.py": "def test_w():\n    pass\n"}
    kit = Kit(tmp_path, files=files, config={"mode": "essential", "testRunners": [{**PY, "command": [*PYTEST, "test_a.py"]}, web]})
    kit.integration_check()
    seen = kit.do(lambda run: kc._known_runners(run, krun_record.results(run)))
    assert seen[TWO] == {"py"} and list(kit.results[-1]["tests"].values()).count("passed") == 2
    kit.do(lambda run: run.record["choices"].append(SKIP))
    assert kit.integration_check().exit == 0


@posix
def test_l8_verify_runs_the_runner_with_its_arguments_and_plain_commands(tmp_path):
    tasks = {**TASKS, "T2": {"ownership": ["b.txt"], "verify": [{"runner": "py", "args": [ONE]}, {"command": "test -f b.txt"}]}}
    kit = Kit(tmp_path, tasks=tasks)
    path = kit.start("T2")
    first = kit.task_check("T2")
    assert first.verdict == "FAIL" and first.tests == {ONE: "passed"} and [one["exit"] for one in first.commands] == [0, 1]
    write(path / "b.txt", "b\n")
    assert kit.task_check("T2").verdict == "PASS"
    with refused("not-started"):
        kit.task_check("T1")


@posix
def test_l8_a_path_in_verify_starts_at_the_project_also_for_a_runner_with_a_folder(tmp_path):
    web = {**PY, "id": "web", "cwd": "web"}
    tasks = {"T1": {"ownership": ["web"], "verify": [{"runner": "web", "args": ["web/test_w.py::test_w", "-v"]}]}}
    files = {"web/test_w.py": "def test_w():\n    pass\n\ndef test_other():\n    assert 0\n"}
    kit = Kit(tmp_path, tasks=tasks, files=files, config={"mode": "essential", "testRunners": [web]})
    kit.start("T1")
    result = kit.task_check("T1")
    assert result.verdict == "PASS" and list(result.tests.values()) == ["passed"]


@posix
def test_l8_a_runner_that_the_config_does_not_declare_is_refused(tmp_path):
    tasks = {"T1": {"ownership": ["a"], "verify": [{"runner": "web", "args": []}]}}
    kit = Kit(tmp_path, tasks=tasks)
    kit.start("T1")
    with refused("unknown-runner", "web"):
        kit.task_check("T1")
    assert [item["state"] for item in kit.copies] == ["removed"]


@posix
def test_negative_a_workers_own_test_run_changes_nothing_in_the_record(tmp_path):
    kit = Kit(tmp_path, FIX)
    path = kit.start("T1")
    write(path / "two.txt", "ok\n")
    before = {place: place.read_bytes() for place in kit.dir.rglob("*") if place.is_file()}
    assert subprocess.run(PYTEST, cwd=path, capture_output=True, check=False).returncode == 0
    assert {place: place.read_bytes() for place in kit.dir.rglob("*") if place.is_file()} == before


@posix
def test_the_starting_check_runs_in_the_prepared_folder(tmp_path):
    kit = Kit(tmp_path)
    ran = []
    kit.deps = make_deps(install_root=kit.top / "install", environ=kit.deps.environ,
                         run=lambda argv, **options: ran.append(argv) or krun_env.DEFAULT_DEPS.run(argv, **options))

    def start(run: Run) -> kc.CheckResult:
        with kc.prepared(run, "starting check", run.record["start"]["commit"]) as root:
            assert root.is_relative_to(kit.top / "install") and run.record["sandbox"]["profile"] == "workspace-write"
            return kc.run_check(run, "starting", root=root)
    result = kit.do(start)
    assert result.verdict == "FAIL" and result.reasons == [f"{TWO} fails"] and result.commit == kit.record["start"]["commit"]
    assert result.fingerprint is None and result.task is None and kit.throwaways == []
    # nothing of the project ever runs outside the sandbox, so there is nothing to compare with
    assert ran and {argv[0] for argv in ran} == {str(kit.fake / "codex")}
    assert "outside the sandbox" not in json.dumps(kit.results)


@posix
def test_prepared_gives_the_first_error_and_leaves_no_folder(tmp_path):
    kit = Kit(tmp_path)

    def fail(run: Run) -> None:
        with kc.prepared(run, "x", run.record["start"]["commit"]) as root:
            write(root / ".kata" / "copies" / "left" / "file", "x")
            raise RuntimeError("mine")
    with pytest.raises(RuntimeError, match="mine"):
        kit.do(fail)
    assert kit.throwaways == [] and [item["state"] for item in kit.copies] == ["removed"]


@posix
def test_a_copy_that_stays_in_a_task_worktree_stays_recorded(tmp_path):
    kit = Kit(tmp_path, tasks={"T1": {"ownership": ["a"], "verify": [{"command": "mkdir -p \"$KATA_COPY_ROOT/left\""}]}})
    path = kit.start("T1")
    assert kit.task_check("T1").verdict == "PASS"
    assert [(item["name"], item["state"]) for item in kit.copies] == [(str(path / ".kata" / "copies"), "created")]


def test_run_check_takes_only_the_arguments_of_its_level():
    run = SimpleNamespace(deps=None)
    wrong = [("task", {}), ("starting", {}), ("evaluation", {}), ("mutation", {}), ("hook", {}), ("integration", {"task": "T1"}),
             ("integration", {"fingerprint": 1}), ("integration", {"select": ["a"]}), ("task", {"task": "T1", "root": "/x"})]
    for level, given in wrong:
        with pytest.raises(ValueError):
            kc.run_check(run, level, **given)


@posix
def test_am_104_a_weak_sandbox_is_told_and_used(tmp_path):
    kit = Kit(tmp_path)
    fake_codex(kit.fake, probe="weak")
    kit.merge(GOOD)
    done = kit.integration_check()
    assert done.exit == 0 and kit.results[-1]["holds"] is False
    assert len(done.notes) == len(set(done.notes)) and any("to hold in full" in note for note in done.notes)
    kit.start("T1")
    notes: list[str] = []
    kit.do(kc.run_check, "task", task="T1", notes=notes)
    assert any("to hold in full" in note for note in notes)


@posix
def test_no_check_runs_when_the_sandbox_cannot_start(tmp_path):
    kit = Kit(tmp_path)
    fake_codex(kit.fake, probe="broken")
    with refused("sandbox-unusable"):
        kit.integration_check()
    assert kit.started == 0 and kit.throwaways == [] and kit.results == []


# --------------------------------------------------------------------------- #
# The tree of a worktree's files
# --------------------------------------------------------------------------- #


@posix
def test_tree_of_is_the_tree_that_a_commit_would_have(tmp_path):
    kit = Kit(tmp_path)
    path = kit.start("T1")
    tree = lambda extra=(): kit.do(kc.tree_of, path, extra)  # noqa: E731
    head = plain_git(path, "rev-parse", "HEAD^{tree}")
    assert tree() == head
    write(path / "app.py", "x = 1\n")
    write(path / "sub" / "new file.txt", "new\n")
    (path / "two.txt").unlink()
    write(path / "seen.local", "ignored\n")
    write(path / ".kata" / "reports" / "x.json", "{}")
    write(path / "kata.graph.json", "{}")
    status = plain_git(path, "status", "--porcelain")
    first = tree()
    assert plain_git(path, "status", "--porcelain") == status  # the index is untouched
    assert not list(kit.dir.glob("index-*"))
    listed = plain_git(path, "ls-tree", "-r", "--name-only", first).splitlines()
    assert "sub/new file.txt" in listed and not {"two.txt", "seen.local", "kata.graph.json"} & set(listed)
    assert "seen.local" in plain_git(path, "ls-tree", "-r", "--name-only", tree(["seen.local"]))
    plain_git(path, "add", "app.py", "sub", "two.txt")
    assert tree() == first
    plain_git(path, "commit", "-q", "-m", "work")
    assert tree() == first == plain_git(path, "rev-parse", "HEAD^{tree}")
    write(path / "app.py", "x = 2\n")
    assert tree() != first


# --------------------------------------------------------------------------- #
# Evaluation checks and the overall result (L18, L24)
# --------------------------------------------------------------------------- #


@posix
def test_a6_3_an_evaluation_check_after_a_temporary_edit_is_refused_and_nothing_runs(tmp_path):
    kit = Kit(tmp_path)
    kit.merge(GOOD)
    number = kit.take()
    write(kit.integration / "app.py", "broken\n")
    with refused("fingerprint-mismatch", "app.py"):
        kit.check(fingerprint=number)
    assert kit.started == 0 and kit.results == [] and kit.fingerprint(number)["state"] == "open"
    plain_git(kit.integration, "checkout", "--", "app.py")
    assert kit.check(fingerprint=number).exit == 0
    with refused("bad-arguments"):
        kit.check()
    helper = kit.take("researcher")
    with refused("not-a-judge"):
        kit.check(fingerprint=helper)


@posix
def test_the_whole_way_with_every_real_module(tmp_path):
    """take, evaluation check and verdict; then a planted change, a void verdict and the restored worktree."""
    kit = Kit(tmp_path, FIX)
    path = kit.start("T1")
    write(path / "two.txt", "ok\n")
    plain_git(path, "commit", "-q", "-am", "work")
    tip = plain_git(path, "rev-parse", "HEAD")

    def committed(run: Run) -> None:
        run.record["tasks"]["T1"]["attempts"][-1].update(tip=tip, stop="reported")
        for state in ("unverified", "verified-uncommitted", "committed"):
            krun_record.move(run, "T1", state)
    kit.do(committed)
    kit.do(krun_worktree.op_integrate, Namespace(task="T1"))
    assert kit.state() == "merged-check-pending"
    assert kit.integration_check().data["tasks"] == {"T1": "merged-and-checked"}

    first = kit.take()
    assert kit.check(fingerprint=first).exit == 0
    done = kit.verdict(first)
    assert done.exit == 0 and done.data["verdict"] == "PASS" and done.data["reasons"] == []
    assert kit.fingerprint(first)["state"] == "matched"

    second = kit.take()
    assert kit.check(fingerprint=second).exit == 0
    evidence = (kit.integration / ".kata" / "RESULT.json").read_bytes()
    write(kit.integration / "app.py", "def add(a, b):\n    return 3\n")
    write(kit.integration / ".kata" / "RESULT.json", "{}")
    done = kit.verdict(second)
    assert done.exit == 1 and done.data["verdict"] == "void" and done.data["then"] == "again"
    assert done.data["changed"] == {"integration": ["app.py"], "evidence": ["RESULT.json"]}
    assert (kit.dir / done.data["diff"] / "difference.json").exists()
    kit.do(krun_worktree.op_restore_integration, Namespace(fingerprint=second))
    assert plain_git(kit.integration, "status", "--porcelain") == ""
    assert (kit.integration / ".kata" / "RESULT.json").read_bytes() == evidence

    third = kit.take()
    assert kit.check(fingerprint=third).exit == 0 and kit.verdict(third).data["verdict"] == "PASS"


@pytest.fixture
def ready(tmp_path) -> Kit:
    """A run with an open evaluator's fingerprint. Results are stored by hand, as ``run_check`` stores them."""
    kit = Kit(tmp_path, FIX)
    kit.number = kit.take()
    return kit


def store(kit: Kit, number: int | None = None, **more) -> int:
    known = {"level": "evaluation", "task": None, "tree": "t", "commit": kit.commit, "profile": "workspace-write", "holds": True, "commands": [], "runners": [],
             "tests": {ONE: "passed", TWO: "passed"}, "fingerprint": number or kit.number, "partial": False, "notRun": [],
             "expectedToFix": {TWO: "passed"}, "verdict": "PASS", "reasons": []}
    return kit.do(krun_record.add_result, {**known, **more}, "")


@posix
@pytest.mark.parametrize("stored", [
    None,
    {"partial": True},
    {"number": 7},
    {"commit": "0" * 40},
    {"level": "integration"},
    {"level": "mutation"},
], ids=["nothing", "partial", "another fingerprint", "an older commit", "integration", "mutation"])
def test_b_b9_verdict_is_refused_without_a_full_check_and_the_fingerprint_stays_open(ready, stored):
    if stored is not None:
        store(ready, **stored)
    for evaluator, unverified in (("PASS", ()), ("NEEDS_WORK", ()), ("PASS", ("A1",))):
        with refused("no-evaluation-check"):
            ready.verdict(ready.number, evaluator, *unverified)
    assert ready.fingerprint(ready.number)["state"] == "open"
    store(ready)
    assert ready.verdict(ready.number).data["verdict"] == "PASS"


@posix
def test_b_b9_r_n9_one_failed_full_check_is_enough_also_when_a_later_one_passed(ready):
    store(ready, verdict="FAIL", reasons=["test x fails"])
    store(ready)
    done = ready.verdict(ready.number)
    assert done.data["verdict"] == "NEEDS_WORK" and done.exit == 1 and "test x fails" in " ".join(done.data["reasons"])
    assert ready.fingerprint(ready.number)["state"] == "matched"


@posix
def test_l24_a_planned_task_that_is_not_built_is_needs_work(ready):
    store(ready)
    ready.do(lambda run: (put_in_state(run, "T1", "merged-and-checked"), put_in_state(run, "T2", "parked"), run.save()))
    done = ready.do(kc.op_verdict, Namespace(fingerprint=ready.number, evaluator="PASS", unverified=None))
    assert (done.exit, done.data["verdict"]) == (1, "NEEDS_WORK") and done.data["reasons"] == ["planned, but not merged and checked: T2 (parked)"]


@posix
@pytest.mark.parametrize("host", ["codex", "claude"])
def test_l24_the_evaluators_words_stay_in_the_record_of_each_round(tmp_path, host):
    """Whatever the numbers say: the red team, the repair and the report need what the evaluator wrote."""
    kit = Kit(tmp_path, host=host)
    words = kit.integration / ".kata" / "reports" / "evaluation" / "evaluator.md"
    for text in ("AC-2 is not met: roman(4) is IIII\n", "Now it is met. \u00e9\n"):
        number = kit.take()
        store(kit, number, tests={}, expectedToFix={})
        write(words, text)  # it is no evidence, so writing it does not void the evaluation
        done = kit.verdict(number, "NEEDS_WORK", report=str(words))
        assert done.data["verdict"] == "NEEDS_WORK" and done.data["report"] == f"fingerprints/{number}.md" == kit.fingerprint(number)["verdict"]["report"]
        assert (kit.dir / done.data["report"]).read_bytes() == text.encode()
    assert len(list((kit.dir / "fingerprints").glob("*.md"))) == 2
    assert kit.do(krun_record.last_verdict)["verdict"] == "NEEDS_WORK"


@posix
def test_l24_a_void_evaluation_keeps_its_report_too(ready):
    """Also when the evaluator moved the branch: then nothing but the report says what it did."""
    store(ready)
    write(ready.repo / ".kata" / "evaluator.md", "I fixed it myself.\n")
    plain_git(ready.integration, "commit", "-q", "--allow-empty", "-m", "x")
    done = ready.verdict(ready.number, report=".kata/evaluator.md")
    assert done.data["verdict"] == "void" and (ready.dir / done.data["report"]).read_text(encoding="utf-8") == "I fixed it myself.\n"


@posix
def test_l24_a_report_that_cannot_be_read_leaves_the_evaluation_open(ready):
    store(ready)
    write(ready.top / "outside.md", "x\n")
    write(ready.repo / ".kata" / "empty.md", " \n")
    for source, code in ((ready.top / "outside.md", "outside-project"), (".kata/missing.md", "file-missing"), (".kata/empty.md", "empty-report")):
        with refused(code):
            ready.verdict(ready.number, report=str(source))
    (ready.repo / ".kata" / "link.md").symlink_to(ready.top / "outside.md")
    with pytest.raises(Refusal):
        ready.verdict(ready.number, report=".kata/link.md")
    assert ready.fingerprint(ready.number)["state"] == "open" and not list((ready.dir / "fingerprints").glob("*.md"))
    done = ready.verdict(ready.number)
    assert done.data["verdict"] == "PASS" and done.data["report"] is None and any("--report" in note for note in done.notes)


def test_a_failed_partial_check_does_not_decide(ready):
    store(ready, partial=True, verdict="FAIL", reasons=["x"])
    store(ready)
    assert ready.verdict(ready.number).data["verdict"] == "PASS"


@posix
@pytest.mark.parametrize("found", [{TWO: "failed"}, {TWO: "missing"}, {}])
def test_a2_3_verdict_needs_every_expected_test_to_pass(ready, found):
    store(ready, expectedToFix=found)  # whatever verdict the check itself got
    store(ready)
    assert ready.verdict(ready.number).data["verdict"] == "NEEDS_WORK"


@posix
def test_the_evaluators_no_is_final(ready):
    store(ready)
    done = ready.verdict(ready.number, "NEEDS_WORK", "A1")
    assert done.data["verdict"] == "NEEDS_WORK" and done.exit == 1 and done.data["unverified"] == ["A1"]


@posix
def test_a6_5_unverified_never_becomes_a_pass(ready):
    store(ready, tests={ONE: "passed", OTHER: "skipped"}, notRun=[TWO])
    done = ready.verdict(ready.number, "PASS", "A2.3", "A2.4")
    assert done.data["verdict"] == "UNVERIFIED" and done.exit == 1
    assert done.data["unverified"] == ["A2.3", "A2.4"] and all(name in " ".join(done.data["reasons"]) for name in ("A2.3", "A2.4"))
    assert done.data["skippedTests"] == [OTHER] and done.data["notRun"] == [TWO]
    with refused("fingerprint-closed"):  # no second try with other words
        ready.verdict(ready.number, "PASS")


@posix
@pytest.mark.parametrize("kind", ["PASS", "FAIL", None])
def test_verdict_void_comes_before_everything_else(ready, kind):
    if kind:
        store(ready, verdict=kind, reasons=[] if kind == "PASS" else ["x"])
    write(ready.integration / "stray.txt", "x\n")
    done = ready.verdict(ready.number, "NEEDS_WORK", "A1")
    assert done.data["verdict"] == "void" and done.exit == 1 and "stray.txt" in " ".join(done.data["reasons"])
    assert ready.fingerprint(ready.number)["state"] == "void"


@posix
def test_no_pass_without_an_evaluation_when_a_change_is_gone_at_the_second_look(ready, monkeypatch):
    real = krun_fingerprint.compare
    monkeypatch.setattr(krun_fingerprint, "compare", lambda run, number: replace(real(run, number), matched=False))
    done = ready.verdict(ready.number)
    assert done.data["verdict"] == "NEEDS_WORK" and done.exit == 1 and "no full evaluation check" in " ".join(done.data["reasons"])


@posix
def test_verdict_void_when_the_change_comes_between_the_two_looks(ready, monkeypatch):
    store(ready)
    settle = krun_fingerprint.settle

    def late(run: Run, number: int):
        write(ready.integration / "stray.txt", "x\n")
        return settle(run, number)
    monkeypatch.setattr(krun_fingerprint, "settle", late)
    assert ready.verdict(ready.number).data["verdict"] == "void"


@posix
def test_verdict_reports_a_change_in_main_and_an_input_without_mixing_them(ready):
    store(ready)
    write(ready.repo / "notes.txt", "mine\n")
    done = ready.verdict(ready.number)
    assert done.data["verdict"] == "PASS" and done.data["changed"] == {"main": ["notes.txt"]}
    again = ready.take()
    store(ready, again)
    write(ready.repo / "notes.txt", "mine again\n")
    write(ready.repo / "INTENT.md", "other\n")
    done = ready.verdict(again)
    assert done.data["verdict"] == "void" and done.data["then"] == "operator" and done.data["shown"]
    assert "notes.txt" not in " ".join(done.data["reasons"])


@posix
def test_the_second_mismatch_in_a_row_names_its_question(ready):
    for number in (ready.number, None):
        number = number or ready.take()
        write(ready.integration / "stray.txt", "x\n")
        done = ready.verdict(number)
        (ready.integration / "stray.txt").unlink()
    assert done.data["then"] == "stop" and done.data["question"] == ready.record["questions"][-1]["id"]


@posix
def test_am_110_a_report_that_would_void_the_evaluation_is_refused_first(ready):
    store(ready)
    for name in ("report.md", "docs/report.md"):
        write(ready.integration / name, "fine\n")
        with refused("report-place"):
            ready.verdict(ready.number, report=str(ready.integration / name))
        (ready.integration / name).unlink()
    assert ready.fingerprint(ready.number)["state"] == "open"
    write(ready.integration / ".kata" / "reports" / "evaluation" / "evaluator.md", "fine\n")
    assert ready.verdict(ready.number, report=str(ready.integration / ".kata/reports/evaluation/evaluator.md")).data["verdict"] == "PASS"


@posix
def test_am_108_a_good_verdict_names_the_red_team_as_the_next_step(ready):
    store(ready)
    done = ready.verdict(ready.number, "NEEDS_WORK")
    assert not any("red team" in note for note in done.notes)
    number = ready.take()
    store(ready, number)
    assert any("krun fingerprint --role red-team" in note for note in ready.verdict(number).notes)


@posix
def test_verdict_takes_only_an_evaluator_and_only_its_two_words(ready):
    red = ready.take("red-team")
    store(ready, red)
    with refused("not-an-evaluator"):
        ready.verdict(red)
    store(ready)
    for word in ("pass", "UNVERIFIED", "", None):
        with refused("bad-arguments"):
            ready.verdict(ready.number, word)
    with refused("bad-arguments"):
        ready.verdict(None)
    with refused("no-fingerprint"):
        ready.verdict(99)
    assert ready.fingerprint(ready.number)["state"] == "open"


@posix
def test_select_makes_a_partial_result(tmp_path):
    kit = Kit(tmp_path)
    kit.merge({"test_b.py": "def test_b():\n    pass\n"})
    number = kit.take()
    assert kit.check(fingerprint=number, select=[ONE, "test_b.py"]).exit == 0  # test_two still fails
    stored = kit.results[-1]
    assert stored["partial"] and stored["tests"] == {ONE: "passed", "test_b.py::test_b": "passed"}
    with refused("no-evaluation-check"):
        kit.verdict(number)
    before = len(kit.results)
    for name in ("missing.py", "app.txt", "../main/test_a.py"):
        with refused("cannot-select", name):
            kit.check(fingerprint=number, select=[name])
    assert len(kit.results) == before and kit.throwaways == []


# --------------------------------------------------------------------------- #
# Mutation proofs (C-B2, R-B5)
# --------------------------------------------------------------------------- #

RETURNS = {"source_path": "app.py", "asserted_line": "    return a + b"}
COMMAND = f"{sys.executable} -B -m pytest -q -p no:cacheprovider {ONE}"


def proved(kit: Kit, command: str = COMMAND, holds: bool = True, **more) -> dict:
    """The record of a proof with ``RETURNS``: its verdict, and which line, test and commit it is about."""
    return {"testWentRed": holds, "nonVacuous": holds, "file": "app.py", "line": RETURNS["asserted_line"], "lineNumber": 2, "testCmd": command,
            "commit": kit.commit, "uncommitted": False, "mutantParses": True, "replacedBy": "    pass", **more}


def specs(kit: Kit, *given: Mapping) -> str:
    write(kit.integration / ".kata" / "specs.json", json.dumps([{**RETURNS, "test_cmd": COMMAND, **one} for one in given]))
    return str(kit.integration / ".kata" / "specs.json")


@posix
def test_c_b2_mutation_json_is_there_afterwards_and_equals_that_of_gate_emit(tmp_path):
    kit = Kit(tmp_path)
    where = kit.top / "where"
    kit.watch = look
    done = kit.check("mutation", select=[specs(kit, {"test_cmd": f"pwd >> {where} && {COMMAND}"})])
    records = [proved(kit, f"pwd >> {where} && {COMMAND}")]
    assert done.exit == 0 and done.data["files"] == [".kata/mutation.json"] and kit.throwaways == []
    mine = (kit.integration / ".kata" / "mutation.json").read_bytes()
    assert json.loads(mine) == {"records": records, "allNonVacuous": True}
    emitted(kit, kit.top / "out", records=json.loads(mine)["records"])
    assert mine == (kit.top / "out" / "mutation.json").read_bytes()
    ((there, _),) = kit.calls
    copies = [Path(line) for line in where.read_text(encoding="utf-8").splitlines()]
    assert len(copies) == 2 and all(path.is_relative_to(there[0] / ".kata" / "copies") for path in copies)
    stored = kit.results[-1]
    assert (stored["level"], stored["verdict"], stored["commit"], stored["tests"]) == ("mutation", "PASS", kit.commit, {})
    assert (kit.integration / "app.py").read_text(encoding="utf-8") == FILES["app.py"]


@posix
def test_c_b2_a_proof_that_shows_nothing_fails_and_is_recorded(tmp_path):
    kit = Kit(tmp_path)
    done = kit.check("mutation", select=[specs(kit, {}, {"test_cmd": "true"})])
    assert done.exit == 1 and "record 2" in " ".join(done.data["result"]["reasons"])
    assert kit.evidence("mutation.json") == {
        "records": [proved(kit), proved(kit, "true", holds=False)], "allNonVacuous": False}


@posix
def test_b5_a_proof_without_room_for_its_copy_is_no_failed_proof_and_older_evidence_stays(tmp_path, monkeypatch):
    kit = Kit(tmp_path)
    assert kit.check("mutation", select=[specs(kit, {})]).exit == 0
    before, results = (kit.integration / ".kata" / "mutation.json").read_bytes(), kit.results
    write(kit.dir / "inputs" / "kata.config", json.dumps({"mode": "essential", "min_free_gb": 10**9}))
    monkeypatch.setattr(krun_worktree, "make_room", lambda *args, **more: {"removed": [], "kept": []})  # there was room when the check began
    with pytest.raises(Refusal) as caught:
        kit.check("mutation", select=[specs(kit, {})])
    assert caught.value.code == "disk-low" and kit.results == results and kit.throwaways == []
    assert (kit.integration / ".kata" / "mutation.json").read_bytes() == before


def test_b10_a_check_that_builds_once_keeps_nothing_for_a_second_build(tmp_path):
    kit = Kit(tmp_path)

    def setting(run: Run, once: bool) -> str | None:
        return kc._Checker(run, kit.integration, [], [], builds_once=once).env(None).get("CARGO_INCREMENTAL")
    assert kit.do(lambda run: (setting(run, True), setting(run, False))) == ("0", None)


@posix
def test_l21_a_proof_whose_test_fails_already_says_so(tmp_path):
    """Then the test says nothing about the line, and often the paths of test_cmd are wrong. Nobody should strengthen a good test for that."""
    kit = Kit(tmp_path)
    done = kit.check("mutation", select=[specs(kit, {"test_cmd": "exit 1"}, {"test_cmd": "true"})])
    first, second = kit.results[-1]["reasons"]
    assert done.exit == 1 and "record 1" in first and "with the line in place" in first and "test_cmd" in first
    assert second == "record 2 proves nothing: its test does not fail without the line"


@posix
def test_l21_red_only_through_a_syntax_error_fails_and_says_so(tmp_path):
    kit = Kit(tmp_path)
    done = kit.check("mutation", select=[specs(kit, {"asserted_line": "def add(a, b):"})])
    [record] = kit.evidence("mutation.json")["records"]
    assert done.exit == 1 and (record["testWentRed"], record["mutantParses"], record["nonVacuous"]) == (True, False, False)
    assert kit.results[-1]["reasons"] == ["record 1 proves nothing: without the line the file has a syntax error, so every test fails. "
                                          "Name another line of the same behaviour"]


@posix
def test_l21_records_name_the_commit_also_when_git_did_not_run_in_the_sandbox(tmp_path, monkeypatch):
    kit, read = Kit(tmp_path), kc._read_records
    monkeypatch.setattr(kc, "_read_records", lambda *args: [{**one, "commit": None, "uncommitted": None} for one in read(*args)])
    assert kit.check("mutation", select=[specs(kit, {"test_cmd": COMMAND})]).exit == 0
    assert kit.evidence("mutation.json")["records"] == [proved(kit)]


@posix
def test_c_b2_without_records_no_older_file_stays(tmp_path):
    kit = Kit(tmp_path)
    write(kit.integration / ".kata" / "mutation.json", json.dumps({"records": [], "allNonVacuous": True}))
    done = kit.check("mutation", select=[specs(kit, {"asserted_line": "not in the file"})])
    assert done.exit == 1 and kit.results[-1]["verdict"] == "FAIL" and "no usable records" in " ".join(kit.results[-1]["reasons"])
    assert not (kit.integration / ".kata" / "mutation.json").exists()


@posix
def test_a2_4_a_timeout_of_the_proofs_fails(tmp_path, monkeypatch):
    kit = Kit(tmp_path)
    monkeypatch.setattr(kc, "TIMEOUT", 2.0)
    done = kit.check("mutation", select=[specs(kit, {"test_cmd": "sleep 60"})])
    assert done.exit == 1 and "stopped after 2 seconds" in " ".join(kit.results[-1]["reasons"]) and kit.throwaways == []


@pytest.mark.parametrize(("text", "exit"), [
    (None, 0), ("{", 0), ("{}", 0), ("[]", 0), ('[{"testWentRed": true}]', 0), ('[{"testWentRed": 1, "nonVacuous": 1}]', 0),
    ('[{"testWentRed": true, "nonVacuous": true}]', 1), ('[{"testWentRed": false, "nonVacuous": false}]', 0),
    ('[{"testWentRed": true, "nonVacuous": true}]', 2),
])
def test_records_that_do_not_fit_the_exit_code_or_the_specs_do_not_count(tmp_path, text, exit):
    if text is not None:
        write(tmp_path / "out.json", text)
    assert kc._read_records(tmp_path, "out.json", 1, {"exit": exit, "timedOut": False}) is None
    write(tmp_path / "good.json", '[{"testWentRed": true, "nonVacuous": true}]')
    assert kc._read_records(tmp_path, "good.json", 1, {"exit": 0, "timedOut": False}) == [{"testWentRed": True, "nonVacuous": True}]
    assert kc._read_records(tmp_path, "good.json", 1, {"exit": 0, "timedOut": True}) is None


@posix
def test_a2_3_a_proof_with_a_skipped_test_is_left_out_and_named(tmp_path):
    kit = Kit(tmp_path, SKIP)
    skipped = {"test_cmd": COMMAND.replace(ONE, TWO)}
    done = kit.check("mutation", select=[specs(kit, skipped, {}, {"tests": [TWO]})])
    assert done.exit == 0 and kit.evidence("mutation.json")["records"] == [proved(kit)]
    assert sum(TWO in note for note in done.notes) == 2 and done.data["result"]["notRun"] == [TWO]
    with refused("nothing-to-prove"):
        kit.check("mutation", select=[specs(kit, skipped)])


@posix
@pytest.mark.parametrize("bad", [{"source_path": "/etc/hosts"}, {"source_path": "../x"}, {"test_cmd": ""}, {"asserted_line": 3},
                                 {"project_root": "/"}, {"tests": "x"}])
def test_bad_specs_are_refused_before_anything_runs(tmp_path, bad):
    kit = Kit(tmp_path)
    with refused("bad-specs"):
        kit.check("mutation", select=[specs(kit, bad)])
    assert kit.started == 0 and kit.results == []


@posix
def test_the_specs_file_must_lie_in_the_project_and_hold_a_list(tmp_path):
    kit = Kit(tmp_path)
    write(kit.top / "outside.json", "[]")
    for source, code in ((kit.top / "outside.json", "outside-project"), ("missing.json", "file-missing")):
        with refused(code):
            kit.check("mutation", select=[str(source)])
    for text in ("{}", "[]", "no"):
        write(kit.repo / ".kata" / "specs.json", text)
        with refused("bad-specs"):
            kit.check("mutation", select=[".kata/specs.json"])
    for level, given in (("mutation", {}), ("mutation", {"select": ["a", "b"]}), ("mutation", {"select": ["a"], "fingerprint": 1}), ("task", {})):
        with refused("bad-arguments"):
            kit.check(level, **given)


@posix
def test_c_b2_evidence_is_not_written_while_a_judge_works(tmp_path):
    kit = Kit(tmp_path)
    kit.merge(GOOD)
    kit.integration_check()
    given = specs(kit, {})
    kit.check("mutation", select=[given])
    names = ("RESULT.json", "footprint.json", "mutation.json")
    before = {name: (kit.integration / ".kata" / name).read_bytes() for name in names}
    started, number = kit.started, kit.take()
    with refused("fingerprint-open", str(number)):
        kit.integration_check()
    with refused("fingerprint-open", str(number)):
        kit.check("mutation", select=[given])
    assert kit.started == started
    assert kit.check(fingerprint=number).exit == 0
    assert {name: (kit.integration / ".kata" / name).read_bytes() for name in names} == before
    assert kit.verdict(number).data["verdict"] == "PASS"
    kit.take("researcher")  # not a judge
    assert kit.integration_check().exit == 0


# --------------------------------------------------------------------------- #
# When Claude Code conducts (C-B1)
# --------------------------------------------------------------------------- #


def emitted(kit: Kit, folder: Path, output: str = "2 passed in 0.1s", exit: int = 0, commit: str | None = None, records=None) -> Path:
    """A real ``RESULT.json`` of ``gate_emit``."""
    with contextlib.chdir(kit.integration):
        gate_emit.emit_gate_artifacts("integration", "pytest", [], kit.commit, commit or kit.commit, folder, mutation_records=records,
                                      runner=lambda command: (output, exit))
    return folder / "RESULT.json"


@posix
def test_c_b1_a_claude_run_reaches_pass_without_codex(tmp_path):
    kit = Kit(tmp_path, host="claude")
    path = kit.start("T1")
    write(path / "two.txt", "ok\n")
    plain_git(path, "commit", "-q", "-am", "work")
    kit.do(lambda run: run.record["tasks"]["T1"]["attempts"][-1].update(stop="reported"))
    with pytest.raises(BadMove):  # its worker still runs
        kit.register("task", emitted(kit, path / ".kata", commit=plain_git(path, "rev-parse", "HEAD")), task="T1")
    kit.do(krun_record.move, "T1", "unverified")
    done = kit.register("task", emitted(kit, path / ".kata", commit=plain_git(path, "rev-parse", "HEAD")), task="T1")
    attempt = kit.record["tasks"]["T1"]["attempts"][-1]
    assert done.exit == 0 and done.data["tasks"] == {"T1": "verified-uncommitted"} == {"T1": kit.state()}
    assert attempt["tree"] == plain_git(path, "rev-parse", "HEAD^{tree}") == kit.results[-1]["tree"] and attempt["result"] == kit.results[-1]["id"]
    kit.do(lambda run: (run.record["tasks"]["T1"]["attempts"][-1].update(tip=plain_git(path, "rev-parse", "HEAD")),
                        krun_record.move(run, "T1", "committed")))
    kit.do(krun_worktree.op_integrate, Namespace(task="T1"))

    done = kit.register("integration", emitted(kit, kit.integration / ".kata"))
    stored = kit.results[-1]
    assert done.exit == 0 and kit.state() == "merged-and-checked" and kit.record["integration"]["check"] == "passed"
    assert (stored["commit"], stored["profile"], stored["partial"], stored["verdict"]) == (kit.commit, None, False, "PASS")
    assert stored["commands"] == [{"argv": ["pytest"], "exit": 0, "timedOut": False}]

    number = kit.take()
    result = emitted(kit, kit.integration / ".kata" / "reports" / "evaluation")
    assert kit.register("evaluation", result, fingerprint=number).exit == 0
    assert kit.verdict(number).data["verdict"] == "PASS"
    assert codex_calls(kit.fake) == []


@posix
def test_c_b1_a_result_for_another_commit_or_after_an_edit_is_refused(tmp_path):
    kit = Kit(tmp_path, host="claude")
    old = emitted(kit, kit.integration / ".kata" / "reports" / "old")
    kit.merge(GOOD)
    with refused("other-commit"):
        kit.register("integration", old)
    number = kit.take()
    with refused("other-commit"):
        kit.register("evaluation", old, fingerprint=number)
    good = emitted(kit, kit.integration / ".kata" / "reports" / "new")
    write(kit.integration / "app.py", "x\n")
    with refused("fingerprint-mismatch", "app.py"):
        kit.register("evaluation", good, fingerprint=number)
    kit.do(krun_fingerprint.void, number)
    with refused("integration-not-clean", "app.py"):
        kit.register("integration", good)
    assert kit.results == []
    plain_git(kit.integration, "checkout", "--", "app.py")
    assert kit.register("integration", good).exit == 0


@posix
def test_c_b1_only_exit_code_0_without_a_failed_test_passes(tmp_path):
    kit = Kit(tmp_path, host="claude")
    folder = kit.integration / ".kata" / "reports"
    good = json.loads(emitted(kit, folder).read_text(encoding="utf-8"))
    runner = {"id": "py", "reasons": [], "exitCode": 0, "failed": 0, "timedOut": False}

    def verdict(**changed) -> str:
        write(folder / "given.json", json.dumps({**good, **changed}))
        done = kit.register("integration", folder / "given.json")
        assert (done.exit == 0) == (done.data["result"]["verdict"] == "PASS")
        return done.data["result"]["verdict"]
    assert verdict() == "PASS" == verdict(runners=[runner])
    assert verdict(passed=0, parsedCounts=False) == "PASS"  # a gate that prints no counts
    assert {verdict(exitCode=1), verdict(failed=1), verdict(exitCode=-9), verdict(passed=0)} == {"FAIL"}
    for bad in ({"reasons": ["no report"]}, {"exitCode": 1}, {"failed": 2}, {"timedOut": True}):
        assert verdict(runners=[{**runner, **bad}]) == "FAIL"
    before = len(kit.results)
    for changed in ({"exitCode": None}, {"exitCode": False}, {"exitCode": "0"}, {"failed": None}, {"runners": {"a": 1}}, {"runners": [1]}):
        with refused("bad-result"):
            verdict(**changed)
    write(folder / "given.json", "[]")
    with refused("bad-result"):
        kit.register("integration", folder / "given.json")
    assert len(kit.results) == before


@posix
def test_c_b1_a_failed_task_result_takes_the_check_back(tmp_path):
    kit = Kit(tmp_path, host="claude")
    path = kit.start("T1")
    kit.do(lambda run: (run.record["tasks"]["T1"]["attempts"][-1].update(stop="reported"), krun_record.move(run, "T1", "unverified")))
    bad = emitted(kit, path / ".kata" / "bad", "1 failed", 1)
    assert kit.register("task", bad, task="T1").exit == 1 and kit.state() == "unverified"
    assert kit.register("task", emitted(kit, path / ".kata"), task="T1").exit == 0 and kit.state() == "verified-uncommitted"
    assert kit.register("task", bad, task="T1").exit == 1 and kit.state() == "unverified"
    attempt = kit.record["tasks"]["T1"]["attempts"][-1]
    assert attempt["result"] is None and attempt["tree"] is None
    with pytest.raises(BadMove):
        kit.register("task", bad, task="T2")


@posix
def test_l7_the_work_of_a_codex_worker_waits_for_task_commit(tmp_path):
    kit = Kit(tmp_path, host="claude")
    kit.do(lambda run: run.record.update(codexBuilds=True))
    path = kit.start("T1", worker="codex-exec")
    kit.do(lambda run: (run.record["tasks"]["T1"]["attempts"][-1].update(stop="reported"), krun_record.move(run, "T1", "unverified")))
    assert kit.register("task", emitted(kit, path / ".kata"), task="T1").exit == 0
    assert kit.state() == "unverified" and kit.record["tasks"]["T1"]["attempts"][-1]["result"] == kit.results[-1]["id"]


@posix
def test_c_b1_mutation_records_are_registered(tmp_path):
    kit = Kit(tmp_path, host="claude")
    holds, empty = {"testWentRed": True, "nonVacuous": True}, {"testWentRed": False, "nonVacuous": False}
    out = kit.integration / ".kata"
    for records, code in (([holds], 0), ([holds, empty], 1), ([], 1)):
        emitted(kit, out, records=records)
        assert kit.register("mutation", out / "mutation.json").exit == code
        assert kit.results[-1]["level"] == "mutation" and kit.results[-1]["commit"] is None
    here = {**holds, "commit": kit.commit, "uncommitted": False}
    for records, commit, named in (([here], kit.commit, None), ([here, {**here, "commit": "0" * 40}], None, "record 2"),
                                   ([{**here, "uncommitted": True}], None, "record 1"), ([here, holds], None, "record 2")):
        emitted(kit, out, records=records)
        done = kit.register("mutation", out / "mutation.json")
        assert done.exit == 0 and kit.results[-1]["commit"] == commit
        assert kit.results[-1]["tree"] == (commit and plain_git(kit.integration, "rev-parse", "HEAD^{tree}"))
        assert any("Not made at the integration commit" in note and named in note for note in done.notes) is (named is not None)
    emitted(kit, out, records=[{**here, "mutantParses": False}])  # not made by Kata's own tool, which never says both
    assert kit.register("mutation", out / "mutation.json").exit == 1 and "syntax error" in kit.results[-1]["reasons"][0]
    for records, flag in (([holds], False), ([holds, empty], True)):
        write(out / "mutation.json", json.dumps({"records": records, "allNonVacuous": flag}))
        assert kit.register("mutation", out / "mutation.json").exit == 1
    for bad in ({}, {"records": [{"testWentRed": True}]}, {"records": [{"nonVacuous": "yes"}], "allNonVacuous": True}):
        write(out / "mutation.json", json.dumps(bad))
        with refused("bad-result"):
            kit.register("mutation", out / "mutation.json")


@posix
def test_l32_each_host_has_its_own_commands(tmp_path):
    claude, codex = Kit(tmp_path / "a", host="claude"), Kit(tmp_path / "b")
    for call in (claude.integration_check, lambda: claude.check(fingerprint=1), lambda: claude.check("mutation", select=["x"])):
        with pytest.raises(Refusal, match="record-check", check=lambda refusal: refusal.code == "use-record-check"):
            call()
    with refused("use-krun-checks"):
        codex.register("integration", "x")
    for level, more in (("starting", {}), ("task", {}), ("integration", {"task": "T1"}), ("evaluation", {}), ("integration", {"fingerprint": 1})):
        with refused("bad-arguments"):
            claude.register(level, "x", **more)


@posix
def test_c_b2_claude_registers_no_evidence_while_a_judge_works(tmp_path):
    kit = Kit(tmp_path, host="claude")
    result = emitted(kit, kit.integration / ".kata", records=[{"testWentRed": True, "nonVacuous": True}])
    kit.take()
    for level, file in (("integration", result), ("mutation", result.with_name("mutation.json"))):
        with refused("fingerprint-open"):
            kit.register(level, file)


def test_negative_no_way_around_the_sandbox():
    """Every start of a program of the project goes through ``confined``."""
    source = inspect.getsource(kc)
    assert "import subprocess" not in source and "deps.run(" not in source and source.count("krun_sandbox.confined(") == 1


# --------------------------------------------------------------------------- #
# Real programs: Vitest, and the real sandbox. No model, no account, a temporary CODEX_HOME
# --------------------------------------------------------------------------- #

VITEST_PROJECT = os.environ.get("KATA_VITEST_PROJECT")
ADDS = "web/a.test.ts::cart > adds an item"


@posix
@pytest.mark.skipif(not VITEST_PROJECT, reason="KATA_VITEST_PROJECT is not set")
def test_l43_real_vitest_with_an_expected_test_and_with_a_skip(tmp_path):
    source = Path(VITEST_PROJECT)
    web = {"id": "web", "kind": "vitest", "command": ["node", "../node_modules/vitest/vitest.mjs", "run"], "cwd": "web"}
    files = {"package.json": (source / "package.json").read_text(encoding="utf-8")}
    files |= {f"web/{path.relative_to(source / 'web').as_posix()}": path.read_text(encoding="utf-8")
              for path in (source / "web").rglob("*") if path.is_file()}
    files[".gitignore"] = FILES[".gitignore"] + "node_modules/\n"
    tasks = {"T1": {"ownership": ["web"], "fixes_tests": [ADDS], "verify": [{"runner": "web", "args": ["web/b.test.ts"]}]},
             "T2": {"ownership": ["b.txt"], "verify": [{"runner": "web", "args": ["web/a.test.ts"]}]}}
    kit = Kit(tmp_path, choice("expect-fix", ADDS), tasks=tasks, files=files, config={"mode": "essential", "testRunners": [web, PY]})
    kit.merge(GOOD)
    (kit.repo / "node_modules").mkdir()
    for package in (source / "node_modules").iterdir():  # each package is a link, so nothing is written into the sample
        if not package.name.startswith("."):
            (kit.repo / "node_modules" / package.name).symlink_to(package, target_is_directory=True)
    assert kit.integration_check().exit == 0, kit.results[-1]["reasons"]
    first = kit.results[-1]
    assert first["tests"][ADDS] == "failed" and first["expectedToFix"] == {ADDS: "failed"} and first["tests"][ONE] == "passed"
    kit.do(lambda run: run.record["choices"].append(choice("skip-test", ADDS, reason="fix-limit")))
    assert kit.integration_check().exit == 0
    second = kit.results[-1]
    assert second["tests"] == {**first["tests"], ADDS: "skipped"} and second["notRun"] == [ADDS]
    kit.start("T1")
    kit.start("T2")
    only = kit.task_check("T1")
    assert only.verdict == "PASS" and {name.partition("::")[0] for name in only.tests} == {"web/b.test.ts"}
    left = kit.task_check("T2")
    assert left.verdict == "PASS" and left.tests[ADDS] == "skipped" and {name.partition("::")[0] for name in left.tests} == {"web/a.test.ts"}


@pytest.fixture
def real(tmp_path):
    """A run for the real ``codex``, outside every temporary folder, where the sandbox refuses writes."""
    if shutil.which("codex") is None:
        pytest.skip("codex program not found")
    ground = Path(os.environ.get("KATA_CODEX_LOCAL_DIR") or Path(__file__).resolve().parents[2] / ".kata").resolve()
    if krun_env.lies_in(ground, krun_env.DEFAULT_DEPS.temp_dirs):
        pytest.skip("this checkout lies in a temporary folder; KATA_CODEX_LOCAL_DIR names another place")
    ground.mkdir(parents=True, exist_ok=True)
    base = Path(tempfile.mkdtemp(prefix="codex-local-", dir=ground))
    home = tmp_path / "codex-home"
    home.mkdir()
    try:
        kit = Kit(base, FIX)
        environ = {**krun_env.operator_environ(), "CODEX_HOME": str(home)}
        kit.deps = krun_env.Deps(environ=environ, install_root=kit.top / "install", home=kit.top / "home")
        yield kit
    finally:
        shutil.rmtree(base)  # ``ground`` stays: another test may be using it


@pytest.mark.codex_local
@posix
def test_real_checks_in_the_real_sandbox(real):
    escape = (f"def test_escape():\n    try:\n        open({str(real.repo / 'written')!r}, 'w')\n"
              "    except OSError:\n        return\n    assert False\n")
    real.merge({"test_b.py": escape})
    done = real.integration_check()
    assert done.exit == 0, done.data
    assert real.results[-1]["tests"] == {ONE: "passed", TWO: "failed", "test_b.py::test_escape": "passed"}
    assert real.results[-1]["profile"] == "workspace-write" and not (real.repo / "written").exists()
    real.merge(GOOD)
    real.integration_check()
    done = real.check("mutation", select=[specs(real, {})])
    assert done.exit == 0, done.data
    number = real.take()
    assert real.check(fingerprint=number).exit == 0 and real.verdict(number).data["verdict"] == "PASS"
    assert real.throwaways == [] and plain_git(real.integration, "status", "--porcelain") == ""
