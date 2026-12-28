"""Tests for krun_start (plan task T26): the start of a run, with real Git, the real checks, hooks and choices.

The sandbox is ``fake_codex``, which confines nothing, except in the test marked ``codex_local``. Every other module is the real one.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import venv
from argparse import Namespace
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path

import pytest
from krun_runkit import PLAN_PATH, RUN_ID, SESSION, attempt, make_run, plan_text
from krun_testkit import codex_calls, fake_codex, make_deps, plain_git

import krun_checks
import krun_env
import krun_fingerprint
import krun_hooks
import krun_record
import krun_start as ks
import krun_worktree
from krun_env import OpResult, Question, Refusal
from krun_record import open_run

posix = pytest.mark.skipif(os.name == "nt", reason="Windows unverified")

PYTEST = [sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider"]
PY = {"id": "py", "kind": "pytest", "command": PYTEST}

#: Every test of the project runs, or only the exit code of a command counts.
TESTS = {"mode": "essential", "testRunners": [PY]}
GATE = {"mode": "essential", "target": {"baselineGate": "true"}}

ONE, TWO, THREE = (f"test_a.py::test_{name}" for name in ("one", "two", "three"))
GOOD_TEST = "def test_one():\n    assert True\n"
BAD_TWO = "\n\ndef test_two():\n    print('why two fails')\n    assert False\n"
FILES = {".gitignore": ".kata/\n/INTENT.md\n/kata.config\n__pycache__/\n", "app.py": "x = 1\n", "test_a.py": GOOD_TEST + BAD_TWO}
PASSING = {"test_a.py": GOOD_TEST}

TASKS = {"T1": ["app.py"], "T2": ["two.py"]}
FIXING = {"T1": {"ownership": ["app.py"], "fixes_tests": [TWO]}, "T2": ["two.py"]}
FAILING_HOOK = {"pre-commit": "echo a secret scan; exit 1"}


class Killed(BaseException):
    """The command was killed at a fault point."""


def killed_at(point: str) -> Callable[[str], None]:
    def fault(name: str) -> None:
        if name == point:
            raise Killed(name)
    return fault


def write(path: Path, text: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    path.chmod(mode)


def refused(code: str, *items: str):
    return pytest.raises(Refusal, check=lambda refusal: refusal.code == code and refusal.exit == 2 and set(items) <= set(refusal.items))


_ready: dict[str, Path] = {}


@pytest.fixture(scope="module", autouse=True)
def ready_folder(tmp_path_factory):
    """Where the prepared runs lie. Making one takes dozens of Git processes, copying one takes none."""
    _ready[""] = tmp_path_factory.mktemp("ready")
    yield
    _ready.clear()


@pytest.fixture(autouse=True)
def no_user_settings(tmp_path_factory, monkeypatch) -> None:
    """The operator's own Git settings, with hooks and signing for example, change nothing here."""
    home = tmp_path_factory.mktemp("home")
    for name, value in (("HOME", home), ("USERPROFILE", home), ("XDG_CONFIG_HOME", home / "config")):
        monkeypatch.setenv(name, str(value))


