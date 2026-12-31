"""Tests for krun.py (plan task T20): every operation through ``main``, with real Git, real records and the real modules.

Only the sandbox program is a stand-in: ``fake_codex`` confines nothing. The last part starts the command as a process from a
copy of Kata that the real installer code built, in a temporary folder.
"""
from __future__ import annotations

import ast
import inspect
import json
import os
import re
import shutil
import subprocess
import sys
from argparse import Namespace
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import NamedTuple

import pytest
import test_install_set as set_kit
from krun_runkit import PLAN_PATH, RUN_ID, SESSION, make_run, plan_text
from krun_testkit import copy_run, fake_codex, make_deps, make_repo, plain_git, put_text

import install_set
import krun
import krun_env
import krun_fingerprint
import krun_git
import krun_hooks
import krun_process
import krun_pushblock
import krun_record
import krun_worktree
from krun_env import OpResult, Question, Refusal
from krun_record import open_run

posix = pytest.mark.skipif(os.name == "nt", reason="Windows unverified")
pytestmark = posix

FILES = {
    ".gitignore": ".kata/\n/INTENT.md\n/kata.config\n__pycache__/\n", "a.txt": "a\n", "b.txt": "b\n",
    "notes/run.md": "notes\n", ".planning/specs/sample/specs.json": "{}\n",
}
TASKS = {"T1": ["a.txt"], "T2": ["b.txt"]}
INTEGRATION = f"kata/{RUN_ID}/integration"
SESSIONS = {"codex": "CODEX_THREAD_ID", "claude": "CLAUDE_CODE_SESSION_ID"}
KEYS = ["op", "ok", "exit", "runId", "data", "refusal", "question", "notes"]


def write(path: Path, text: str, mode: int = 0o644) -> Path:
    put_text(path, text)
    path.chmod(mode)
    return path


@pytest.fixture(autouse=True)
def quiet_machine(tmp_path_factory, monkeypatch) -> None:
    """No program of this machine, no host around the tests and no setting of the operator changes an answer."""
    me = krun_process.Entry(os.getpid(), 1, krun_process.datetime.now(krun_process.UTC), "python", "/")
    monkeypatch.setattr(krun_process, "can_inspect", lambda: True)
    monkeypatch.setattr(krun_process, "list_processes", lambda: [me])
    for name in ("CODEX_THREAD_ID", "CODEX_SESSION_ID", "CLAUDE_CODE_SESSION_ID", "CODEX_HOME"):
        monkeypatch.delenv(name, raising=False)
    home = tmp_path_factory.mktemp("home")
    for name, value in (("HOME", home), ("USERPROFILE", home), ("XDG_CONFIG_HOME", home / "config")):
        monkeypatch.setenv(name, str(value))


class Installed(NamedTuple):
    root: Path
    set: Path
    home: Path


def install(top: Path, commit: str = "a" * 40, files: Mapping[str, str] | None = None, **more) -> Installed:
    """A small Kata, installed for Codex by the real installer code, with a stand-in for ``uv``."""
    top = Path(os.path.realpath(top))
    source = set_kit._source(top / "source")
    for name, text in (files or {}).items():
        write(source / name, text)
    write(top / "bin" / "uv", "", 0o755)
    deps = make_deps(run=set_kit.FakeUv(), environ={"PATH": str(top / "bin")})
    built = install_set.build(source, commit, "codex", "/tools/python", top / "root", deps=deps, **more)
    set_kit._install(built, top / "home")
    return Installed(top / "root", built, top / "home")


@pytest.fixture(scope="module")
def installed(tmp_path_factory) -> Installed:
    return install(tmp_path_factory.mktemp("installed"))


class Answer(NamedTuple):
    exit: int
    json: dict
    lines: list[dict]  # what this call added to the action log

    @property
    def code(self) -> str | None:
        return (self.json["refusal"] or self.json["question"] or {}).get("code")

    @property
    def text(self) -> str:
        return json.dumps(self.json)


class Base:
    """A repository, the surroundings of a session, and ``krun`` as the conductor calls it."""

    def __init__(self, tmp_path: Path, installed: Installed, capsys, host: str = "codex") -> None:
        self.top = Path(os.path.realpath(tmp_path))
        self.repo = self.top / "main"
        self.host, self.capsys = host, capsys
        self.fake = self.top / "bin"
        fake_codex(self.fake)
        path = os.pathsep.join([str(self.fake), os.environ["PATH"]])
        self.deps = make_deps(install_root=installed.root, home=self.top / "home", environ={**os.environ, "PATH": path, SESSIONS[host]: SESSION})
        self.run_id = RUN_ID

    def environ(self, **changes: str | None) -> krun_env.Deps:
        """The same ``Deps`` with other variables. None removes one."""
        environ = {**self.deps.environ, **changes}
        return replace(self.deps, environ={name: value for name, value in environ.items() if value is not None})

    def main(self, *argv: str, deps: krun_env.Deps | None = None) -> Answer:
        """``krun.main`` with exactly these arguments. Every call has to print one JSON object and nothing else."""
        before = self.log()
        self.capsys.readouterr()
        code = krun.main([os.fspath(part) for part in argv], deps or self.deps)
        out = self.capsys.readouterr().out
        assert out.endswith("\n") and out.count("\n") == 1, out
        answer = json.loads(out)
        assert list(answer) == KEYS and answer["exit"] == code and answer["ok"] == (code == 0), answer
        assert "Traceback" not in out and "PATH" not in str(answer["refusal"])
        after = self.log()
        assert after[: len(before)] == before
        return Answer(code, answer, after[len(before):])

    def krun(self, op: str, *more: str, deps: krun_env.Deps | None = None) -> Answer:
        """One operation on the run."""
        return self.main(op, "--repo", self.repo, "--run", self.run_id, *more, deps=deps)

    @property
    def common(self) -> Path:
        return self.repo / ".git"

    @property
    def dir(self) -> Path:
        return self.common / "kata" / "runs" / self.run_id

    @property
    def record(self) -> dict:
        return json.loads((self.dir / "record.json").read_text(encoding="utf-8"))

    def log(self) -> list[dict]:
        path = self.dir / "actions.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def edit(self, change: Callable[[dict], object]) -> None:
        with open_run(self.repo, self.run_id, SESSION, write=True, op="resume", deps=self.deps) as run:
            change(run.record)

    def refs(self) -> dict[str, str]:
        listing = plain_git(self.repo, "for-each-ref", "--format=%(refname) %(objectname)")
        return dict(line.split(" ") for line in listing.splitlines())

    def move(self, branch: str = INTEGRATION) -> tuple[str, str]:
        """Something else commits on a branch. Returns the commit before and after."""
        old = self.refs()[f"refs/heads/{branch}"]
        new = plain_git(self.repo, "commit-tree", f"{old}^{{tree}}", "-p", old, "-m", "by hand")
        plain_git(self.repo, "update-ref", f"refs/heads/{branch}", new, old)
        return old, new


_task_start = krun_worktree.op_task_start  # the real one, also while ``reached`` stands in its place
_ready: dict[str, Path] = {}  # a prepared run by its arguments. Each test works in its own copy.


@pytest.fixture(scope="module", autouse=True)
def ready_folder(tmp_path_factory):
    _ready[""] = tmp_path_factory.mktemp("ready")
    yield
    _ready.clear()


class Kit(Base):
    """A run with a push block, an integration worktree and the started task T1."""

    def __init__(self, tmp_path: Path, installed: Installed, capsys, host: str = "codex", **record) -> None:
        super().__init__(tmp_path, installed, capsys, host)
        key = json.dumps([host, record], sort_keys=True)
        if key not in _ready:
            _ready[key] = self._prepare(host, record)
        copy_run(_ready[key], self.top, RUN_ID)
        self.edit(lambda known: known.update(pushBlock=krun_pushblock.install(self.repo, RUN_ID)))
        self.hook = self.common / "hooks" / "pre-push"
        self.integration = Path(self.record["integration"]["path"])
        self.task = Path(self.record["tasks"]["T1"]["attempts"][0]["path"])

    def _prepare(self, host: str, record: dict) -> Path:
        top = Path(os.path.realpath(_ready[""])) / str(len(_ready))
        deps = replace(self.deps, install_root=top / "install")
        repo = make_run(top, TASKS, host, deps=deps, files=FILES, codexBuilds=host == "codex", **record).repo
        for sample in (repo / ".git" / "hooks").glob("*.sample"):
            sample.unlink()
        with open_run(repo, RUN_ID, SESSION, write=True, op="test", deps=deps) as run:
            krun_worktree.create_integration(run)
            _task_start(run, Namespace(**{**ARGS["task-start"].given, "continue": False}))
        return top


@pytest.fixture
def kit(tmp_path, installed, capsys) -> Kit:
    return Kit(tmp_path, installed, capsys)


# --------------------------------------------------------------------------- #
# The table of operations (L32)
# --------------------------------------------------------------------------- #


class Example(NamedTuple):
    """One complete call: its arguments, and what the operation has to get for them."""

    argv: tuple[str, ...]
    given: dict


ARGS: dict[str, Example] = {
    "question": Example(("--scope", "run", "--text", "Which one?", "--option", "a", "b", "--option", "c"),
                        {"scope": "run", "task": None, "text": "Which one?", "option": ["a", "b", "c"]}),
    "answer": Example(("--id", "1", "--answer", "the first"), {"id": 1, "answer": "the first"}),
    "choice": Example(("--kind", "accept-main-change", "--shown", "ab", "--answer", "yes"),
                      {"kind": "accept-main-change", "name": None, "scope": None, "reason": None, "shown": "ab", "answer": "yes"}),
    "save": Example(("--name", "understand.md", "--from", "notes/run.md"), {"name": "understand.md", "from": "notes/run.md"}),
    "task-start": Example(("--task", "T1", "--continue"), {
        "task": "T1", "retry": False, "continue": True, "repair": None, "worker": None}),
    "task-stopped": Example(("--task", "T1", "--host-confirmed"), {"task": "T1", "host_confirmed": True}),
    "stop-check": Example(("--task", "T1", "--worker-replied", "yes"), {"task": "T1", "worker_replied": "yes"}),
    "integrate": Example(("--task", "T1"), {"task": "T1"}),
    "restore-integration": Example(("--fingerprint", "1"), {"fingerprint": 1}),
    "fingerprint": Example(("--compare", "1"), {"role": None, "compare": 1}),
    "install-packages": Example(("--task", "T1", "--approved", "yes"), {"task": "T1", "approved": "yes"}),
    "start-checks": Example(("--plan", PLAN_PATH, "--scan", "scan ."), {"plan": PLAN_PATH, "scan": "scan ."}),
    "integration-check": Example((), {}),
    "check": Example(("--level", "evaluation", "--fingerprint", "1", "--select", "x", "y"),
                     {"level": "evaluation", "fingerprint": 1, "select": ["x", "y"]}),
    "verdict": Example(("--fingerprint", "1", "--evaluator", "PASS", "--report", "e.md", "--unverified", "AC-1", "--unverified", "AC-2"),
                       {"fingerprint": 1, "evaluator": "PASS", "report": "e.md", "unverified": ["AC-1", "AC-2"]}),
    "record-check": Example(("--level", "task", "--result", "r.json", "--task", "T1"),
                            {"level": "task", "result": "r.json", "task": "T1", "fingerprint": None}),
    "register-copy": Example(("--purpose", "benchmark", "--path", "/x"), {"purpose": "benchmark", "path": "/x"}),
    "sweep": Example((), {}),
    "close": Example(("--incomplete",), {"incomplete": True}),
    "close-old": Example(("--operator-confirms", "it ended"), {"operator_confirms": "it ended"}),
    "status": Example((), {}),
    "resume": Example((), {"operator_confirms": None}),
    "task-commit": Example(("--task", "T1", "--file", "a.txt", "--file", "b.txt", "--message", "m"),
                           {"task": "T1", "file": ["a.txt", "b.txt"], "message": "m"}),
    "commit": Example(("--kind", "closeout", "--from-main", "notes/run.md", "--message", "m"),
                      {"kind": "closeout", "file": None, "from_main": ["notes/run.md"], "message": "m"}),
    "record-commit": Example(("--kind", "task", "--commit", "a" * 40, "--task", "T1"), {"kind": "task", "commit": "a" * 40, "task": "T1"}),
}
#: The operations that need no run.
WITHOUT_RUN = {"verify-install", "preflight", "begin", "reclaim"}
#: The table of L32, and which of them change nothing.
OPERATIONS = {*ARGS, *WITHOUT_RUN}
READ_ONLY = {"verify-install", "preflight", "status"}
AFTER_MOVE = ("resume", "question", "answer", "save", "sweep", "close", "close-old", "record-commit")
CHANGING = sorted(set(ARGS) - READ_ONLY)