class Kit:
    """A run as ``begin`` leaves it, and what a conductor does with it."""

    def __init__(self, tmp_path: Path, config: Mapping = TESTS, *, files: Mapping | None = None, tasks: Mapping = TASKS, host: str = "codex",
                 builds: bool = True, attended: bool = True, hooks: Mapping | None = None, setting: str | None = None, codex: bool = True) -> None:
        self.top = Path(os.path.realpath(tmp_path))
        self.repo = self.top / "main"
        self.fake = self.top / "bin"
        self.started: list[list[str]] = []  # every program that ``Deps.run`` started
        self.path = os.pathsep.join([str(self.fake), "/usr/bin", "/bin"])
        self.deps = make_deps(install_root=self.top / "install", run=self._run, environ={**os.environ, "PATH": self.path})
        given = [config, {**FILES, **(files or {})}, tasks, host, builds, attended, hooks or {}, setting]
        key = json.dumps(given, sort_keys=True)
        if key not in _ready:
            _ready[key] = self._prepare(*given)
        self._copy(_ready[key])
        if codex:
            fake_codex(self.fake)

    def _prepare(self, config, files, tasks, host, builds, attended, hooks, setting) -> Path:
        top = Path(os.path.realpath(_ready[""])) / str(len(_ready))
        deps = make_deps(install_root=top / "install")
        repo = make_run(top, tasks, host, deps=deps, files=files, config=config, codexBuilds=builds, attended=attended,
                        plan={"path": None, "commit": None, "sha256": None}, startingCheck={"done": False}).repo
        for sample in (repo / ".git" / "hooks").glob("*.sample"):
            sample.unlink()
        for name, text in hooks.items():
            write(repo / ".git" / "hooks" / name, f"#!/bin/sh\n{text}\n", 0o755)
        if setting:
            plain_git(repo, "config", "core.hooksPath", setting)
        with open_run(repo, RUN_ID, SESSION, write=True, op="test", deps=deps) as run:
            krun_env.remove_in(run.dir, "inputs/PLAN.md")
            krun_worktree.create_integration(run)
            if builds:
                krun_hooks.save_hooks(run)
        return top

    def _copy(self, source: Path) -> None:
        """The run with its repository and worktrees. The paths in Git's and Kata's records are adjusted."""
        shutil.copytree(source, self.top, symlinks=True, dirs_exist_ok=True)
        for place in (*(self.repo / ".git" / "worktrees").glob("*/gitdir"), *(self.repo / ".kata" / "worktrees" / RUN_ID).glob("*/.git"),
                      self.dir / "record.json"):
            write(place, place.read_text(encoding="utf-8").replace(str(source), str(self.top)))

    def _run(self, argv, **options):
        self.started.append([os.fspath(part) for part in argv])
        return krun_env.DEFAULT_DEPS.run(argv, **options)

    def do(self, act: Callable, *args, fault: Callable[[str], None] | None = None):
        """Call ``act(run, ...)`` as one operation. An exception keeps the record as it was last saved."""
        deps = replace(self.deps, fault=fault) if fault else self.deps
        with open_run(self.repo, RUN_ID, SESSION, write=True, op="test", deps=deps) as run:
            return act(run, *args)

    @property
    def dir(self) -> Path:
        return self.repo / ".git" / "kata" / "runs" / RUN_ID

    @property
    def record(self) -> dict:
        return json.loads((self.dir / "record.json").read_text(encoding="utf-8"))

    @property
    def check(self) -> dict:
        return self.record["startingCheck"]

    @property
    def results(self) -> list[dict]:
        return [json.loads(path.read_text(encoding="utf-8")) for path in sorted((self.dir / "results").glob("*.json"), key=lambda p: int(p.stem))]

    @property
    def commands(self) -> list[list[str]]:
        """What ran in the sandbox, without the probes and the look-ups of modules."""
        calls = [call for call in codex_calls(self.fake) if call[0] == "sandbox" and "--probe" not in call]
        return [call[call.index("--") + 1:] for call in calls]

    @property
    def throwaways(self) -> list[Path]:
        """Every throwaway worktree that is there."""
        return [path for path in (self.top / "install").glob("checks/*/*/*") if path.name.isdigit()]

    def nothing_left(self) -> bool:
        """No throwaway worktree on disk, in Git's list or open in the record."""
        listed = plain_git(self.repo, "worktree", "list", "--porcelain")
        items = [item for item in self.record["items"] if item["why"] != "integration" and item["state"] != "removed"]
        return not self.throwaways and str(self.top / "install") not in listed and not items

    def project(self) -> tuple[str, ...]:
        """Everything of the project that an operation could change by mistake."""
        return (plain_git(self.repo, "status", "--porcelain", "--ignored"), plain_git(self.repo, "for-each-ref"),
                plain_git(self.repo, "rev-parse", "HEAD"), plain_git(self.repo, "config", "--list"))

    def plan(self, tasks: Mapping | None = None, path: str = PLAN_PATH, **more) -> str:
        """Write another plan into ``<main>``, or only read the one that is there. Returns its text."""
        if tasks is not None:
            write(self.repo / path, plan_text(tasks, **more))
        return (self.repo / path).read_text(encoding="utf-8")

    def revise(self) -> None:
        """The plan in ``<main>`` is no longer the committed one, so it waits for its freeze commit."""
        write(self.repo / PLAN_PATH, self.plan() + "\nRevised.\n")

    # the operations

    def start(self, scan: str | None = None, plan: str = PLAN_PATH, fault: Callable[[str], None] | None = None) -> OpResult:
        return self.do(ks.op_start_checks, Namespace(plan=plan, scan=scan), fault=fault)

    def asked(self, code: str, scan: str | None = None, **more) -> Question:
        with pytest.raises(Question) as caught:
            self.start(scan, **more)
        assert caught.value.code == code, caught.value.text
        assert self.check["done"] is False and self.nothing_left()
        return caught.value

    def choose(self, kind: str, name: str | None = None, *, scope: str = "run", shown: str | None = None) -> None:
        self.do(krun_record.op_choice, Namespace(kind=kind, name=name, scope=scope, reason=None, shown=shown, answer=f"yes, {kind}"))

    def accept_config(self, config: Mapping) -> None:
        """The operator edits ``kata.config`` and accepts the difference, as the question tells."""
        write(self.repo / "kata.config", json.dumps(config))
        self.choose("accept-inputs", shown=self.do(krun_fingerprint.compare_inputs).sha256)


# --------------------------------------------------------------------------- #
# The way through: ask, choose, repeat (L24, A-B6)
# --------------------------------------------------------------------------- #


@posix
def test_a_b6_a_failing_test_is_saved_and_asked_and_after_the_skip_the_start_goes_on(tmp_path):
    kit = Kit(tmp_path, hooks={"pre-commit": "exit 0"})
    before = kit.project()
    question = kit.asked("starting-check-failed", scan="true")
    assert question.items == (TWO,) and question.options == ("stop", f"skip {TWO}")
    assert TWO in question.text and "why two fails" in question.text and "sandbox may be the cause" in question.text
    record, text = kit.record, kit.plan()
    assert record["plan"] == {"path": PLAN_PATH, "commit": None, "sha256": hashlib.sha256(text.encode()).hexdigest()}
    assert (kit.dir / "inputs" / "PLAN.md").read_text(encoding="utf-8") == text
    assert record["startingCheck"]["failed"] == [TWO] and record["startingCheck"]["result"] == kit.results[0]["id"]
    assert record["startingCheck"]["scan"] is None and record["startingCheck"]["signing"] is None  # not reached yet
    assert kit.project() == before

    with refused("not-a-failed-test", ONE):
        kit.choose("skip-test", ONE)
    with refused("not-a-failed-test"):
        kit.choose("skip-test", "test_a.py::test_tw")
    kit.choose("skip-test", TWO)

    done = kit.start("true")
    assert done.exit == 0 and done.data["commit"] is None and done.data["files"] == []
    assert kit.results[1]["level"] == "starting" and kit.results[1]["tests"] == {ONE: "passed"} and kit.results[1]["notRun"] == [TWO]
    assert kit.check == {"result": kit.results[1]["id"], "failed": [], "noTests": False, "leftovers": [], "scan": "passed", "signing": "off",
                         "done": True}
    assert kit.record["hooksAtStart"]["states"] == {"pre-commit": "passed"} == done.data["hooks"]
    assert done.data["startingCheck"] == kit.check and kit.project() == before and kit.nothing_left()


@posix
def test_a_b6_an_answer_for_one_test_is_none_for_another(tmp_path):
    three = "\n\ndef test_three():\n    assert False\n"
    kit = Kit(tmp_path, files={"test_a.py": GOOD_TEST + BAD_TWO + three})
    question = kit.asked("starting-check-failed")
    assert question.items == (THREE, TWO) and question.options == ("stop", f"skip {THREE}", f"skip {TWO}")
    kit.choose("skip-test", TWO)
    question = kit.asked("starting-check-failed")
    assert question.items == (THREE,) and question.options == ("stop", f"skip {THREE}") and TWO not in question.text
    assert kit.check["failed"] == [THREE]
    kit.choose("skip-test", THREE)
    assert kit.start().exit == 0 and kit.results[-1]["tests"] == {ONE: "passed"}


@posix
def test_a_b6_a_neighbour_with_a_longer_name_and_the_other_rows_are_still_run(tmp_path):
    rows = ("import pytest\n\n\n@pytest.mark.parametrize('n', [1, 2])\ndef test_two(n):\n    assert n == 1\n\n\n"
            "def test_two_more():\n    assert True\n")
    kit = Kit(tmp_path, files={"test_a.py": rows})
    assert kit.asked("starting-check-failed").items == ("test_a.py::test_two[2]",)
    with refused("parametrized-test", "test_a.py::test_two[2]"):
        kit.choose("skip-test", TWO)
    kit.choose("skip-test", "test_a.py::test_two[2]")
    assert kit.start().exit == 0
    assert kit.results[-1]["tests"] == {"test_a.py::test_two[1]": "passed", "test_a.py::test_two_more": "passed"}


@posix
def test_a_b6_repeating_without_an_answer_asks_again(tmp_path):
    kit = Kit(tmp_path)
    first = kit.asked("starting-check-failed")
    second = kit.asked("starting-check-failed")
    assert (second.items, second.options) == (first.items, first.options)
    assert kit.check["failed"] == [TWO] and kit.record["choices"] == []


@posix
def test_negative_done_stays_false_while_a_recorded_question_is_open(tmp_path):
    kit = Kit(tmp_path, GATE)
    asked = Namespace(scope="run", task=None, text="Which one?", option=None)
    kit.do(krun_record.op_question, asked)
    with refused("question-open", "1"):
        kit.start()
    assert kit.check["done"] is False and kit.record["plan"]["sha256"] is None and kit.started == []
    kit.do(krun_record.op_answer, Namespace(id=1, answer="that one"))
    assert kit.start().exit == 0 and kit.check["done"] is True


@posix
def test_negative_a_repeat_that_finds_something_new_takes_done_back(tmp_path):
    kit = Kit(tmp_path, GATE)
    kit.revise()
    assert kit.start().exit == 0 and kit.check["done"] is True
    kit.accept_config({**GATE, "target": {"baselineGate": "exit 4"}})
    kit.asked("starting-check-failed")


# --------------------------------------------------------------------------- #
# What is offered (L24, A2.3)
# --------------------------------------------------------------------------- #


@posix
def test_a2_3_expect_fix_is_offered_last_and_only_for_the_test_that_the_plan_fixes(tmp_path):
    three = "\n\ndef test_three():\n    assert False\n"
    kit = Kit(tmp_path, files={"test_a.py": GOOD_TEST + BAD_TWO + three}, tasks=FIXING)
    question = kit.asked("starting-check-failed")
    assert question.options == ("stop", f"skip {THREE}", f"skip {TWO}", f"expect-fix {TWO}")
    assert "T1" in question.text and "recommend" not in question.text
    with refused("no-fixing-task", THREE):
        kit.choose("expect-fix", THREE)
    kit.choose("expect-fix", TWO)
    question = kit.asked("starting-check-failed")
    assert question.items == (THREE,) and question.options == ("stop", f"skip {THREE}")
    kit.choose("skip-test", THREE)
    assert kit.start().exit == 0 and kit.check["done"] is True
    last = kit.results[-1]
    assert last["expectedToFix"] == {TWO: "failed"} and last["notRun"] == [THREE] and last["verdict"] == "PASS"
    assert kit.check["failed"] == [TWO]


@posix
def test_a2_3_without_fixes_tests_expect_fix_is_neither_offered_nor_named(tmp_path):
    question = Kit(tmp_path).asked("starting-check-failed")
    assert "expect" not in " ".join(question.options) and "expect-fix" not in question.text


@posix
@pytest.mark.parametrize(("config", "files", "said"), [
    (GATE | {"target": {"baselineGate": "echo broken build; exit 4"}}, {}, "broken build"),
    ({"testRunners": [{"id": "all", "kind": "other", "command": "exit 4"}]}, {}, "exit code 4"),
    (TESTS, {"test_a.py": "import nothing_like_this\n"}, "nothing_like_this"),
])
def test_a2_3_without_a_named_test_only_stop_is_offered(tmp_path, config, files, said):
    kit = Kit(tmp_path, config, files=files, tasks=FIXING)
    question = kit.asked("starting-check-failed")
    assert question.options == ("stop",) and question.items == () and said in question.text
    assert kit.check["failed"] == [] and kit.check["result"] == 1
    with refused("not-a-failed-test"):
        kit.choose("skip-test", TWO)


@posix
def test_a2_3_an_unnamed_failure_beside_a_named_one_leaves_only_stop(tmp_path):
    kit = Kit(tmp_path, {"testRunners": [PY, {"id": "lint", "kind": "other", "command": "exit 4"}]}, tasks=FIXING)
    question = kit.asked("starting-check-failed")
    assert question.options == ("stop",) and TWO in question.text and "exit code 4" in question.text
    kit.choose("skip-test", TWO)  # it did fail, so the record takes the choice. It helps nothing
    assert kit.asked("starting-check-failed").options == ("stop",)


@posix
def test_a2_3_a_timeout_leaves_only_stop(tmp_path, monkeypatch):
    monkeypatch.setattr(krun_checks, "TIMEOUT", 0.5)
    question = Kit(tmp_path, GATE | {"target": {"baselineGate": "sleep 30"}}).asked("starting-check-failed")
    assert question.options == ("stop",) and "stopped after" in question.text


@posix
def test_a2_3_an_unattended_run_can_still_be_answered_before_the_first_task_start(tmp_path):
    kit = Kit(tmp_path, attended=False, hooks=FAILING_HOOK)
    assert kit.asked("starting-check-failed").options == ("stop", f"skip {TWO}")
    kit.choose("skip-test", TWO)
    assert kit.asked("hook-not-passed").options == ("stop", "skip pre-commit for this run")
    kit.choose("skip-hook", "pre-commit")
    assert kit.start().exit == 0 and kit.check["done"] is True