class Reached(NamedTuple):
    ops: list[tuple[str, Namespace]]


@pytest.fixture
def reached(monkeypatch) -> Reached:
    """Notes each operation that ``main`` gets to, instead of doing it."""
    seen = Reached([])

    def note(op: str) -> Callable:
        def act(run: krun_record.Run, args: Namespace) -> OpResult:
            seen.ops.append((op, args))
            return OpResult({"commit": "c" * 40, "files": ["a.txt"]}, notes=("a note",))
        return act

    for op, (module, name) in krun.OPERATIONS.items():
        assert callable(getattr(module, name))
        monkeypatch.setattr(module, name, note(op))
    return seen


def test_a_b3_every_operation_is_in_exactly_one_list():
    """An operation that is in neither list, or in both, has no agreed protection."""
    assert set(krun.operations()) == OPERATIONS
    assert set(krun.READ_ONLY) == READ_ONLY
    assert set(krun.GUARDED) == OPERATIONS - READ_ONLY
    assert set(krun.OPERATIONS) == set(ARGS)
    assert set(krun.AFTER_MOVE) == set(AFTER_MOVE)


def test_a_b3_an_operation_in_neither_list_is_guarded_all_the_same(kit, reached, monkeypatch):
    monkeypatch.setattr(krun, "GUARDED", tuple(op for op in krun.GUARDED if op != "question"))
    kit.move()
    monkeypatch.setattr(krun, "AFTER_MOVE", ())
    assert kit.krun("question", *ARGS["question"].argv).code == "integration-moved" and reached.ops == []


@pytest.mark.parametrize("op", sorted(ARGS))
def test_l32_every_option_reaches_the_operation_with_its_type(kit, reached, op):
    answer = kit.krun(op, *ARGS[op].argv)
    assert answer.exit == 0, answer.text
    [(done, args)] = reached.ops
    assert done == op and vars(args) == ARGS[op].given


def _reads(function: Callable) -> set[str]:
    """The names that an ``op_`` function, and what it hands ``args`` to in its module, read from ``args``."""
    tree = ast.parse(inspect.getsource(sys.modules[function.__module__]))
    known = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    waiting, seen, found = [function.__name__], set(), set()
    while waiting:
        name = waiting.pop()
        if name in seen:
            continue
        seen.add(name)
        for node in ast.walk(known[name]):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "args":
                found.add(node.attr)
            elif isinstance(node, ast.Call):
                called = getattr(node.func, "id", None)
                passed = [part.id for part in node.args if isinstance(part, ast.Name)]
                if called == "getattr" and passed[:1] == ["args"]:
                    found.add(node.args[1].value)
                elif called in known and "args" in passed:
                    waiting.append(called)
    return found


@pytest.mark.parametrize("op", sorted(ARGS))
def test_l32_the_parser_gives_exactly_what_the_operation_reads(op):
    module, name = krun.OPERATIONS[op]
    assert _reads(getattr(module, name)) == set(ARGS[op].given)


#: Values that an option takes. Everything else is refused before the operation starts.
CLOSED = [
    ("question", "--id", None), ("answer", "--id", "one"), ("answer", "--answer", None), ("fingerprint", "--compare", "x"),
    ("stop-check", "--worker-replied", "maybe"), ("check", "--fingerprint", "x"), ("task-commit", "--message", None),
    ("close-old", "--operator-confirms", None), ("integrate", "--task", None), ("record-commit", "--commit", None),
]


@pytest.mark.parametrize("op, option, value", CLOSED)
def test_l32_wrong_arguments_are_refused_before_anything_runs(kit, reached, op, option, value):
    """``value`` None leaves the option out, or gives one that the operation does not have."""
    argv = list(ARGS[op].argv)
    if option in argv:
        at = argv.index(option)
        argv[at:at + 2] = [] if value is None else [option, value]
    else:
        argv += [option, value or "1"]
    answer = kit.krun(op, *argv)
    assert (answer.exit, answer.code, answer.json["op"]) == (2, "bad-arguments", op) and reached.ops == []
    assert len(answer.lines) == 1 and answer.lines[0]["exit"] == 2


@pytest.mark.parametrize("op", ["push", "fetch", "pull", "tag", "reset", "rebase", "amend", "git", "publish", "merge", "", "--help", "-h", None])
def test_l32_no_operation_publishes_fetches_or_rewrites(kit, reached, op):
    answer = kit.main(*([op] if op is not None else []), *(["--repo", str(kit.repo), "--run", RUN_ID] if op else []))
    assert (answer.exit, answer.code, answer.json["op"]) == (2, "bad-arguments", None) and reached.ops == []


def test_l32_an_option_is_not_shortened(kit, reached):
    assert kit.krun("close", "--incomp").code == "bad-arguments" and reached.ops == []


def test_l32_text_that_looks_like_an_option_can_be_given(kit, reached):
    assert kit.krun("answer", "--id", "1", "--answer=-no").exit == 0
    assert reached.ops[0][1].answer == "-no"


# --------------------------------------------------------------------------- #
# The guard (L12, L25, L34)
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("op", CHANGING)
def test_a_b3_without_the_right_to_write_nothing_starts(kit, reached, op):
    folder = kit.common / "refs"
    folder.chmod(0o500)
    try:
        answer = kit.krun(op, *ARGS[op].argv)
    finally:
        folder.chmod(0o755)
    assert (answer.exit, answer.code) == (4, "git-not-writable") and reached.ops == []
    assert [line["exit"] for line in answer.lines] == [4]


@pytest.mark.parametrize("op", CHANGING)
def test_a_b3_a_planted_filter_is_refused_by_name(kit, reached, op):
    plain_git(kit.repo, "config", "filter.planted.clean", "sh planted.sh")
    answer = kit.krun(op, *ARGS[op].argv)
    assert (answer.exit, answer.code) == (2, "git-filter") and reached.ops == []
    assert "filter.planted.clean" in answer.json["refusal"]["message"] and answer.json["refusal"]["items"] == ["filter.planted.clean"]


@pytest.mark.parametrize("change", ["file", "gone", "setting"])
@pytest.mark.parametrize("op", CHANGING)
def test_a_b3_a_lost_push_block_is_said_and_stops_nothing(kit, reached, op, change):
    if change == "setting":
        plain_git(kit.repo, "config", "core.hooksPath", "elsewhere")
    elif change == "gone":
        kit.hook.unlink()
    else:
        write(kit.hook, f"#!/bin/sh\ntouch '{kit.top}/started'\nexit 0\n", 0o755)
    answer = kit.krun(op, *ARGS[op].argv)
    assert answer.exit == 0 and [done for done, _ in reached.ops] == [op]
    assert sum("no longer active" in note for note in answer.json["notes"]) == 1 and "a note" in answer.json["notes"]
    assert kit.record["pushBlock"]["state"] == "no longer active"
    assert not (kit.top / "started").exists()


def test_a_b3_an_intact_push_block_is_not_mentioned_and_not_started(kit, reached):
    write(kit.hook, kit.hook.read_text(encoding="utf-8"), 0o755)
    answer = kit.krun("sweep")
    assert answer.json["notes"] == ["a note"] and kit.record["pushBlock"]["state"] == "active"


@pytest.mark.parametrize("place", ["integration", "task"])
def test_l25_the_settings_of_the_worktrees_are_read_too(kit, reached, place):
    plain_git(kit.repo, "config", "extensions.worktreeConfig", "true")
    plain_git(getattr(kit, place), "config", "--worktree", "merge.planted.driver", "sh planted.sh")
    answer = kit.krun("task-commit", *ARGS["task-commit"].argv)
    assert (answer.exit, answer.code) == (2, "git-merge-driver") and reached.ops == []
    # An operation that names no task works in no task worktree.
    assert (kit.krun("integration-check").code == "git-merge-driver") == (place == "integration")


def test_l25_a_run_without_codex_workers_keeps_the_projects_filters(tmp_path, installed, capsys, reached):
    kit = Kit(tmp_path, installed, capsys, host="claude")
    plain_git(kit.repo, "config", "filter.planted.clean", "sh planted.sh")
    assert kit.krun("sweep").exit == 0


@pytest.mark.parametrize("gone", ["folder", "link"])
def test_l12_a_lost_worktree_does_not_stop_the_way_out(kit, reached, gone):
    shutil.rmtree(kit.integration)
    if gone == "link":
        (kit.top / "other").mkdir()
        kit.integration.symlink_to(kit.top / "other")
    for op in ("resume", "sweep", "close", "close-old"):
        assert kit.krun(op, *ARGS[op].argv).exit == 0, op


@pytest.mark.parametrize("op", CHANGING)
def test_c_m5_a_moved_integration_branch(kit, reached, op):
    old, new = kit.move()
    answer = kit.krun(op, *ARGS[op].argv)
    if op in AFTER_MOVE:
        assert answer.exit == 0 and [done for done, _ in reached.ops] == [op]
    else:
        assert (answer.exit, answer.code) == (2, "integration-moved") and reached.ops == []
        assert old in answer.json["refusal"]["message"] and new in answer.json["refusal"]["message"]
        assert answer.json["refusal"]["items"] == [old, new]


def test_c_m5_the_way_out_works_for_real_after_a_move(kit):
    """The same with the real functions: nobody is stuck, and the commit of somebody else stays."""
    _, new = kit.move()
    for op, *argv in (("question", *ARGS["question"].argv), ("answer", *ARGS["answer"].argv), ("save", *ARGS["save"].argv), ("resume",), ("sweep",),
                      ("close-old", *ARGS["close-old"].argv)):
        assert (answer := kit.krun(op, *argv)).exit == 0, answer.text
    assert kit.refs()[f"refs/heads/{INTEGRATION}"] == new and krun_record.locks(kit.repo) == []


def test_c_m5_a_deleted_integration_branch_is_a_moved_one(kit, reached):
    old = kit.refs()[f"refs/heads/{INTEGRATION}"]
    plain_git(kit.repo, "update-ref", "-d", f"refs/heads/{INTEGRATION}")
    answer = kit.krun("integrate", *ARGS["integrate"].argv)
    assert answer.code == "integration-moved" and old in answer.json["refusal"]["message"] and reached.ops == []
    assert kit.krun("resume").exit == 0