@posix
def test_l43_tests_that_share_a_name_are_said_to_be_skipped_together(tmp_path):
    report = {"testResults": [{"name": "WEB/a.test.ts", "status": "failed", "assertionResults": [
        {"ancestorTitles": ["cart"], "title": "adds", "status": "failed"}, {"ancestorTitles": [], "title": "ok", "status": "passed"}]}]}
    program = ("import json, os, sys\nout = next(a.partition('=')[2] for a in sys.argv if a.startswith('--outputFile='))\n"
               f"open(out, 'w').write({json.dumps(report)!r}.replace('WEB', os.getcwd()))\nsys.exit(1)\n")
    config = {"testRunners": [{"id": "web", "kind": "vitest", "command": [sys.executable, "runner.py"]}]}
    question = Kit(tmp_path, config, files={"runner.py": program, "a.test.ts": "x\n"}).asked("starting-check-failed")
    assert question.items == ("a.test.ts::cart > adds",) and "same full name" in question.text
    assert "same full name" not in Kit(tmp_path / "py").asked("starting-check-failed").text


# --------------------------------------------------------------------------- #
# The hosts (L32, C-B1)
# --------------------------------------------------------------------------- #


def every_start(monkeypatch, kit: Kit) -> list[list[str]]:
    """Every program from now on, those of ``krun_git`` too. ``Deps.run`` goes to the real runner, not through this."""
    run = krun_env.run

    def spy(argv, **options):
        kit.started.append([os.fspath(part) for part in argv])
        return run(argv, **options)
    monkeypatch.setattr(krun_env, "run", spy)
    return kit.started


@posix
def test_c_b1_claude_alone_saves_the_plan_and_starts_nothing_but_git(tmp_path, monkeypatch):
    kit = Kit(tmp_path, host="claude", builds=False, hooks=FAILING_HOOK, codex=False)
    kit.revise()
    started = every_start(monkeypatch, kit)
    items = kit.record["items"]
    done = kit.start("exit 1")
    assert done.exit == 0 and kit.check["done"] is True
    assert kit.record["plan"] == {"path": PLAN_PATH, "commit": None, "sha256": hashlib.sha256(kit.plan().encode()).hexdigest()}
    assert (kit.dir / "inputs" / "PLAN.md").read_text(encoding="utf-8") == kit.plan()
    assert {os.path.basename(argv[0]) for argv in started} <= {"git"} and kit.results == [] and kit.record["items"] == items
    assert (kit.check["result"], kit.check["scan"], kit.check["signing"]) == (None, None, None)
    assert any("scan" in note for note in done.notes)


@posix
def test_c_b1_claude_with_codex_workers_proves_signs_and_tests_hooks_but_runs_no_project_test(tmp_path):
    kit = Kit(tmp_path, host="claude", hooks=FAILING_HOOK)
    sign_with(kit, "exit 1")
    kit.asked("signing-failed", scan="exit 1")
    assert kit.record["sandbox"]["profile"] == "local-only" and sum("--probe" in call for call in codex_calls(kit.fake)) == 2
    kit.choose("unsigned")
    kit.asked("hook-not-passed")
    kit.choose("skip-hook", "pre-commit")
    done = kit.start("exit 1")
    assert done.exit == 0 and kit.check["done"] is True and kit.nothing_left()
    assert kit.check["signing"] == "unsigned" and kit.check["result"] is None and kit.check["scan"] is None
    assert all("hook" in command for command in kit.commands) and {result["level"] for result in kit.results} == {"hook"}


@posix
@pytest.mark.parametrize("host", ["codex", "claude"])
def test_c_b1_with_codex_workers_a_missing_codex_is_refused_by_name(tmp_path, host):
    kit = Kit(tmp_path, GATE, host=host, codex=False)
    with refused("program-missing", "codex"):
        kit.start()
    assert kit.check["done"] is False and kit.nothing_left()


@posix
def test_l22_a_sandbox_that_is_not_proved_runs_nothing(tmp_path):
    kit = Kit(tmp_path, GATE)
    fake_codex(kit.fake, probe_fails=("strict",))
    with refused("sandbox-not-proved"):
        kit.start()
    assert kit.commands == [] and kit.check["done"] is False and kit.nothing_left()


@posix
def test_l22_the_fall_back_to_strict_is_said_also_with_a_question(tmp_path):
    kit = Kit(tmp_path, GATE)
    fake_codex(kit.fake, probe_fails=("local-only",))
    done = kit.start()
    assert sum("strict sandbox profile" in note for note in done.notes) == 1
    kit = Kit(tmp_path / "two")
    fake_codex(kit.fake, probe_fails=("local-only",))
    assert "strict sandbox profile" in kit.asked("starting-check-failed").text


@posix
def test_negative_nothing_of_the_project_runs_outside_the_sandbox_and_nothing_offers_it(tmp_path, monkeypatch):
    kit = Kit(tmp_path, {**TESTS, "securityScan": "required"}, hooks=FAILING_HOOK)
    started = every_start(monkeypatch, kit)
    sign_with(kit, "exit 1")
    questions = [kit.asked("starting-check-failed", scan="exit 3")]
    kit.choose("skip-test", TWO)
    questions.append(kit.asked("scan-required", scan="exit 3"))
    questions += [kit.asked("signing-failed", scan="true")]
    kit.choose("unsigned")
    questions.append(kit.asked("hook-not-passed", scan="true"))
    for argv in started:
        name = os.path.basename(argv[0])
        assert name == "git" or (name == "codex" and argv[1] in ("sandbox", "--version")), argv
    for question in questions:
        assert question.options[0] == "stop"
        assert not any(word in option for option in question.options for word in ("sandbox", "outside", "without")), question.options
        assert "outside the sandbox" not in question.text


# --------------------------------------------------------------------------- #
# The plan (L8, L26, C-B5)
# --------------------------------------------------------------------------- #

HUSKY = {".husky/pre-commit": "sh .husky/helper.sh\n", ".husky/helper.sh": "exit 0\n"}


@posix
def test_c_b5_a_plan_may_not_give_a_hook_helper_to_a_task_but_an_entry_file(tmp_path):
    kit = Kit(tmp_path, GATE, files={**PASSING, **HUSKY}, setting=".husky")
    kit.plan({"T1": [".husky/helper.sh"], "T2": [".husky/pre-commit"]})
    with refused("plan-owns-hook-files", ".husky/helper.sh") as caught:
        kit.start()
    assert caught.value.items == (".husky/helper.sh",) and ".husky/helper.sh" in caught.value.message
    assert kit.started == [] and kit.record["plan"]["sha256"] is None and kit.check["done"] is False  # before the proof

    kit.plan({"T1": ["app.py"], "T2": [".husky/pre-commit"]})
    write(kit.repo / ".git" / "info" / "exclude", "x\n")
    kit.do(lambda run: run.record["choices"].append(  # the committed script may not run; that is not the point here
        {"kind": "skip-hook", "name": "pre-commit", "scope": "run", "reason": None, "shown": None, "answer": "yes", "at": "now"}))
    done = kit.start()
    assert done.exit == 0 and any(".husky/pre-commit" in note and "starting version" in note for note in done.notes)


@posix
def test_c_b5_claude_alone_has_no_such_rule(tmp_path):
    kit = Kit(tmp_path, GATE, files=HUSKY, setting=".husky", host="claude", builds=False, codex=False)
    kit.plan({"T1": [".husky/helper.sh"]})
    assert kit.start().exit == 0


@posix
def test_a_plan_that_cannot_be_used_is_refused_and_changes_nothing(tmp_path):
    kit = Kit(tmp_path, GATE, files=PASSING)
    kit.revise()
    assert kit.start().exit == 0
    before = kit.record
    for tasks, more, code in (({"T1": ["a"], "T2": ["a"]}, {}, "plan-invalid"), (TASKS, {"status": "draft"}, "plan-not-frozen"),
                              ({"T1": {"ownership": ["a"], "verify": [{"runner": "web"}]}}, {}, "unknown-runner")):
        kit.plan(tasks, **more)
        with refused(code):
            kit.start()
    for path, code in (("none.md", "plan-missing"), ("../PLAN.md", "outside-project"), (".planning", "not-a-file")):
        with refused(code):
            kit.start(plan=path)
    assert kit.record == before


@posix
def test_the_plan_can_be_named_by_its_whole_path(tmp_path):
    kit = Kit(tmp_path, GATE, host="claude", builds=False, codex=False)
    kit.start(plan=str(kit.repo / PLAN_PATH))
    assert kit.record["plan"]["path"] == PLAN_PATH


@posix
def test_after_the_freeze_commit_the_plan_is_not_replaced(tmp_path):
    kit = Kit(tmp_path, GATE, files=PASSING)
    kit.start()
    kit.do(lambda run: run.record["plan"].update(commit="a" * 40))
    before = kit.record
    kit.plan({"T1": ["other.py"]})
    with refused("already-frozen"):
        kit.start()
    assert kit.record == before


@posix
def test_a_changed_plan_replaces_the_saved_one_and_drops_what_it_no_longer_allows(tmp_path):
    three = "\n\ndef test_three():\n    assert False\n"
    kit = Kit(tmp_path, files={"test_a.py": GOOD_TEST + BAD_TWO + three}, tasks=FIXING)
    kit.asked("starting-check-failed")
    kit.choose("expect-fix", TWO)
    kit.choose("skip-test", THREE)
    kit.plan(TASKS)
    question = kit.asked("starting-check-failed")
    assert question.items == (TWO,) and question.options == ("stop", f"skip {TWO}")
    assert "no longer" in question.text  # and says so
    assert [(choice["kind"], choice["name"]) for choice in kit.record["choices"]] == [("skip-test", THREE)]
    assert (kit.dir / "inputs" / "PLAN.md").read_text(encoding="utf-8") == kit.plan()
    assert kit.record["plan"]["sha256"] == hashlib.sha256(kit.plan().encode()).hexdigest()

    kit.plan(FIXING)  # frozen again with a task that fixes it
    assert f"expect-fix {TWO}" in kit.asked("starting-check-failed").options
    kit.choose("expect-fix", TWO)
    assert kit.start().exit == 0


@posix
def test_a_skip_that_replaced_expect_fix_keeps_both_entries_whatever_the_plan_says(tmp_path):
    kit = Kit(tmp_path, tasks=FIXING)
    kit.asked("starting-check-failed")
    kit.choose("expect-fix", TWO)
    kit.choose("skip-test", TWO)
    kit.plan(TASKS)
    assert kit.start().exit == 0
    assert [choice["kind"] for choice in kit.record["choices"]] == ["expect-fix", "skip-test"] and kit.results[-1]["tests"] == {ONE: "passed"}


@posix
def test_a_plan_edited_after_the_question_does_not_change_what_can_be_chosen(tmp_path):
    kit = Kit(tmp_path)
    kit.asked("starting-check-failed")
    kit.plan(FIXING)
    with refused("no-fixing-task", TWO):
        kit.choose("expect-fix", TWO)


# --------------------------------------------------------------------------- #
# No tests, leftovers, origins (L24, L18, L29, C-m4)
# --------------------------------------------------------------------------- #


@posix
@pytest.mark.parametrize("extra", [{}, {"tests/__init__.py": "", "tests/conftest.py": "x = 1\n"}])
def test_l24_a_project_without_test_files_goes_ahead(tmp_path, extra):
    kit = Kit(tmp_path, files={"test_a.py": "", **extra})
    plain_git(kit.repo, "rm", "-q", "test_a.py")
    plain_git(kit.repo, "commit", "-q", "-m", "no tests")
    commit = plain_git(kit.repo, "rev-parse", "HEAD")
    kit.do(lambda run: run.record["start"].update(commit=commit))
    done = kit.start()
    assert done.exit == 0 and kit.check["noTests"] is True and kit.check["result"] is None and kit.check["done"] is True
    assert kit.results == [] and any("no test files" in note for note in done.notes)


@posix
def test_l24_the_starting_commit_is_checked_and_not_what_main_holds_now(tmp_path):
    kit = Kit(tmp_path, files=PASSING, hooks={"pre-commit": "test ! -e later.py"})
    for name in ("test_later.py", "later.py"):
        write(kit.repo / name, "def test_later():\n    assert False\n")
    plain_git(kit.repo, "add", "-A")
    plain_git(kit.repo, "commit", "-q", "--no-verify", "-m", "later")
    write(kit.repo / "test_a.py", "broken(\n")
    assert kit.start().exit == 0 and kit.record["hooksAtStart"]["states"] == {"pre-commit": "passed"}
    assert kit.results[0]["commit"] == kit.record["start"]["commit"] and kit.results[0]["tests"] == {ONE: "passed"}