def test_c_m5_a_run_whose_begin_was_stopped_only_goes_the_way_out(kit, reached):
    kit.edit(lambda known: known["integration"].update(path=None, commit=None))
    assert kit.krun("start-checks", *ARGS["start-checks"].argv).code == "begin-not-finished" and reached.ops == []
    assert kit.krun("close").exit == 0


def test_b_m2_task_start_after_record_and_git_disagree(kit):
    """The branch of a stopped ``task-start`` exists and is only planned in the record."""
    kit.edit(lambda known: known["items"].append(
        {"id": 90, "type": "branch", "name": f"kata/{RUN_ID}/task/T2", "state": "planned", "why": "task T2"}))
    before = kit.refs()
    answer = kit.krun("task-start", "--task", "T2")
    assert (answer.exit, answer.code) == (2, "resume-needed") and "resume" in answer.json["refusal"]["message"]
    assert kit.refs() == before and "T2" not in kit.record["tasks"] and not kit.task.with_name("T2").exists()
    assert kit.krun("resume").exit == 0 and kit.krun("task-start", "--task", "T2").exit == 0


# --------------------------------------------------------------------------- #
# Whose run it is, and in which environment it works
# --------------------------------------------------------------------------- #


def test_l6_another_session_can_only_look_or_take_over(kit):
    other = kit.environ(CODEX_THREAD_ID="session-2")
    answer = kit.krun("sweep", deps=other)
    assert (answer.exit, answer.code) == (2, "other-session") and [line["session"] for line in answer.lines] == ["session-2"]
    assert kit.krun("status", deps=other).json["data"]["thisSession"] is False
    asked = kit.krun("resume", deps=other)
    assert (asked.exit, asked.code) == (3, "confirm-resume") and asked.json["refusal"] is None and list(asked.json["question"]) == [
        "code", "text", "options", "items"]


@pytest.mark.parametrize("op", [op for op in sorted(ARGS) if op != "status"])
def test_l6_a_session_of_the_other_host_is_refused(kit, reached, op):
    answer = kit.krun(op, *ARGS[op].argv, deps=kit.environ(CODEX_THREAD_ID=None, CLAUDE_CODE_SESSION_ID="x"))
    assert (answer.exit, answer.code) == (2, "other-host") and reached.ops == []


def test_l6_status_answers_every_session_and_writes_nothing_but_the_log(kit):
    before = kit.refs(), kit.record
    (kit.common / "refs").chmod(0o500)
    try:
        answer = kit.krun("status", deps=kit.environ(CODEX_THREAD_ID=None, CLAUDE_CODE_SESSION_ID="x"))
    finally:
        (kit.common / "refs").chmod(0o755)
    assert answer.exit == 0 and answer.json["data"]["tasks"]["T1"]["state"] == "running" and len(answer.lines) == 1
    assert (kit.refs(), kit.record) == before


def test_l6_status_answers_where_the_record_cannot_be_written(kit):
    """As in the sandbox of Codex, where the conductor may ask first."""
    write(kit.dir / "actions.jsonl", "")
    (kit.dir / "actions.jsonl").chmod(0o400)
    try:
        answer = kit.krun("status")
    finally:
        (kit.dir / "actions.jsonl").chmod(0o644)
    assert answer.exit == 0 and any("log" in note for note in answer.json["notes"]) and answer.lines == []


@pytest.mark.parametrize("op, host", [("status", "codex"), ("resume", "codex"), ("status", "claude")])
def test_l9_a_run_without_a_record_is_answered_for_its_host(tmp_path, installed, capsys, op, host):
    kit = Kit(tmp_path, installed, capsys, host=host)
    kit.run_id = "20260101-gone-0000"
    plain_git(kit.repo, "branch", "kata/20260101-gone-0000/integration")
    answer = kit.krun(op)
    assert (answer.exit, answer.code, answer.json["runId"]) == (2, "no-run", "20260101-gone-0000")
    assert ("kata_restore.py" in answer.text) == (host == "claude") and "kata/20260101-gone-0000/integration" in answer.text


def test_l32_another_checkout_is_not_the_main_one(kit, reached):
    """A command that got a worktree as ``--repo`` would take it for the operator's checkout."""
    answer = kit.main("sweep", "--repo", str(kit.task), "--run", RUN_ID)
    assert (answer.exit, answer.code) == (2, "other-checkout") and str(kit.repo) in answer.text and reached.ops == []


def test_am_43_a_git_in_a_temporary_folder_is_not_started(kit, monkeypatch):
    """A sandboxed worker can write there, and the folder can be the first on ``PATH``."""
    planted = kit.top / "tmp"
    write(planted / "git", f"#!/bin/sh\ntouch '{kit.top}/started'\nexec /usr/bin/git \"$@\"\n", 0o755)
    monkeypatch.setenv("PATH", f"{planted}{os.pathsep}{os.environ['PATH']}")
    deps = replace(kit.deps, temp_dirs=(planted,))
    for op in ("sweep", "status"):
        assert kit.krun(op, deps=deps).exit == 0
    assert kit.main("preflight", "--repo", str(kit.repo), "--host", "codex", deps=deps).exit == 0
    assert not (kit.top / "started").exists()
    kit.krun("sweep")
    assert (kit.top / "started").exists(), "the planted program would have been found"


def test_l12_operations_run_in_the_commands_own_environment(kit, monkeypatch):
    seen = {}

    def look(run, args):
        seen.update(os.environ)
        return OpResult({})

    monkeypatch.setenv("GIT_DIR", "/nowhere")
    monkeypatch.setattr(krun.OPERATIONS["sweep"][0], "op_sweep", look)
    before = dict(os.environ)
    assert kit.krun("sweep").exit == 0
    assert "GIT_DIR" not in seen and seen["GIT_CONFIG_KEY_0"] == "core.hooksPath" and dict(os.environ) == before


# --------------------------------------------------------------------------- #
# One JSON object and one line in the log for every call
# --------------------------------------------------------------------------- #


def _raise(error: BaseException) -> Callable:
    def act(run, args):
        run.record["surface"] = "changed"
        print("noise on standard output")
        raise error
    return act


OUTCOMES = {
    "done": (lambda run, args: OpResult({"commit": "c" * 40, "files": ["a.txt"]}), 0),
    "failed": (lambda run, args: OpResult({"files": []}, 1, ("why",)), 1),
    "refused": (_raise(Refusal("some-rule", "not so", ("x",))), 2),
    "asked": (_raise(Question("some-question", "Which one?", ("a", "b"), ("x",))), 3),
    "not writable": (_raise(Refusal("git-not-writable", "no", exit=4)), 4),
    "leftover": (lambda run, args: OpResult({}, 5), 5),
    "crashed": (_raise(RuntimeError("secret words of the operator")), 70),
    "interrupted": (_raise(KeyboardInterrupt()), 70),
    "left": (_raise(SystemExit(0)), 70),
}


@pytest.mark.parametrize("name", OUTCOMES)
def test_l32_every_outcome_is_one_object_and_one_line(kit, monkeypatch, name):
    act, code = OUTCOMES[name]
    monkeypatch.setattr(krun.OPERATIONS["sweep"][0], "op_sweep", act)
    try:
        answer = kit.krun("sweep")
    except KeyboardInterrupt:  # it would end the whole test run, and no test would be named
        pytest.fail("an interrupt left main")
    assert (answer.exit, answer.json["op"], answer.json["runId"]) == (code, "sweep", RUN_ID)
    assert (answer.json["refusal"] is not None) == (code in (2, 4, 70)) and (answer.json["question"] is not None) == (code == 3)
    [line] = answer.lines
    assert (line["op"], line["exit"], line["session"], line["args"], line["approvalMode"]) == ("sweep", code, SESSION, {}, "automatic")
    assert (line["commit"], line["files"]) == (("c" * 40, ["a.txt"]) if name == "done" else (None, []))
    assert kit.record["surface"] == "unknown", "what a stopped operation had changed is not saved"
    if code == 70:
        assert "secret" not in answer.text and answer.code == "internal-error" and "resume" in answer.json["refusal"]["message"]


def test_l32_a_refusal_before_the_operation_is_logged_with_its_arguments(kit):
    kit.move()
    [line] = kit.krun("integrate", "--task", "T1").lines
    assert (line["op"], line["exit"], line["args"]) == ("integrate", 2, {"task": "T1"})


def test_l32_what_cannot_be_logged_is_still_one_object(kit):
    for argv in ((), ("sweep",), ("sweep", "--repo", str(kit.top / "nothing"), "--run", RUN_ID), ("sweep", "--repo", str(kit.repo), "--run", "../x"),
                 ("sweep", "--repo", str(kit.repo), "--run", "20260101-gone-0000"), ("begin", "--repo", str(kit.repo))):
        answer = kit.main(*argv)
        assert answer.exit == 2 and answer.json["refusal"] and answer.lines == []


def test_l32_a_damaged_record_is_named(kit):
    write(kit.dir / "record.json", "{")
    assert (answer := kit.krun("status")).exit == 2 and answer.code == "record-unreadable"


# --------------------------------------------------------------------------- #
# begin
# --------------------------------------------------------------------------- #


class Fresh(Base):
    """A repository without a run."""

    def __init__(self, tmp_path: Path, installed: Installed, capsys, host: str = "codex", files: Mapping[str, str] = FILES) -> None:
        super().__init__(tmp_path, installed, capsys, host)
        make_repo(self.top, files=files)
        for sample in (self.common / "hooks").glob("*.sample"):
            sample.unlink()
        self.head = plain_git(self.repo, "rev-parse", "HEAD")

    def options(self, **changes: str | tuple | None) -> list[str]:
        """The options of a complete ``begin``. None leaves one out, a tuple repeats it, "" is an option without a value."""
        given = {"repo": str(self.repo), "host": self.host, "slug": "sample", "start-commit": self.head, "approval": "automatic", "attended": "",
                 "goal-paused": "yes, it is paused" if self.host == "codex" else None, "push-block": "yes",
                 **{name.replace("_", "-"): value for name, value in changes.items()}}
        argv = []
        for name, value in given.items():
            for one in value if isinstance(value, tuple) else (value,):
                argv += [] if one is None else [f"--{name}"] if one == "" else [f"--{name}", one]
        return argv

    def begin(self, *, deps: krun_env.Deps | None = None, **changes) -> Answer:
        answer = self.main("begin", *self.options(**changes), deps=deps)
        if answer.json["runId"]:
            self.run_id = answer.json["runId"]
            answer = answer._replace(lines=self.log())
        return answer

    def state(self) -> dict:
        """Everything of the repository that a call could change, without Git's objects."""
        files = {}
        for folder, names, found in os.walk(self.repo):
            names[:] = [name for name in names if Path(folder, name) != self.common / "objects"]
            files.update({str(Path(folder, name)): Path(folder, name).read_bytes() for name in found})
        for name in ("kata/mutex", "index"):  # Git writes times into its index when it only looks
            files.pop(str(self.common / name), None)
        listings = {" ".join(args): plain_git(self.repo, *args) for args in (("worktree", "list"), ("ls-files", "--stage"))}
        return {**files, **self.refs(), **listings}


def different(before: dict, after: dict) -> list[str]:
    return sorted(name for name in {*before, *after} if before.get(name) != after.get(name))


@pytest.fixture
def fresh(tmp_path, installed, capsys) -> Fresh:
    return Fresh(tmp_path, installed, capsys)


def test_l25_a_sparse_checkout_is_refused_before_the_run(fresh):
    plain_git(fresh.repo, "sparse-checkout", "set", "--no-cone", "/*")
    for answer in (fresh.main("preflight", "--repo", str(fresh.repo), "--host", fresh.host), fresh.begin()):
        assert (answer.exit, answer.code) == (2, "sparse-checkout") and "git sparse-checkout disable" in answer.text
    plain_git(fresh.repo, "sparse-checkout", "disable")
    assert fresh.begin().exit == 0


@pytest.mark.parametrize("name", ["GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_COUNT"])
def test_l12_an_identity_that_kata_would_not_use_is_named_before_the_run(fresh, tmp_path, monkeypatch, name):
    """Kata leaves out every GIT_ variable. Commits under another name than the operator's own must not come as a surprise."""
    write(tmp_path / "other", "[user]\n\temail = other@example.com\n[commit]\n\tgpgSign = true\n")
    if name == "GIT_CONFIG_COUNT":
        monkeypatch.setenv("GIT_CONFIG_KEY_0", "commit.gpgSign")
        monkeypatch.setenv("GIT_CONFIG_VALUE_0", "true")
    monkeypatch.setenv(name, {"GIT_CONFIG_GLOBAL": str(tmp_path / "other"), "GIT_CONFIG_COUNT": "1"}.get(name, "other@example.com"))
    seen = fresh.main("preflight", "--repo", str(fresh.repo), "--host", fresh.host)
    assert seen.exit == 0 and any(name in note for note in seen.json["notes"])
    answer = fresh.begin()
    assert (answer.exit, answer.code) == (2, "git-variables") and name in answer.text and "other@example.com" not in answer.text
    monkeypatch.delenv(name)
    assert fresh.begin().exit == 0


def test_b7_b9_preflight_counts_old_worktrees_and_reclaim_needs_no_run_and_changes_nothing_by_itself(fresh):
    old = fresh.repo.parent / "old"
    plain_git(fresh.repo, "worktree", "add", "-q", "-b", "old", str(old))
    seen = fresh.main("preflight", "--repo", str(fresh.repo), "--host", fresh.host)
    assert seen.json["data"]["oldWorktrees"] == 1 and seen.json["data"]["free"] > 0
    assert any("krun reclaim" in note for note in seen.json["notes"])
    check = fresh.repo.parent / "checks" / "run-1" / "1"
    plain_git(fresh.repo, "worktree", "add", "-q", "--detach", str(check))
    assert (krun._old_worktrees(fresh.repo, ["run-1"]), krun._old_worktrees(fresh.repo, [])) == (1, 2)
    plain_git(fresh.repo, "worktree", "remove", str(check))
    answer = fresh.main("reclaim", "--repo", str(fresh.repo))
    assert answer.exit == 0, answer.text
    listed, = answer.json["data"]["worktrees"]
    assert answer.exit == 0 and (listed["path"], listed["action"]) == (str(old), "skip") and "unpushed" in listed["reasons"]
    answer = fresh.main("reclaim", "--repo", str(fresh.repo), "--operator-confirms", "yes, remove them")
    assert answer.exit == 0 and answer.json["data"]["worktrees"][0]["action"] == "skip" and (old / ".git").exists()


def test_l12_variables_that_change_nothing_do_not_stop_a_run(fresh, monkeypatch):
    monkeypatch.setenv("GIT_AUTHOR_NAME", plain_git(fresh.repo, "config", "user.name"))
    monkeypatch.setenv("GIT_PAGER", "cat")
    assert fresh.begin().exit == 0


@pytest.fixture
def claude(tmp_path, installed, capsys) -> Fresh:
    return Fresh(tmp_path, installed, capsys, host="claude")


def test_l32_begin_records_all_that_later_operations_need(fresh):
    write(fresh.repo / "INTENT.md", "# Intent\n")
    write(fresh.repo / "kata.config", '{"mode": "essential"}')
    write(fresh.repo / "a.txt", "edited\n")
    write(fresh.common / "hooks" / "pre-commit", "#!/bin/sh\nexit 0\n", 0o755)
    before = fresh.refs()
    answer = fresh.begin()
    assert answer.exit == 0, answer.text
    record, run_id = fresh.record, fresh.run_id
    integration = fresh.repo / ".kata" / "worktrees" / run_id / "integration"
    assert run_id.startswith("20260102-sample-")
    assert answer.json["data"]["integration"] == {"branch": f"kata/{run_id}/integration", "path": str(integration), "commit": fresh.head}
    assert record["integration"]["path"] == str(integration) and (integration / "a.txt").read_text() == "a\n"
    assert (record["host"], record["codexBuilds"], record["attended"], record["codexVersion"]) == ("codex", True, True, "0.0.0")
    assert record["start"] == {"ref": "main", "commit": fresh.head, "lastFetched": None} and record["refsAtStart"] == before
    assert record["main"]["branch"] == "main" and set(record["main"]["files"]) == {"a.txt"}
    assert (fresh.dir / "safety" / "files" / "a.txt").read_text() == "edited\n"
    assert (fresh.dir / "inputs" / "INTENT.md").read_text() == "# Intent\n" and (fresh.dir / "inputs" / "kata.config").exists()
    assert record["approval"] == {"chosen": "automatic", "policy": "unknown", "reviewer": "unknown", "sandboxMode": "unknown",
                                  "network": "unknown", "files": [], "otherRules": False, "ownProfile": False, "status": "operator-stated"}
    assert record["beginAnswers"] == {"goal-paused": "yes, it is paused"}
    assert record["pushBlock"]["state"] == "active" and list(record["hooksAtStart"]["files"]) == ["pre-commit", "pre-push"]
    assert {item["state"] for item in record["items"]} == {"created"} and {item["type"] for item in record["items"]} == {"branch", "worktree", "hook"}
    assert [lock["runId"] for lock in krun_record.locks(fresh.repo)] == [run_id] and record["sessions"][0]["id"] == SESSION
    [line] = answer.lines
    assert (line["op"], line["exit"], line["args"]["slug"], line["commit"], line["files"]) == ("begin", 0, "sample", None, [])
    status = fresh.krun("status")
    assert status.exit == 0 and status.json["data"]["problems"] == [] and status.json["data"]["thisSession"]
    done = subprocess.run(["git", "push", "/nowhere", "HEAD"], cwd=fresh.repo, capture_output=True, text=True, check=False)
    assert done.returncode != 0


def test_l32_begin_for_claude_code_needs_no_codex_and_copies_no_hooks(claude, tmp_path):
    root = claude.top / "elsewhere"
    answer = claude.begin(worktree_root=str(root), unattended="", attended=None, deps=claude.environ(PATH=os.environ["PATH"]))
    assert answer.exit == 0, answer.text
    record = claude.record
    assert record["integration"]["path"] == str(root / "integration") and record["attended"] is False
    assert (record["codexBuilds"], record["codexVersion"], record["hooksAtStart"], record["surface"]) == (False, None, None, "unknown")


def test_l26_begin_saves_the_hooks_when_codex_only_builds(claude):
    write(claude.common / "hooks" / "pre-commit", "#!/bin/sh\nexit 0\n", 0o755)
    assert claude.begin(codex_builds="").exit == 0
    assert claude.record["codexBuilds"] and "pre-commit" in claude.record["hooksAtStart"]["files"] and claude.record["codexVersion"] == "0.0.0"


def test_am_41_begin_stores_the_base_python_and_the_program_folders(tmp_path, capsys):
    (tmp_path / "programs").mkdir()
    own = install(tmp_path / "installed", program_dirs=[str(tmp_path / "programs")])
    kit = Fresh(tmp_path, own, capsys, files={**FILES, "pyproject.toml": "[project]\nname = 'x'\n", ".gitignore": FILES[".gitignore"] + ".venv/\n"})
    write(kit.repo / ".venv" / "pyvenv.cfg", f"home = {Path(sys.executable).parent}\nversion = {sys.version_info[0]}.{sys.version_info[1]}\n")
    assert kit.begin().exit == 0
    assert kit.record["programDirs"] == [str(tmp_path / "programs")] and kit.record["basePythons"] == {".": os.path.realpath(sys.executable)}


def test_am_95_begin_refuses_a_program_folder_that_is_gone(tmp_path, capsys):
    """An update of the Codex app moves it. Another codex on PATH would then be used without a word."""
    folder = tmp_path / "programs"
    folder.mkdir()
    own = install(tmp_path / "installed", program_dirs=[str(folder)])
    kit = Fresh(tmp_path, own, capsys)
    folder.rmdir()
    answer = kit.begin()
    assert answer.exit == krun.ALTERED and answer.json["refusal"]["code"] == "program-folder-missing" and "--program-dir" in answer.json["refusal"]["message"]


def refused_begin(kit: Fresh, code: str, exit: int = 2, **changes) -> Answer:
    """``begin`` stops, and nothing at all is different afterwards."""
    before = kit.state()
    answer = kit.begin(**changes)
    assert (answer.exit, answer.code, answer.json["runId"]) == (exit, code, None), answer.text
    assert different(before, kit.state()) == []
    return answer


@pytest.mark.parametrize("goal", [None, " "])
@pytest.mark.parametrize("attended", ["attended", "unattended"])
def test_a10_2_begin_on_codex_needs_the_word_that_the_goal_is_paused(fresh, goal, attended):
    refused_begin(fresh, "goal-not-paused", goal_paused=goal, **{"attended": None, attended: ""})


@pytest.mark.parametrize("host", ["codex", "claude"])
def test_a5_2_unattended_with_on_the_spot_approval_is_not_accepted(tmp_path, installed, capsys, host):
    kit = Fresh(tmp_path, installed, capsys, host)
    answer = refused_begin(kit, "unattended-needs-automatic", approval="on-the-spot", attended=None, unattended="")
    assert answer.json["refusal"]["items"] == ["approval"]


def session_record(kit: Base, reviewer: str = "auto_review", mode: str = "workspace-write", policy: str = "on-request") -> krun_env.Deps:
    """A record of this session as Codex writes it. Returns ``Deps`` that find it."""
    session = "019a0000-0000-7000-8000-000000000001"
    entries = [{"type": "session_meta", "payload": {"id": session, "originator": "Codex Desktop"}},
               {"type": "turn_context", "payload": {"approval_policy": policy, "approvals_reviewer": reviewer, "sandbox_policy": {"type": mode}}}]
    write(kit.top / "codex" / "sessions" / "2026" / f"rollout-x-{session}.jsonl", "".join(json.dumps(entry) + "\n" for entry in entries))
    return kit.environ(CODEX_THREAD_ID=session, CODEX_HOME=str(kit.top / "codex"))


def test_l35_begin_compares_the_operators_choice_with_the_session(fresh):
    answer = refused_begin(fresh, "approval-reviewer-differs", deps=session_record(fresh, reviewer="user"))
    assert "approvals_reviewer" in answer.json["refusal"]["items"]
    answer = fresh.begin(deps=session_record(fresh))
    assert answer.exit == 0 and fresh.record["surface"] == "app"
    assert fresh.record["approval"] == {"chosen": "automatic", "policy": "on-request", "reviewer": "auto_review", "sandboxMode": "workspace-write",
                                        "network": "unknown", "files": fresh.record["approval"]["files"], "otherRules": False, "ownProfile": False,
                                        "status": "matches"}
    assert ["special", ":root", "read"] in fresh.record["approval"]["files"] and "files" not in answer.json["data"]["approval"]