@posix
def test_c_m4_a_leftover_file_is_refused_by_name_until_git_ignores_it(tmp_path):
    leaves = "from pathlib import Path\n\n\ndef test_one():\n    Path('out.txt').write_text('x')\n    Path('sub/new').mkdir(parents=True)\n" \
             "    Path('sub/new/two.txt').write_text('x')\n"
    kit = Kit(tmp_path, files={"test_a.py": leaves}, hooks={"pre-commit": "exit 0"})
    with refused("leftover-files", "out.txt", "sub/new/two.txt") as caught:
        kit.start("true")
    assert set(caught.value.items) == {"out.txt", "sub/new/two.txt"}
    exclude = kit.repo / ".git" / "info" / "exclude"
    assert str(exclude) in caught.value.message and "rebuildable" in caught.value.message
    assert kit.check["leftovers"] == ["out.txt", "sub/new/two.txt"] and kit.check["done"] is False and kit.nothing_left()
    assert kit.check["scan"] is None and kit.record["hooksAtStart"]["states"] == {}
    write(exclude, "out.txt\n")
    with refused("leftover-files", "sub/new/two.txt") as caught:
        kit.start("true")
    assert caught.value.items == ("sub/new/two.txt",)
    write(exclude, "out.txt\nsub/new/\n")
    assert kit.start("true").exit == 0 and kit.check["leftovers"] == [] and kit.check["done"] is True


@posix
def test_c_m4_katas_own_folder_is_no_leftover_also_where_the_commit_does_not_ignore_it(tmp_path):
    kit = Kit(tmp_path, files={**PASSING, ".gitignore": "__pycache__/\n/INTENT.md\n/kata.config\n"})
    assert kit.start().exit == 0


@posix
def test_a_test_that_changes_a_tracked_file_is_named(tmp_path):
    kit = Kit(tmp_path, files={"test_a.py": "from pathlib import Path\n\n\ndef test_one():\n    Path('app.py').write_text('y')\n"})
    done = kit.start()
    assert done.exit == 0 and any("app.py" in note and "tracked" in note for note in done.notes)


@posix
def test_l29_without_an_environment_the_operator_is_asked_and_after_the_repair_it_goes_on(tmp_path):
    kit = Kit(tmp_path, GATE, files={**PASSING, "shop/__init__.py": "", "shop/cart.py": "x = 1\n"})
    question = kit.asked("import-origins")
    assert question.options == ("stop", "check again") and "shop" in question.items and ".venv" in question.text
    assert kit.results == []  # nothing was tested
    write(kit.repo / "pyproject.toml", "[project]\nname = 'shop'\nversion = '1'\n")
    assert str(kit.repo / ".venv") in kit.asked("import-origins").text  # it names the environment that the checks use
    venv.create(kit.repo / ".venv", with_pip=False, symlinks=True)
    assert kit.start().exit == 0 and kit.check["done"] is True


@posix
def test_l29_runners_that_start_no_python_need_no_environment(tmp_path):
    config = {"testRunners": [{"id": "web", "kind": "vitest", "command": ["false"]}]}
    kit = Kit(tmp_path, config, files={**PASSING, "shop/__init__.py": ""})
    assert kit.asked("starting-check-failed").options == ("stop",)


# --------------------------------------------------------------------------- #
# The security scan (L24)
# --------------------------------------------------------------------------- #


@posix
def test_l24_a_scan_that_passes_is_recorded_and_ran_confined_in_the_throwaway_worktree(tmp_path):
    kit = Kit(tmp_path, {**GATE, "securityScan": "required"}, files=PASSING)
    assert kit.start("test -f app.py && echo scanned").exit == 0
    assert kit.check["scan"] == "passed" and ["/bin/sh", "-c", "test -f app.py && echo scanned"] in kit.commands
    (scan,) = [result for result in kit.results if result["level"] == "scan"]
    assert scan["exit"] == 0 and "scanned" in (kit.dir / "results" / f"{scan['id']}.log").read_text(encoding="utf-8")


@posix
@pytest.mark.parametrize(("scan", "state"), [(None, "not done"), ("no-such-scanner", "not done"), ("echo found; exit 1", "failed")])
def test_l24_a_required_scan_asks_and_goes_on_after_the_setting_was_accepted(tmp_path, scan, state):
    kit = Kit(tmp_path, {**GATE, "securityScan": "required"}, files=PASSING, hooks={"pre-commit": "exit 0"})
    question = kit.asked("scan-required", scan=scan)
    assert question.options == ("stop", "change securityScan in kata.config") and "accept-inputs" in question.text
    assert kit.check["scan"] == state and kit.record["hooksAtStart"]["states"] == {}
    write(kit.repo / "kata.config", json.dumps({**GATE, "securityScan": "when-available"}))
    kit.asked("scan-required", scan=scan)  # an edit alone is no answer
    kit.accept_config({**GATE, "securityScan": "when-available"})
    done = kit.start(scan)
    assert done.exit == 0 and kit.check["scan"] == state and any("scan" in note for note in done.notes)


@posix
@pytest.mark.parametrize("edited", ["plan", "config", "intent"])
def test_an_accepted_plan_or_config_is_not_checked_yet(tmp_path, edited):
    kit = Kit(tmp_path, GATE, files={**PASSING, "INTENT.md": "one\n"})
    kit.revise()
    kit.start("true")
    assert kit.check["done"] is True
    path = {"plan": PLAN_PATH, "config": "kata.config", "intent": "INTENT.md"}[edited]
    text = {"plan": (kit.repo / PLAN_PATH).read_text(encoding="utf-8") + "\nMore.\n",
            "config": json.dumps({**GATE, "securityScan": "off"}), "intent": "two\n"}[edited]
    write(kit.repo / path, text)
    kit.choose("accept-inputs", shown=kit.do(krun_fingerprint.compare_inputs).sha256)
    assert kit.check["done"] is (edited == "intent")
    kit.start("true")
    assert kit.check["done"] is True


@posix
def test_l24_a_scan_that_takes_too_long_was_not_done(tmp_path, monkeypatch):
    monkeypatch.setattr(krun_checks, "TIMEOUT", 0.5)
    kit = Kit(tmp_path, GATE, files=PASSING)
    assert kit.start("sleep 30").exit == 0 and kit.check["scan"] == "not done"