def _full_access(kit: Fresh, monkeypatch) -> krun_env.Deps:
    return session_record(kit, mode="danger-full-access")


def _large(kit: Fresh, monkeypatch) -> None:
    monkeypatch.setattr(krun_fingerprint, "COPY_LIMIT", 10)
    write(kit.repo / "a.txt", "more than ten bytes\n")


def _unreadable(kit: Fresh, monkeypatch) -> None:
    write(kit.repo / "closed" / "x.txt", "x\n")
    (kit.repo / "closed" / "x.txt").chmod(0)


def _own_hook(kit: Fresh, monkeypatch) -> None:
    write(kit.common / "hooks" / "pre-push", f"#!/bin/sh\ntouch '{kit.top}/started'\n", 0o755)


ASKS = {"sandbox-mode": _full_access, "copy-size": _large, "uncovered-folder": _unreadable, "push-hook": _own_hook}


@pytest.mark.parametrize("code", ASKS)
def test_l32_begin_asks_and_goes_on_with_the_answer(fresh, monkeypatch, request, code):
    deps = ASKS[code](fresh, monkeypatch)
    closed = fresh.repo / "closed" / "x.txt"
    request.addfinalizer(lambda: closed.exists() and closed.chmod(0o644))
    if closed.exists():  # ``state`` cannot read it either
        monkeypatch.setattr(Fresh, "state", lambda self: self.refs())
    answer = refused_begin(fresh, code, 3, deps=deps)
    assert answer.json["question"]["text"] and answer.json["refusal"] is None
    no = answer.json["question"]["options"][-1]
    refused_begin(fresh, "operator-stopped", deps=deps, accept=f"{code}={no.capitalize()} ")
    other = next(name for name in ASKS if name != code)
    refused_begin(fresh, code, 3, deps=deps, accept=f"{other}=go on")
    answer = fresh.begin(deps=deps, accept=(f"{code}=go on, please", f"{other}=x=y"))
    assert answer.exit == 0, answer.text
    assert fresh.record["beginAnswers"] == {"goal-paused": "yes, it is paused", code: "go on, please", other: "x=y"}
    assert not (fresh.top / "started").exists()
    if code == "push-hook":
        assert fresh.record["pushBlock"]["state"] == "unavailable" and "touch" in (fresh.common / "hooks" / "pre-push").read_text()
        assert any("No push block" in note for note in answer.json["notes"])


@pytest.mark.parametrize("accept", ["copy-size", "copy-size=", "copy-size= ", "other=yes", "=yes"])
def test_l32_begin_takes_only_answers_to_its_own_questions(fresh, accept):
    refused_begin(fresh, "bad-arguments", accept=accept)


def test_l34_begin_without_a_push_block(fresh):
    answer = fresh.begin(push_block="no")
    assert answer.exit == 0 and fresh.record["pushBlock"]["state"] == "declined" and not (fresh.common / "hooks" / "pre-push").exists()
    assert any("No push block" in note for note in answer.json["notes"])
    assert not any("no longer" in note for note in fresh.krun("sweep").json["notes"])


def test_l34_begin_where_the_project_sets_its_hook_folder(fresh):
    plain_git(fresh.repo, "config", "core.hooksPath", "githooks")
    answer = fresh.begin()
    assert answer.exit == 0 and fresh.record["pushBlock"]["state"] == "unavailable"
    assert any("core.hooksPath" in note and "No push block" in note for note in answer.json["notes"])


def test_l34_a_push_block_that_does_not_refuse_ends_begin(fresh, monkeypatch):
    monkeypatch.setattr(krun_pushblock, "prove", lambda repo, worktree: False)
    refused_begin(fresh, "push-block-unproven")


def _linked(kit: Fresh) -> None:
    plain_git(kit.repo, "worktree", "add", "-q", str(kit.top / "linked"))
    kit.repo = kit.top / "linked"


def test_l10_codex_starts_only_from_the_main_checkout(fresh):
    _linked(fresh)
    for answer in (fresh.begin(), fresh.main("preflight", "--repo", str(fresh.repo), "--host", "codex")):
        assert (answer.exit, answer.code) == (2, "linked-worktree") and str(fresh.top / "main") in answer.text


def test_l10_claude_code_may_start_in_a_linked_worktree(claude):
    _linked(claude)
    answer = claude.begin()
    assert answer.exit == 0 and answer.json["data"]["integration"]["path"].startswith(str(claude.repo))


def test_l10_a_repository_without_a_commit(fresh):
    shutil.rmtree(fresh.repo)
    fresh.repo.mkdir()
    plain_git(fresh.repo, "init", "-q", "-b", "main")
    for answer in (fresh.begin(), fresh.main("preflight", "--repo", str(fresh.repo), "--host", "codex")):
        assert (answer.exit, answer.code) == (2, "no-commits")
        assert 'git add <files> && git commit -m "Initial commit"' in answer.json["refusal"]["message"]
    assert not (fresh.common / "kata" / "runs").exists()


@pytest.mark.parametrize("before, after", [(None, ".kata/\n"), ("x", "x\n.kata/\n"), ("x\r\n", "x\r\n.kata/\r\n")])
def test_l10_begin_adds_the_ignore_line_only_when_told(fresh, before, after):
    ignore = fresh.repo / ".gitignore"
    plain_git(fresh.repo, "rm", "-q", "--cached", ".gitignore")
    ignore.unlink()
    if before is not None:
        ignore.write_bytes(before.encode())
    answer = refused_begin(fresh, "kata-not-ignored")
    assert "--add-ignore-line" in answer.text
    answer = fresh.begin(add_ignore_line="")
    assert answer.exit == 0, answer.text
    assert ignore.read_bytes() == after.encode() and answer.lines[0]["files"] == [".gitignore"]
    assert ".gitignore" in fresh.record["main"]["files"] and not any(name.startswith(".kata/") for name in fresh.record["main"]["files"])


def test_l10_an_ignore_line_that_is_there_is_not_added_again(fresh):
    before = (fresh.repo / ".gitignore").read_bytes()
    assert fresh.begin(add_ignore_line="").exit == 0 and (fresh.repo / ".gitignore").read_bytes() == before


@pytest.mark.parametrize("code, changes", [
    ("bad-slug", {"slug": "A B"}), ("bad-arguments", {"approval": "always"}), ("bad-arguments", {"attended": None}),
    ("bad-arguments", {"unattended": ""}), ("bad-arguments", {"push_block": None}), ("bad-arguments", {"host": "other"}),
    ("unknown-commit", {"start_commit": "f" * 40}), ("unknown-commit", {"start_commit": "nowhere"}), ("unknown-commit", {"start_commit": ""}),
    ("worktree-root-on-codex", {"worktree_root": "/x"}),
])
def test_l32_begin_refuses_wrong_arguments(fresh, code, changes):
    if changes.get("start_commit") == "":
        changes = {"start_commit": "--all"}
        code = "bad-arguments"
    refused_begin(fresh, code, **changes)


def test_l31_begin_names_a_missing_codex(fresh):
    answer = refused_begin(fresh, "program-missing", deps=fresh.environ(PATH="/usr/bin:/bin"))
    assert answer.json["refusal"]["items"] == ["codex"]


def test_a_b3_begin_vets_the_settings_and_proves_that_git_can_be_written(fresh):
    (fresh.common / "refs").chmod(0o500)
    assert fresh.begin().exit == 4 and fresh.krun("status").code == "no-run"
    (fresh.common / "refs").chmod(0o755)
    plain_git(fresh.repo, "config", "filter.planted.clean", "sh planted.sh")
    refused_begin(fresh, "git-filter")


def test_l25_begin_vets_settings_also_when_codex_only_builds(claude):
    plain_git(claude.repo, "config", "filter.planted.clean", "sh planted.sh")
    refused_begin(claude, "git-filter", codex_builds="")
    assert claude.begin().exit == 0


def test_l6_a_second_run_is_refused_and_the_first_stays(fresh):
    assert fresh.begin().exit == 0
    refused_begin(fresh, "run-open")
    assert fresh.krun("status").json["data"]["open"]


def test_b_b1_no_reference_hook_is_started(fresh):
    for name in ("reference-transaction", "post-checkout", "post-index-change"):
        write(fresh.common / "hooks" / name, f"#!/bin/sh\ntouch '{fresh.top}/started'\n", 0o755)
    assert fresh.begin().exit == 0 and fresh.krun("sweep").exit == 0
    assert not (fresh.top / "started").exists()
    plain_git(fresh.repo, "branch", "other")
    assert (fresh.top / "started").exists(), "plain Git starts it"


def test_a_b3_only_begin_starts_the_push_hook(fresh, monkeypatch):
    log = fresh.top / "git-calls"
    real = shutil.which("git")
    write(fresh.top / "shim" / "git", f"#!/bin/sh\necho \"$*\" >> '{log}'\nexec '{real}' \"$@\"\n", 0o755)
    monkeypatch.setenv("PATH", f"{fresh.top / 'shim'}{os.pathsep}{os.environ['PATH']}")
    starts = lambda: sum(" hook run pre-push" in line for line in log.read_text(encoding="utf-8").splitlines())  # noqa: E731
    assert fresh.begin().exit == 0 and starts() == 2
    for op in ("status", "resume", "sweep", "close"):
        assert fresh.krun(op).exit == 0
    assert starts() == 2


# --------------------------------------------------------------------------- #
# A begin that stops halfway
# --------------------------------------------------------------------------- #


class Broken(Exception):
    pass


def stopping(at: int, stop: Callable[[], None]) -> Callable[[str], None]:
    """A ``fault`` that calls ``stop`` at its ``at``-th point, once."""
    left = [at]

    def fault(point: str) -> None:
        left[0] -= 1
        if left[0] == 0:
            stop()
    return fault


def _without_ignore_line(kit: Fresh) -> None:
    """So that ``begin --add-ignore-line`` also has the operator's file to put back."""
    write(kit.repo / ".gitignore", "/INTENT.md\n/kata.config\n")
    plain_git(kit.repo, "commit", "-q", "-a", "-m", "no line")
    kit.head = plain_git(kit.repo, "rev-parse", "HEAD")


def _points(kit: Fresh) -> int:
    """How many fault points one whole ``begin`` passes."""
    seen = []
    assert kit.begin(add_ignore_line="", deps=replace(kit.deps, fault=seen.append)).exit == 0
    return len(seen)


def test_l32_a_begin_that_fails_at_any_step_leaves_nothing(tmp_path, installed, capsys):
    count = _points(Fresh(tmp_path / "count", installed, capsys))
    assert count > 10
    kit = Fresh(tmp_path / "x", installed, capsys)
    _without_ignore_line(kit)
    before = kit.state()

    def stop() -> None:
        raise Broken

    for at in range(1, count + 1):
        answer = kit.begin(add_ignore_line="", deps=replace(kit.deps, fault=stopping(at, stop)))
        assert (answer.exit, answer.code, answer.json["runId"]) == (70, "internal-error", None), (at, answer.json["notes"])
        assert different(before, kit.state()) == [], at
    assert kit.begin(add_ignore_line="").exit == 0


STEPS = [
    (krun_fingerprint, "copy_main"), (krun_worktree, "create_integration"), (krun_pushblock, "install"), (krun_pushblock, "prove"),
    (krun_hooks, "save_hooks"), (krun_record, "config"),
]


@pytest.mark.parametrize("error", [Broken, KeyboardInterrupt, lambda: Refusal("some-rule", "no")], ids=["error", "interrupt", "refusal"])
@pytest.mark.parametrize("module, name", STEPS, ids=[name for _, name in STEPS])
def test_l32_a_begin_that_fails_after_a_step_takes_it_back(fresh, monkeypatch, module, name, error):
    """The step was done, and what comes next fails before the record is saved again."""
    _without_ignore_line(fresh)
    real, before = getattr(module, name), fresh.state()

    def act(*args, **more):
        real(*args, **more)
        monkeypatch.setattr(module, name, real)
        raise error()

    monkeypatch.setattr(module, name, act)
    answer = fresh.begin(add_ignore_line="")
    assert answer.exit in (2, 70) and answer.json["runId"] is None and answer.json["notes"] == [], answer.text
    assert different(before, fresh.state()) == []


def test_l32_begin_with_a_bad_config_leaves_nothing(fresh):
    write(fresh.repo / "kata.config", '{"mode": "no such mode"}')
    refused_begin(fresh, "bad-config")


def test_l32_a_begin_that_cannot_be_taken_back_says_so_and_stays_closable(fresh, monkeypatch):
    """The operator's program holds a file, for example. The run and its lock stay, so that nothing is unexplained."""
    monkeypatch.setattr(krun_pushblock, "prove", lambda repo, worktree: False)
    real = krun_worktree._delete_all
    monkeypatch.setattr(krun_worktree, "_delete_all", lambda root, rel: [f"{rel}/busy"])
    answer = fresh.begin()
    assert (answer.exit, answer.code, answer.json["runId"]) == (2, "push-block-unproven", fresh.run_id) and len(answer.lines) == 1
    assert any(fresh.run_id in note and "close" in note for note in answer.json["notes"])
    assert f"refs/heads/kata/{fresh.run_id}/integration" in fresh.refs(), "a branch with a worktree on it stays"
    monkeypatch.setattr(krun_worktree, "_delete_all", real)
    assert fresh.krun("status").json["data"]["open"] and fresh.krun("close").exit == 0
    assert list((fresh.repo / ".kata" / "worktrees").iterdir()) == [] and krun_record.locks(fresh.repo) == []


#: ``begin`` in a process of its own, which ends without a word: at a fault point, or right after one function did its work.
KILLED = """
import json, os, sys
given = json.loads(sys.argv[1])
sys.path[:0] = given["path"]
import krun, krun_testkit
left = [given["at"]]
def fault(point):
    left[0] -= 1
    if left[0] == 0:
        os._exit(9)
if given["name"]:
    module = sys.modules[given["module"]]
    real = getattr(module, given["name"])
    def act(*args, **more):
        real(*args, **more)
        os._exit(9)
    setattr(module, given["name"], act)
from pathlib import Path
places = {name: Path(given[name]) for name in ("install_root", "home")}
krun.main(given["argv"], krun_testkit.make_deps(environ=given["environ"], fault=fault, **places))
"""


def killed(kit: Fresh, at: int = 0, module: str = "", name: str = "") -> None:
    """``begin`` ends as after a hard kill."""
    given = {"path": [path for path in sys.path if path], "at": at, "module": module, "name": name, "install_root": str(kit.deps.install_root),
             "home": str(kit.deps.home), "argv": ["begin", *kit.options(add_ignore_line="")], "environ": dict(kit.deps.environ)}
    done = subprocess.run([sys.executable, "-B", "-c", KILLED, json.dumps(given)], capture_output=True, text=True, check=False)
    assert (done.returncode, done.stdout) == (9, ""), done.stderr


def explained(kit: Fresh, after: str) -> None:
    """After a kill, Kata can say what is left, take it away, and begin again."""
    open_runs = krun_record.locks(kit.repo)
    if open_runs:
        kit.run_id = open_runs[0]["runId"]
        assert kit.krun("status").exit == 0, after
        resumed = kit.krun("resume")
        assert resumed.exit == 0, (after, resumed.text)
        assert not [item for item in kit.record["items"] if item["state"] == "planned"], after
        assert kit.krun("sweep").exit == 0, after
        closed = kit.krun("close-old", "--operator-confirms", "it ended", deps=kit.environ(CODEX_THREAD_ID="session-2"))
        assert closed.exit == 0 and closed.json["data"]["unexplained"] == [], (after, closed.text)
        known = {f"refs/heads/kata/{kit.run_id}/integration"}
        assert {one["name"] for one in closed.json["data"]["references"]} <= known, after
    assert not (kit.common / "hooks" / "pre-push").exists() and list((kit.repo / ".kata").glob("worktrees/*")) == [], after
    assert plain_git(kit.repo, "worktree", "list").count("\n") == 0, after
    again = kit.begin(add_ignore_line="")
    assert again.exit == 0, (after, again.text)
    assert kit.krun("close").exit == 0
    assert (kit.repo / ".gitignore").read_text(encoding="utf-8").count(".kata/") == 1


def test_section_4_a_begin_that_is_killed_at_any_step_can_be_explained(tmp_path, installed, capsys):
    count = _points(Fresh(tmp_path / "count", installed, capsys))
    source = Fresh(tmp_path / "source", installed, capsys)
    _without_ignore_line(source)
    for at in range(1, count + 1):
        kit = object.__new__(Fresh)
        kit.__dict__.update(source.__dict__)
        kit.top, kit.repo = tmp_path / str(at), tmp_path / str(at) / "main"
        shutil.copytree(source.repo, kit.repo)
        killed(kit, at)
        explained(kit, f"point {at}")


@pytest.mark.parametrize("module, name", [*STEPS[:3], STEPS[4], (krun_git, "refs"), (krun, "_add_ignore_line")], ids=lambda one: getattr(one, "__name__", one))
def test_section_4_a_begin_that_is_killed_after_a_step_can_be_explained(fresh, module, name):
    _without_ignore_line(fresh)
    killed(fresh, module=module.__name__, name=name)
    explained(fresh, name)


# --------------------------------------------------------------------------- #
# Whole runs: every operation is reached as a conductor calls it, and the real function takes its arguments
# --------------------------------------------------------------------------- #