@posix
def test_l24_a_scan_that_is_switched_off_does_not_run(tmp_path):
    kit = Kit(tmp_path, {**GATE, "securityScan": "off"}, files=PASSING)
    done = kit.start("exit 1")
    assert done.exit == 0 and kit.check["scan"] == "not configured" and any("off" in note for note in done.notes)
    assert ["/bin/sh", "-c", "exit 1"] not in kit.commands


@posix
def test_l24_an_unknown_scan_setting_is_refused(tmp_path):
    kit = Kit(tmp_path, {**GATE, "securityScan": "Required"}, files=PASSING)
    with refused("bad-config", "securityScan"):
        kit.start("true")
    assert kit.started == []
    kit = Kit(tmp_path / "claude", {**GATE, "securityScan": "Required"}, host="claude", builds=False, codex=False)
    assert kit.start().exit == 0  # there the setting is read as before, and not here


# --------------------------------------------------------------------------- #
# Signing (L25)
# --------------------------------------------------------------------------- #

@posix
def test_l25_a_file_that_git_would_store_differently_is_named_at_the_start(tmp_path):
    """Its own attribute says so. Otherwise it would count as changed in every worktree, and every commit would be refused."""
    kit = Kit(tmp_path, GATE, files=PASSING)
    (kit.repo / "old.txt").write_bytes(b"one\r\ntwo\r\n")
    plain_git(kit.repo, "add", "old.txt")
    write(kit.repo / ".gitattributes", "*.txt text\n")
    plain_git(kit.repo, "add", ".gitattributes")
    plain_git(kit.repo, "commit", "-q", "-m", "crlf")
    commit = plain_git(kit.repo, "rev-parse", "HEAD")
    kit.do(lambda run: (run.record["start"].update(commit=commit), run.save()))
    with pytest.raises(Refusal, match="git add --renormalize") as caught:
        kit.start()
    assert (caught.value.code, caught.value.items) == ("not-normalized", ("old.txt",)) and kit.nothing_left()


SIGNS = "cat >/dev/null; echo '[GNUPG:] SIG_CREATED x' >&2; echo '-----BEGIN PGP SIGNATURE-----'; echo '-----END PGP SIGNATURE-----'"


def sign_with(kit: Kit, text: str) -> None:
    """Switch signing on, with a stand-in for GnuPG outside the project."""
    write(kit.top / "gpg", f"#!/bin/sh\necho called >> '{kit.top}/signed'\n{text}\n", 0o755)
    plain_git(kit.repo, "config", "commit.gpgsign", "true")
    plain_git(kit.repo, "config", "gpg.program", str(kit.top / "gpg"))


@posix
def test_l25_one_throwaway_commit_is_signed_on_no_branch(tmp_path):
    kit = Kit(tmp_path, GATE, files=PASSING, hooks={"pre-commit": f"git rev-parse HEAD > {tmp_path}/head; exit 0"})
    sign_with(kit, SIGNS)
    before = kit.project()
    assert kit.start().exit == 0 and kit.check["signing"] == "works"
    assert (kit.top / "signed").read_text().split() == ["called"] and kit.project() == before
    assert (tmp_path / "head").read_text().strip() == kit.record["start"]["commit"]  # the hooks see the starting commit


@posix
@pytest.mark.parametrize("program", ["echo 'no key' >&2; exit 2", "sleep 30"])
def test_l25_signing_that_fails_or_prompts_is_asked_and_never_switched_off_silently(tmp_path, monkeypatch, program):
    monkeypatch.setattr(ks, "SIGN_WAIT", 1.0)
    kit = Kit(tmp_path, GATE, files=PASSING, hooks={"pre-commit": "exit 0"})
    sign_with(kit, program)
    question = kit.asked("signing-failed")
    assert question.options == ("stop", "allow unsigned commits on this run's branches")
    assert kit.check["signing"] is None and kit.record["hooksAtStart"]["states"] == {}
    kit.asked("signing-failed")
    kit.choose("unsigned")
    calls = (kit.top / "signed").read_text()
    done = kit.start()
    assert done.exit == 0 and kit.check["signing"] == "unsigned" and (kit.top / "signed").read_text() == calls
    assert any("unsigned" in note for note in done.notes) and plain_git(kit.repo, "config", "commit.gpgsign") == "true"


@posix
def test_l25_a_commit_that_fails_for_another_reason_is_no_question_about_signing(tmp_path):
    kit = Kit(tmp_path, GATE, files=PASSING)
    sign_with(kit, SIGNS)
    plain_git(kit.repo, "config", "user.useConfigOnly", "true")
    plain_git(kit.repo, "config", "--unset", "user.email")
    with refused("git-failed"):
        kit.start()
    assert kit.check["signing"] is None and kit.nothing_left()


# --------------------------------------------------------------------------- #
# Hooks (L27)
# --------------------------------------------------------------------------- #


@posix
def test_l27_every_hook_that_did_not_pass_is_asked_and_only_the_named_one_is_skipped(tmp_path):
    kit = Kit(tmp_path, GATE, files=PASSING, hooks={**FAILING_HOOK, "prepare-commit-msg": "exit 0", "commit-msg": "echo bad message; exit 1"})
    question = kit.asked("hook-not-passed")
    assert question.items == ("pre-commit", "commit-msg")
    assert question.options == ("stop", "skip pre-commit for this run", "skip commit-msg for this run")
    assert "a secret scan" in question.text and "bad message" in question.text
    assert kit.record["hooksAtStart"]["states"] == {"pre-commit": "failed", "prepare-commit-msg": "passed", "commit-msg": "failed"}
    with refused("hook-not-failed", "prepare-commit-msg"):
        kit.choose("skip-hook", "prepare-commit-msg")
    kit.choose("skip-hook", "commit-msg")
    question = kit.asked("hook-not-passed")
    assert question.items == ("pre-commit",) and kit.record["hooksAtStart"]["states"]["commit-msg"] == "waived"
    kit.choose("skip-hook", "pre-commit")
    done = kit.start()
    assert done.data["hooks"] == {"pre-commit": "waived", "prepare-commit-msg": "passed", "commit-msg": "waived"}


@posix
def test_l27_a_hook_without_a_sample_is_not_tested_and_asks(tmp_path):
    kit = Kit(tmp_path, GATE, files=PASSING, tasks={"T1": ["new.rs"]}, hooks={"pre-commit": "exit 0"})
    question = kit.asked("hook-not-passed")
    assert "not tested" in question.text and kit.record["hooksAtStart"]["states"] == {"pre-commit": "not tested"}