PYTEST = {"id": "py", "kind": "pytest", "command": [sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider"]}
PROJECT = {".gitignore": FILES[".gitignore"], "app.py": "x = 1\n", "test_a.py": "def test_one():\n    assert True\n"}
WORK = {"T1": {"ownership": ["app.py"], "verify": [{"runner": "py", "args": []}]}}
MESSAGE = ("--message", "a message with -- in it")


class Whole:
    """One run from ``begin`` to ``close``, call by call. Notes each operation that was done."""

    def __init__(self, kit: Fresh, done: set[str]) -> None:
        self.kit, self.done = kit, done
        write(kit.repo / "INTENT.md", "# Intent\n")
        write(kit.repo / "kata.config", json.dumps({"mode": "essential", "testRunners": [PYTEST]}))
        write(kit.repo / PLAN_PATH, plan_text(WORK))

    def __call__(self, op: str, *argv: object, exit: int = 0, code: str | None = None) -> Answer:
        answer = self.kit.begin() if op == "begin" else self.kit.krun(op, *[str(part) for part in argv])
        assert (answer.exit, answer.code) == (exit, code), (op, answer.text)
        assert [(line["op"], line["exit"]) for line in answer.lines] == [(op, exit)]
        self.done.add(op)
        return answer

    def started(self) -> Path:
        self("begin")
        self("start-checks", "--plan", PLAN_PATH)
        return Path(self.kit.record["integration"]["path"])


def codex_run(kit: Fresh, done: set[str]) -> None:
    do = Whole(kit, done)
    integration = do.started()
    frozen = do("commit", "--kind", "freeze", "--from-main", PLAN_PATH, *MESSAGE)
    assert frozen.lines[0]["commit"] == kit.record["plan"]["commit"] == frozen.json["data"]["commit"] and frozen.lines[0]["files"] == [PLAN_PATH]
    task = Path(do("task-start", "--task", "T1", "--worker", "codex-native").json["data"]["path"])
    number = do("question", "--scope", "task", "--task", "T1", "--text", "Which?", "--option", "a").json["data"]["question"]["id"]
    do("answer", "--id", number, "--answer", "the first")
    write(task / "app.py", "x = 2\n")
    do("task-stopped", "--task", "T1")
    do("stop-check", "--task", "T1", "--worker-replied", "yes")
    do("install-packages", "--task", "T1", "--approved", "yes", exit=2, code="nothing-to-install")
    made = do("task-commit", "--task", "T1", "--file", "app.py", *MESSAGE)
    assert made.lines[0]["commit"] == made.json["data"]["commit"] != frozen.json["data"]["commit"] and made.lines[0]["files"] == ["app.py"]
    do("integrate", "--task", "T1")
    do("integration-check")
    do("register-copy", "--purpose", "mutation")
    judged = do("fingerprint", "--role", "evaluator").json["data"]["fingerprint"]
    do("check", "--level", "evaluation", "--fingerprint", judged)
    assert do("verdict", "--fingerprint", judged, "--evaluator", "PASS").json["data"]["verdict"] == "PASS"
    write(integration / "LESSONS-LEARNED.md", "# Lessons\n")
    do("restore-integration")
    assert not (integration / "LESSONS-LEARNED.md").exists()
    do("save", "--name", "understand.md", "--from", "INTENT.md")
    write(kit.repo / "INTENT.md", "# Another intent\n")
    shown = do("choice", "--kind", "accept-inputs", "--answer", "yes, use it", exit=2, code="difference-changed")
    do("choice", "--kind", "accept-inputs", "--shown", re.search(r"[0-9a-f]{64}", shown.text)[0], "--answer", "yes, use it")
    assert do("status").json["data"]["tasks"]["T1"]["state"] == "merged-and-checked"
    do("resume")
    do("record-commit", "--kind", "task", "--commit", "a" * 40, "--task", "T1", exit=2, code="use-krun-commits")
    do("sweep")
    do("close", "--incomplete")
    do("close")
    do("status")
    do("sweep", exit=2, code="run-closed")


def claude_run(kit: Fresh, done: set[str]) -> None:
    do = Whole(kit, done)
    integration = do.started()
    (integration / PLAN_PATH).parent.mkdir(parents=True)
    shutil.copy(kit.repo / PLAN_PATH, integration / PLAN_PATH)
    plain_git(integration, "add", PLAN_PATH)
    plain_git(integration, "commit", "-q", "-m", f"freeze\n\nKata-Run: {kit.run_id}\nKata-Kind: freeze")
    do("record-commit", "--kind", "freeze", "--commit", plain_git(integration, "rev-parse", "HEAD"))
    task = Path(do("task-start", "--task", "T1").json["data"]["path"])
    write(task / "app.py", "x = 2\n")
    plain_git(task, "commit", "-q", "-a", "-m", f"work\n\nKata-Run: {kit.run_id}\nKata-Kind: task\nKata-Attempt: T1#1")
    do("task-stopped", "--task", "T1", "--host-confirmed")
    result = {"exitCode": 0, "resultSha": plain_git(task, "rev-parse", "HEAD"), "passed": 1, "failed": 0, "skipped": 0, "command": "x", "stdoutTail": ""}
    write(task / ".kata" / "RESULT.json", json.dumps(result))
    do("record-check", "--level", "task", "--task", "T1", "--result", task / ".kata" / "RESULT.json")
    commit = plain_git(task, "rev-parse", "HEAD")
    assert do("record-commit", "--kind", "task", "--commit", commit, "--task", "T1").lines[0]["commit"] == commit
    do("integrate", "--task", "T1")
    do("close-old", "--operator-confirms", "it ended")


def test_l32_the_arguments_of_every_operation_fit_the_real_function(tmp_path, installed, capsys):
    done: set[str] = set()
    codex_run(Fresh(tmp_path / "codex", installed, capsys, files=PROJECT), done)
    claude_run(Fresh(tmp_path / "claude", installed, capsys, host="claude", files=PROJECT), done)
    assert done == {"begin", *ARGS}


# --------------------------------------------------------------------------- #
# preflight and verify-install
# --------------------------------------------------------------------------- #


def preflight(kit: Base, deps: krun_env.Deps | None = None) -> Answer:
    answer = kit.main("preflight", "--repo", str(kit.repo), "--host", kit.host, deps=deps)
    assert answer.json["runId"] is None
    return answer


def test_l32_preflight_says_what_a_run_would_start_from_and_changes_nothing(fresh):
    before = fresh.state()
    answer = preflight(fresh)
    assert answer.exit == 0, answer.text
    data = answer.json["data"]
    assert data["start"] == {"ref": "main", "commit": fresh.head, "lastFetched": None} and data["main"] == {"branch": "main", "commit": fresh.head}
    assert data["openRuns"] == [] and data["lastRun"] is None and data["kataIgnored"] is True and data["codexVersion"] == "0.0.0"
    assert data["session"] == {"surface": "unknown", "approvalPolicy": "unknown", "approvalReviewer": "unknown", "sandboxMode": "unknown",
                               "network": "unknown"}
    assert data["schema"] == install_set.SCHEMA and data["approvals"] == "about 8 + 4 x tasks"
    assert not any("fetch" in note for note in answer.json["notes"]), "there is no remote"
    assert different(before, fresh.state()) == []


#: One word or more for each limit of section 4 that the operator hears at the start.
LIMITS = (
    "detected, not prevented", "installed packages", "bypassed on purpose", "automatic mode", "nothing was found", "who typed",
    "merge", "hostile worker", "settings file", "about 8 + 4 x tasks", "ignores",
)
#: The same for those that hold only where Codex takes part.
CODEX_LIMITS = ("sandbox setting of the session", "Windows", "ubmodule", "outside the hook folder")


@pytest.mark.parametrize("host", ["codex", "claude"])
def test_section_4_preflight_says_every_honest_limit(tmp_path, installed, capsys, host):
    notes = " ".join(preflight(Fresh(tmp_path, installed, capsys, host)).json["notes"])
    assert [word for word in LIMITS if word not in notes] == []
    assert [word for word in CODEX_LIMITS if word in notes] == (list(CODEX_LIMITS) if host == "codex" else [])
    assert ("Codex" in notes) is (host == "codex")


def test_section_4_a_run_of_claude_code_with_codex_workers_hears_the_limits_of_codex(claude):
    """``preflight`` cannot know yet that Codex takes part, so ``begin`` says them."""
    notes = " ".join(claude.begin(codex_builds="").json["notes"])
    assert [word for word in CODEX_LIMITS if word not in notes] == []


def test_section_4_a_run_of_claude_code_alone_hears_nothing_about_codex(claude):
    answer = claude.begin()
    assert answer.exit == 0 and "Codex" not in " ".join([*answer.json["notes"], *preflight(claude).json["notes"]])


def test_l11_preflight_shows_the_remote_branch_and_when_it_was_fetched(fresh):
    shutil.copytree(fresh.repo, fresh.top / "origin")
    plain_git(fresh.top / "origin", "checkout", "-q", "-b", "trunk")
    plain_git(fresh.repo, "remote", "add", "origin", str(fresh.top / "origin"))
    plain_git(fresh.repo, "fetch", "-q", "origin")
    plain_git(fresh.repo, "remote", "set-head", "origin", "--delete")  # a newer Git sets it with the fetch
    plain_git(fresh.repo, "config", "remote.origin.followRemoteHEAD", "never")
    os.utime(fresh.common / "FETCH_HEAD", (1_767_225_600, 1_767_225_600))
    write(fresh.repo / "a.txt", "local\n")
    plain_git(fresh.repo, "commit", "-q", "-a", "-m", "local")
    answer = preflight(fresh)
    assert answer.json["data"]["start"] == {"ref": "origin/main", "commit": fresh.head, "lastFetched": "2026-01-01T00:00:00+00:00"}
    assert any("which" in note and "main" in note for note in answer.json["notes"])
    assert any("last fetch" in note and "2026-01-01" in note for note in answer.json["notes"])
    (fresh.common / "FETCH_HEAD").rename(fresh.top / "FETCH_HEAD")  # as after a clone
    answer = preflight(fresh)
    assert answer.json["data"]["start"]["lastFetched"] is None and any("nobody recorded when" in note for note in answer.json["notes"])
    (fresh.top / "FETCH_HEAD").rename(fresh.common / "FETCH_HEAD")
    plain_git(fresh.repo, "remote", "set-head", "origin", "trunk")
    assert preflight(fresh).json["data"]["start"]["ref"] == "origin/trunk"
    assert fresh.begin(start_commit="origin/main").exit == 0
    assert fresh.record["start"] == {"ref": "origin/main", "commit": fresh.head, "lastFetched": "2026-01-01T00:00:00+00:00"}


def test_l11_preflight_names_an_open_run_and_an_unmerged_last_one(fresh):
    assert fresh.begin().exit == 0
    data = preflight(fresh).json["data"]
    assert data["openRuns"] == [{"runId": fresh.run_id, "host": "codex", "openedAt": "2026-01-02T03:04:05+00:00", "thisSession": True}]
    assert SESSION not in json.dumps(data) and data["lastRun"] is None
    assert fresh.krun("close").exit == 0
    assert preflight(fresh).json["data"]["lastRun"] is None, "it is merged: nothing was committed"
    _, tip = fresh.move(f"kata/{fresh.run_id}/integration")
    answer = preflight(fresh)
    assert answer.json["data"]["lastRun"] == {"runId": fresh.run_id, "branch": f"kata/{fresh.run_id}/integration", "commit": tip}
    assert any(fresh.run_id in note for note in answer.json["notes"])


def test_l11_begin_names_no_branch_for_a_commit_that_is_not_its_tip(fresh):
    """The record says where the work started. A commit given by its id alone came from no branch that Kata knows."""
    old, new = fresh.move("main")
    assert fresh.begin(start_commit=old).exit == 0
    assert (fresh.record["start"]["ref"], fresh.record["start"]["commit"]) == (None, old) and old != new


def test_am_46_preflight_says_when_sessions_cannot_be_told_apart(fresh):
    assert any("told apart" in note for note in preflight(fresh, fresh.environ(CODEX_THREAD_ID=None)).json["notes"])
    assert not any("told apart" in note for note in preflight(fresh).json["notes"])


def test_l35_preflight_reads_the_sessions_settings(fresh):
    answer = preflight(fresh, session_record(fresh, mode="danger-full-access"))
    assert answer.json["data"]["session"] == {"surface": "app", "approvalPolicy": "on-request", "approvalReviewer": "auto_review",
                                              "sandboxMode": "danger-full-access", "network": "allowed"}
    assert any("danger-full-access" in note and "not protected" in note for note in answer.json["notes"])


@pytest.mark.parametrize("mode, said", [("read-only", "cannot write"), ("something-new", "does not know"), ("danger-full-access", "write everywhere")])
def test_l35_each_other_sandbox_mode_is_described_as_it_is(fresh, mode, said):
    """Full access takes protections away. Read-only does not, but no worker can work in it."""
    deps = session_record(fresh, mode=mode)
    assert said in " ".join(preflight(fresh, deps).json["notes"]) and said in fresh.begin(deps=deps).json["question"]["text"]


def test_am_112_preflight_names_the_documents_that_begin_will_copy(fresh):
    def said() -> str:
        return " ".join(note for note in preflight(fresh).json["notes"] if "copies" in note)
    assert "INTENT.md and kata.config do not exist yet" in said() and "before begin" in said()
    write(fresh.repo / "INTENT.md", "# Intent\n")
    assert said().startswith("kata.config does not exist yet")


def test_l34_preflight_says_that_there_can_be_no_push_block(fresh):
    _own_hook(fresh, None)
    assert any("own pre-push hook" in note for note in preflight(fresh).json["notes"])


def test_a_b3_preflight_proves_that_git_can_be_written(fresh):
    (fresh.common / "refs").chmod(0o500)
    answer = preflight(fresh)
    (fresh.common / "refs").chmod(0o755)
    assert (answer.exit, answer.code) == (4, "git-not-writable")


def test_l31_preflight_names_a_missing_codex_and_goes_on(fresh):
    answer = preflight(fresh, fresh.environ(PATH="/usr/bin:/bin"))
    assert answer.exit == 0 and answer.json["data"]["codexVersion"] is None and any("codex was not found" in note for note in answer.json["notes"])


def verify(kit: Base, platform: str = "codex") -> Answer:
    return kit.main("verify-install", "--repo", str(kit.repo), "--platform", platform)


def test_l30_verify_install_of_an_intact_copy(fresh, installed):
    answer = verify(fresh)
    assert answer.exit == 0 and answer.json["notes"] == []
    assert answer.json["data"] == {"platform": "codex", "commit": "a" * 40, "set": str(installed.set), "schema": install_set.SCHEMA}
    answer = verify(fresh, "claude")
    assert (answer.exit, answer.code) == (6, "not-installed") and "install.sh --platform claude" in answer.text


@pytest.mark.parametrize("change", ["set", "skill", "gone", "current"])
def test_a8_5_a_changed_installation_ends_with_6(tmp_path, capsys, change):
    own = install(tmp_path / "installed")
    kit = Fresh(tmp_path, own, capsys)
    if change == "set":
        write(own.set / "docs" / "DESIGN.md", "altered\n")
    elif change == "current":
        write(own.root / "current.json", "{")
    else:
        place = own.home / set_kit.SKILLS / "kata-one"
        place.unlink()
        if change == "skill":
            write(place / "SKILL.md", "altered\n")
    before = kit.state()
    for answer in (verify(kit), preflight(kit), kit.begin()):
        assert (answer.exit, answer.json["ok"]) == (6, False) and answer.code in ("set-altered", "skills-altered", "install-unreadable")
        assert "install.sh --platform codex" in answer.text
    assert different(before, kit.state()) == []


def test_l30_verify_install_says_when_a_checkout_is_newer(tmp_path, capsys):
    top = Path(os.path.realpath(tmp_path))
    repo = make_repo(top, files={"tools/krun.py": "", "tools/kata_install.py": ""})
    own = install(top / "installed", plain_git(repo, "rev-parse", "HEAD"))
    kit = Base(tmp_path, own, capsys)
    assert verify(kit).json["notes"] == []
    write(repo / "tools" / "krun.py", "new\n")
    plain_git(repo, "commit", "-q", "-a", "-m", "newer")
    answer = verify(kit)
    assert answer.exit == 0 and any("newer" in note and "install.sh --platform codex" in note for note in answer.json["notes"])


# --------------------------------------------------------------------------- #
# The command as a process, from a copy that the installer built (L30)
# --------------------------------------------------------------------------- #


@pytest.fixture(scope="module")
def real(tmp_path_factory) -> Installed:
    """This checkout, installed for Codex with the real ``uv``, offline. Tests that change it put it back."""
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("uv not found")
    cache = subprocess.run([uv, "cache", "dir"], capture_output=True, text=True, check=True).stdout.strip()
    top = Path(os.path.realpath(tmp_path_factory.mktemp("real")))
    deps = make_deps(environ={**os.environ, "UV_OFFLINE": "1", "UV_CACHE_DIR": cache})
    built = install_set.build(set_kit._REPO, "b" * 40, "codex", sys.executable, top / "root", deps=deps)
    set_kit._install(built, top / "home")
    return Installed(top / "root", built, top / "home")


class Done(NamedTuple):
    exit: int
    json: dict
    text: str

    @property
    def code(self) -> str | None:
        return (self.json["refusal"] or {}).get("code")


def process(kata: Installed, *argv: object, cwd: Path | None = None, flags: tuple[str, ...] = ("-I", "-S", "-B"), program: Path | None = None,
            python: Path | None = None, **env: str) -> Done:
    """One call as a skill makes it."""
    command = [python or install_set.set_python(kata.set), *flags, program or kata.set / "tools" / "krun.py", *argv]
    done = subprocess.run([os.fspath(part) for part in command], cwd=cwd or kata.home, capture_output=True, text=True, check=False,
                          env={"HOME": str(kata.home), "PATH": "/usr/bin:/bin", "TMPDIR": os.environ.get("TMPDIR", "/tmp"), **env})
    assert done.stdout.endswith("\n") and done.stdout.count("\n") == 1, (done.stdout, done.stderr)
    answer = json.loads(done.stdout)
    assert list(answer) == KEYS and answer["exit"] == done.returncode and done.stderr == "", (answer, done.stderr)
    return Done(done.returncode, answer, done.stdout)


def begin_here(repo: Path) -> list[str]:
    return ["begin", "--repo", str(repo), "--host", "claude", "--slug", "sample", "--start-commit", "HEAD", "--approval", "automatic", "--attended",
            "--push-block", "yes"]


def test_c_b4_calls_leave_the_installed_copy_as_it_was(real, tmp_path):
    repo = make_repo(tmp_path)
    first = process(real, "preflight", "--repo", repo, "--host", "codex", CODEX_THREAD_ID="s1")
    assert first.exit == 0 and first.json["data"]["start"]["ref"] == "main", first.text
    second = process(real, *begin_here(repo), CLAUDE_CODE_SESSION_ID="s1")
    assert second.exit == 0, second.text
    assert install_set.verify(real.set) == [] and not list(real.set.rglob("__pycache__"))
    third = process(real, "status", "--repo", repo, "--run", second.json["runId"], CLAUDE_CODE_SESSION_ID="s1")
    assert third.exit == 0 and third.json["data"]["thisSession"], third.text
    assert process(real, "verify-install", "--repo", repo, "--platform", "codex").json["data"]["commit"] == "b" * 40
    refused = process(real, "status", "--run")
    assert (refused.exit, refused.code) == (2, "bad-arguments")


def _marker(top: Path) -> tuple[Path, str]:
    """A file, and the line of Python that would make it."""
    return top / "it-ran", f"open({str(top / 'it-ran')!r}, 'w').close()\n"


def _rewrite(path: Path, change: Callable[[str], str]) -> Callable[[], None]:
    old = path.read_bytes()
    path.write_text(change(old.decode()), encoding="utf-8")
    return lambda: path.write_bytes(old)


def _add(path: Path, text: str) -> Callable[[], None]:
    path.write_text(text, encoding="utf-8")
    return path.unlink


def _remove(path: Path) -> Callable[[], None]:
    old = path.read_bytes()
    path.unlink()
    return lambda: path.write_bytes(old)


def _relink(path: Path, target: str) -> Callable[[], None]:
    old = os.readlink(path)
    path.unlink()
    path.symlink_to(target)

    def back() -> None:
        path.unlink()
        path.symlink_to(old)
    return back


def _with_new_record(kata: Installed, code: str) -> Callable[[], None]:
    """A changed module and a set record that agrees with it. Only the hash kept beside the sets tells."""
    module = kata.set / "tools" / "krun_env.py"
    undo = [_rewrite(module, lambda text: code + text)]

    def record(text: str) -> str:
        value = json.loads(text)
        value["files"]["tools/krun_env.py"] = install_set._hash(module)
        return json.dumps(value, sort_keys=True, indent=2) + "\n"

    undo.append(_rewrite(kata.set / "kata-set.json", record))
    return lambda: [back() for back in undo] and None


def _linked_module(kata: Installed, code: str) -> Callable[[], None]:
    """The module's own bytes, but reached through a link that can be pointed elsewhere after the check."""
    module, other = kata.set / "tools" / "krun_env.py", kata.root / "elsewhere.py"
    old = module.read_bytes()
    other.write_bytes(old)
    module.unlink()
    module.symlink_to(other)

    def back() -> None:
        module.unlink()
        other.unlink()
        module.write_bytes(old)
    return back


ALTERATIONS: dict[str, tuple[Callable[[Installed, str], Callable[[], None]], str]] = {
    "module": (lambda kata, code: _rewrite(kata.set / "tools" / "krun_env.py", lambda text: code + text), "tools/krun_env.py"),
    "dependency": (lambda kata, code: _rewrite(next(kata.set.glob("venv/lib/*/site-packages/yaml/__init__.py")), lambda text: code + text), "yaml/__init__.py"),
    "added": (lambda kata, code: _add(kata.set / "tools" / "argparse.py", code), "tools/argparse.py"),
    "removed": (lambda kata, code: _remove(kata.set / "docs" / "DESIGN.md"), "docs/DESIGN.md"),
    "skill": (lambda kata, code: _rewrite(kata.set / "skills" / "coordinate" / "kata-loop" / "SKILL.md", lambda text: text + "more\n"), "kata-loop/SKILL.md"),
    "link": (lambda kata, code: _relink(kata.set / "venv" / "bin" / "python3", "/usr/bin/true"), "venv/bin/python3"),
    "module behind a link": (_linked_module, "tools/krun_env.py"),
    "record": (_with_new_record, "kata-set.json"),
    "no record": (lambda kata, code: _remove(kata.set / "kata-set.json"), "kata-set.json"),
    "no current": (lambda kata, code: _remove(kata.root / "current.json"), "current.json"),
}


@pytest.mark.parametrize("name", ALTERATIONS)
def test_a8_5_an_altered_copy_ends_with_6_and_runs_nothing(real, tmp_path, name):
    repo = make_repo(tmp_path)
    marker, code = _marker(tmp_path)
    alter, named = ALTERATIONS[name]
    before = plain_git(repo, "for-each-ref"), sorted((repo / ".git").iterdir())
    back = alter(real, code)
    try:
        for argv in (begin_here(repo), ["status", "--repo", repo, "--run", RUN_ID], ["verify-install", "--repo", repo, "--platform", "codex"]):
            done = process(real, *argv)
            assert (done.exit, done.code, done.json["op"]) == (6, "set-altered", argv[0]), done.text
            assert named in done.text and "install.sh --platform codex" in done.text
    finally:
        back()
    assert not marker.exists() and (plain_git(repo, "for-each-ref"), sorted((repo / ".git").iterdir())) == before
    assert install_set.verify(real.set) == []


@pytest.mark.parametrize("change", ["altered", "missing"])
def test_a8_3_an_altered_skill_stops_the_start_on_codex(real, tmp_path, change):
    repo = make_repo(tmp_path)
    place = real.home / set_kit.SKILLS / "kata-loop"
    target = os.readlink(place)
    place.unlink()
    if change == "altered":
        shutil.copytree(target, place)
        write(place / ".kata-managed", "")
        write(place / "SKILL.md", "altered\n")
    try:
        argv = begin_here(repo)
        argv[argv.index("claude")] = "codex"
        for done in (process(real, *argv, "--goal-paused", "yes"), process(real, "preflight", "--repo", repo, "--host", "codex")):
            assert (done.exit, done.code) == (6, "skills-altered") and "kata-loop" in done.text, done.text
    finally:
        if place.is_dir():
            shutil.rmtree(place)
        place.symlink_to(target, target_is_directory=True)
    assert not (repo / ".git" / "kata" / "runs").exists()
    assert process(real, "verify-install", "--repo", repo, "--platform", "codex").exit == 0


def test_a8_6_nothing_is_loaded_from_the_current_folder_or_the_environment(real, tmp_path):
    repo = make_repo(tmp_path)
    marker, code = _marker(tmp_path)
    for name in ("json", "hashlib", "argparse", "krun_env", "krun", "yaml", "sitecustomize", "usercustomize"):
        write(repo / f"{name}.py", code)
    done = process(real, "preflight", "--repo", repo, "--host", "codex", cwd=repo, PYTHONPATH=str(repo), PYTHONSTARTUP=str(repo / "json.py"))
    assert done.exit == 0 and not marker.exists(), done.text
    process_without = subprocess.run([sys.executable, "-c", "import json"], cwd=repo, env={"PYTHONPATH": str(repo)}, check=False)
    assert process_without.returncode == 0 and marker.exists(), "without the options the planted file is loaded"


@pytest.mark.parametrize("flags", [("-B",), ("-I", "-B"), ("-S", "-B")])
def test_l30_another_way_to_start_is_refused(real, tmp_path, flags):
    """Without ``-I -S`` a file of the project can have been loaded before the first line of ``krun.py``."""
    done = process(real, "status", "--repo", tmp_path, "--run", RUN_ID, flags=flags)
    assert (done.exit, done.code) == (2, "bad-start") and "-I -S -B" in done.text


def test_l30_a_start_without_b_still_leaves_no_compiled_file(real, tmp_path):
    process(real, "status", "--repo", tmp_path, "--run", RUN_ID, flags=("-I", "-S"))
    assert install_set.verify(real.set) == []


def test_l30_a_checkout_is_not_an_installed_copy(real, tmp_path):
    done = process(real, "status", "--repo", tmp_path, "--run", RUN_ID, program=set_kit._REPO / "tools" / "krun.py")
    assert (done.exit, done.code) == (6, "not-an-installed-copy") and "install.sh" in done.text


def test_l32_a_copy_that_cannot_be_loaded_is_one_object_too(tmp_path):
    """The record agrees, but a module is missing in it. No traceback, and no other output."""
    top = Path(os.path.realpath(tmp_path))
    own = install(top, files={"tools/krun.py": (set_kit._REPO / "tools" / "krun.py").read_text(encoding="utf-8")})
    done = process(own, "status", "--repo", top, "--run", RUN_ID, python=Path(sys.executable))
    assert (done.exit, done.code) == (70, "internal-error") and "ModuleNotFoundError" in done.text and "Traceback" not in done.text


def test_l30_the_copy_is_searched_after_the_standard_library(tmp_path):
    """A module of the copy, or of a package in it, cannot take the place of one of Python's own."""
    top = Path(os.path.realpath(tmp_path))
    look = f"import json, sys\nopen({str(top / 'path.json')!r}, 'w').write(json.dumps(sys.path))\nraise ImportError\n"
    own = install(top, files={"tools/krun.py": (set_kit._REPO / "tools" / "krun.py").read_text(encoding="utf-8"), "tools/codex_session.py": look})
    assert process(own, "status", "--repo", top, "--run", RUN_ID, python=Path(sys.executable)).exit == 70
    path = json.loads((top / "path.json").read_text())
    own_places = [number for number, place in enumerate(path) if Path(place).is_relative_to(own.set)]
    assert len(own_places) == 2 and own_places == [len(path) - 2, len(path) - 1] and len(path) > 3, path