@posix
def test_l27_a_type_without_a_sample_is_said(tmp_path):
    kit = Kit(tmp_path, GATE, files=PASSING, tasks={"T1": ["app.py", "new.rs"]}, hooks={"pre-commit": "exit 0"})
    done = kit.start()
    assert done.exit == 0 and any(".rs" in note for note in done.notes)


# --------------------------------------------------------------------------- #
# Interruptions (section 4, A12.10)
# --------------------------------------------------------------------------- #


@posix
def test_a12_10_a_kill_at_the_saved_result_loses_nothing_and_leaves_no_worktree(tmp_path):
    kit = Kit(tmp_path)
    there: list[list[Path]] = []

    def fault(name: str) -> None:
        if name == "start-result-saved":
            there.append(kit.throwaways)  # also a kill that cleans up nothing leaves none
            raise Killed
    with pytest.raises(Killed):
        kit.start(fault=fault)
    assert there == [[]] and kit.nothing_left()
    assert kit.check["failed"] == [TWO] and kit.check["done"] is False
    assert kit.record["plan"]["path"] == PLAN_PATH and (kit.dir / "inputs" / "PLAN.md").exists()
    kit.choose("skip-test", TWO)  # the saved result is enough for an answer
    with pytest.raises(Killed):
        kit.start(fault=killed_at("check-recorded"))
    assert kit.nothing_left() and [choice["name"] for choice in kit.record["choices"]] == [TWO]
    assert kit.start().exit == 0 and kit.results[-1]["tests"] == {ONE: "passed"}


@posix
@pytest.mark.parametrize(("ready", "code"), [
    ({"config": {**GATE, "securityScan": "required"}, "files": PASSING}, "scan-required"),
    ({"config": GATE, "files": PASSING, "hooks": FAILING_HOOK}, "hook-not-passed"),
    ({"config": GATE, "files": {**PASSING, "shop/__init__.py": ""}}, "import-origins"),
    ({"config": GATE | {"target": {"baselineGate": "exit 1"}}}, "starting-check-failed"),
])
def test_a12_10_a_kill_before_any_question_is_asked_leaves_it_unanswered(tmp_path, ready, code):
    kit = Kit(tmp_path, **ready)
    with pytest.raises(Killed):
        kit.start(fault=killed_at("start-result-saved"))
    assert kit.nothing_left() and kit.check["done"] is False
    kit.asked(code)


@posix
def test_a_kill_while_the_plan_is_saved_never_leaves_a_plan_that_counts_as_checked(tmp_path):
    kit = Kit(tmp_path, GATE, files=PASSING)
    kit.revise()
    kit.start()
    kit.plan({"T1": ["app.py"]})
    with pytest.raises(Killed):
        kit.start(fault=killed_at("record-saved"))
    assert kit.check["done"] is False
    assert kit.start().exit == 0 and (kit.dir / "inputs" / "PLAN.md").read_text(encoding="utf-8") == kit.plan()


@posix
def test_a12_10_one_worktree_at_a_time(tmp_path):
    kit = Kit(tmp_path, GATE, files=PASSING, hooks={"pre-commit": "exit 0"})
    seen: list[int] = []
    kit.start(fault=lambda name: seen.append(len(kit.throwaways)))
    assert max(seen) == 1 and kit.nothing_left()
    made = [item for item in kit.record["items"] if item["type"] == "worktree" and item["why"] != "integration"]
    assert len(made) == 2 and {item["state"] for item in made} == {"removed"}


@posix
def test_a12_10_a_worktree_that_cannot_be_deleted_is_said_and_stays_recorded(tmp_path, monkeypatch):
    kit = Kit(tmp_path, host="claude", tasks=TASKS)
    kit.revise()
    monkeypatch.setattr(krun_worktree, "_delete_all", lambda root, rel: [rel])  # as when a program of the machine holds a file open
    done = kit.start()
    assert done.exit == 0 and any(str(kit.throwaways[0]) in note and "krun sweep" in note for note in done.notes)
    with refused("throwaway-exists"):
        kit.start()
    assert kit.check["done"] is False


@posix
def test_a_run_that_has_started_tasks_is_not_started_again(tmp_path):
    kit = Kit(tmp_path, GATE, files=PASSING)
    kit.start()
    kit.do(lambda run: (run.record["plan"].update(commit="a" * 40), krun_record.move(run, "T1", "running", attempt=attempt(run))))
    with refused("already-frozen"):
        kit.start()
    assert kit.check["done"] is True


# --------------------------------------------------------------------------- #
# The real sandbox
# --------------------------------------------------------------------------- #


@pytest.mark.codex_local
@posix
def test_the_whole_start_in_the_real_sandbox(tmp_path):
    program = shutil.which("codex")
    if program is None:
        pytest.skip("codex program not found")
    ground = Path(os.environ.get("KATA_CODEX_LOCAL_DIR") or Path(__file__).resolve().parents[2] / ".kata").resolve()
    if krun_env.lies_in(ground, krun_env.DEFAULT_DEPS.temp_dirs):
        pytest.skip("this checkout lies in a temporary folder; KATA_CODEX_LOCAL_DIR names another place")
    ground.mkdir(parents=True, exist_ok=True)
    base = Path(tempfile.mkdtemp(prefix="codex-local-", dir=ground))
    (tmp_path / "codex-home").mkdir()
    try:
        kit = Kit(base, hooks={"pre-commit": "git diff --cached --name-only | grep -q app.py"}, codex=False)
        kit.deps = krun_env.Deps(environ={**krun_env.operator_environ(), "CODEX_HOME": str(tmp_path / "codex-home")},
                                 install_root=kit.top / "install", home=kit.top / "home")
        escape = f"echo x > '{kit.repo}/written'"
        assert kit.asked("starting-check-failed", scan=escape).items == (TWO,)
        kit.choose("skip-test", TWO)
        done = kit.start(escape)
        assert done.exit == 0 and done.data["hooks"] == {"pre-commit": "passed"} and kit.nothing_left()
        assert kit.check["scan"] == "failed" and not (kit.repo / "written").exists()
    finally:
        shutil.rmtree(base)  # ``ground`` stays: another test may be using it
