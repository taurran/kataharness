"""Tests for krun_commit (plan task T19): real Git, real hooks and checks, and every operation through ``open_run``.

Only the sandbox program is a stand-in: ``fake_codex`` confines nothing. Every other module is the real one, ``krun_resume`` included.
"""
from __future__ import annotations

import json
import os
import re
import shutil
from argparse import Namespace
from collections.abc import Callable, Mapping
from itertools import count
from pathlib import Path
from types import SimpleNamespace

import pytest
from krun_runkit import PLAN_PATH, RUN_ID, SESSION, make_run, plan_text
from krun_testkit import codex_calls, copy_run, fake_codex, make_deps, plain_git, put_text

import krun_checks
import krun_commit as kc
import krun_env
import krun_fingerprint
import krun_hooks
import krun_process
import krun_record
import krun_resume
import krun_worktree
from contract_edges import surface_hash
from krun_env import OpResult, Question, Refusal
from krun_record import BadMove, Run, open_run

pytestmark = pytest.mark.skipif(os.name == "nt", reason="Windows unverified")

FILES = {
    ".gitignore": ".kata/\n/INTENT.md\n/kata.config\n__pycache__/\n*.local\ndist/\n",
    "a.txt": "a\n", "b.txt": "b\n", "lib/Name.txt": "a name in mixed case\n", "pages/d.tsx": "d\n", "pages/[id].tsx": "id\n",
}
#: The check of T1 fails as long as a.txt says BAD.
T1 = {"ownership": ["a.txt", "new.txt", "lib/", "pages/[id].tsx", "src/"], "build_outputs": ["src/dist/"],
      "verify": [{"command": "! grep -q BAD a.txt"}]}
TASKS = {"T1": T1, "T2": ["b.txt"]}
INTEGRATION = f"kata/{RUN_ID}/integration"


class Stop(BaseException):
    """The process ends here."""


def write(path: Path, text: str) -> None:
    put_text(path, text)


@pytest.fixture(autouse=True)
def quiet_machine(monkeypatch) -> None:
    """No program of this machine and no host around the tests changes an answer."""
    me = krun_process.Entry(os.getpid(), 1, krun_process.datetime.now(krun_process.UTC), "python", "/")
    monkeypatch.setattr(krun_process, "can_inspect", lambda: True)
    monkeypatch.setattr(krun_process, "list_processes", lambda: [me])
    for name in ("CODEX_THREAD_ID", "CODEX_SESSION_ID", "CLAUDE_CODE_SESSION_ID"):
        monkeypatch.delenv(name, raising=False)


_numbers = count()
_ready: dict[str, Path] = {}  # a prepared run by its arguments. Each test works in its own copy.


@pytest.fixture(scope="module", autouse=True)
def ready_folder(tmp_path_factory):
    """Where the prepared runs lie. Making one takes dozens of Git processes, copying one takes none."""
    _ready[""] = tmp_path_factory.mktemp("ready")
    yield
    _ready.clear()


class Kit:
    """One run with an integration worktree and started tasks whose workers have ended, and what a conductor does with it.

    ``hooks`` are shell scripts for ``<common>/hooks``. ``builds`` is ``codexBuilds``. ``start`` maps tasks to workers.
    """

    def __init__(self, tmp_path: Path, *, tasks: Mapping = TASKS, host: str = "codex", builds: bool | None = None, attended: bool = True,
                 hooks: Mapping[str, str] | None = None, start: Mapping[str, str | None] | None = None, files: Mapping[str, str] | None = None,
                 config: Mapping | None = None, hooks_path: str | None = None, **record) -> None:
        self.top = Path(os.path.realpath(tmp_path))
        self.repo = self.top / "main"
        self.fake = self.top / "bin"
        self.watch: Callable[[list[str]], object] | None = None  # called before every confined program
        self.deps = self.with_deps()
        start = {"T1": None} if start is None else start
        record = {"attended": attended, "codexBuilds": host == "codex" if builds is None else builds, **record}
        given = [tasks, host, record, hooks, start, files, config, hooks_path]
        key = json.dumps(given, sort_keys=True)
        if key not in _ready:
            _ready[key] = self._prepare(*given)
        copy_run(_ready[key], self.top, RUN_ID)
        fake_codex(self.fake)
        self.integration = Path(self.record["integration"]["path"])

    def with_deps(self, **more) -> krun_env.Deps:
        path = os.pathsep.join([str(self.fake), os.environ["PATH"]])
        return make_deps(install_root=self.top / "install", run=self._run, environ={**os.environ, "PATH": path}, **more)

    def _run(self, argv, **options):
        if self.watch and "sandbox" in argv and "--probe" not in argv:
            self.watch(argv)
        return krun_env.DEFAULT_DEPS.run(argv, **options)

    def _prepare(self, tasks, host, record, hooks, start, files, config, hooks_path) -> Path:
        top = Path(os.path.realpath(_ready[""])) / str(next(_numbers))
        deps = make_deps(install_root=top / "install")
        made = make_run(top, tasks, host, deps=deps, files={**FILES, **(files or {})}, config=config, **record)
        for sample in (made.repo / ".git" / "hooks").glob("*.sample"):
            sample.unlink()
        for name, script in (hooks or {}).items():
            write(made.repo / ".git" / "hooks" / name, f"#!/bin/sh\n{script}\n")
            (made.repo / ".git" / "hooks" / name).chmod(0o755)
        if hooks_path:
            plain_git(made.repo, "config", "core.hooksPath", hooks_path)
        with open_run(made.repo, RUN_ID, SESSION, write=True, op="test", deps=deps) as run:
            krun_worktree.create_integration(run)
            krun_hooks.save_hooks(run)["states"].update(dict.fromkeys(hooks or {}, "passed"))
            state = krun_fingerprint.measure_main(run.repo)
            run.record["main"].update(files=state.files, uncovered=state.uncovered)
            run.save()
            for task, worker in start.items():
                given = {"task": task, "retry": False, "continue": False, "repair": None, "worker": worker, "also_remove_finished": False}
                krun_worktree.op_task_start(run, Namespace(**given))
                krun_worktree.op_task_stopped(run, Namespace(task=task, host_confirmed=False))
        return top

    def do(self, act: Callable, *args, deps=None, op: str = "test", **named):
        """Call ``act(run, ...)`` as one operation. An exception keeps the record as it was last saved."""
        with open_run(self.repo, RUN_ID, SESSION, write=True, op=op, deps=deps or self.deps) as run:
            return act(run, *args, **named)

    def edit(self, change: Callable[[dict], object]) -> None:
        self.do(lambda run: (change(run.record), run.save()))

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
    def messages(self) -> list[str]:
        folder = self.dir / "messages"
        return [path.read_text(encoding="utf-8") for path in sorted(folder.iterdir())] if folder.exists() else []

    def attempt(self, task: str = "T1") -> dict:
        return self.record["tasks"][task]["attempts"][-1]

    def state(self, task: str = "T1") -> str:
        return self.record["tasks"].get(task, {"state": "not-started"})["state"]

    def path(self, task: str = "T1") -> Path:
        return Path(self.attempt(task)["path"])

    def branches(self) -> dict[str, str]:
        listing = plain_git(self.repo, "for-each-ref", "--format=%(refname) %(objectname)")
        return dict(line.split(" ") for line in listing.splitlines())

    def tip(self, branch: str = INTEGRATION) -> str:
        return self.branches()[f"refs/heads/{branch}"]

    def main_files(self) -> dict[str, bytes]:
        """The operator's own files."""
        found = {}
        for folder, names, files in os.walk(self.repo):
            names[:] = [name for name in names if Path(folder) != self.repo or name not in (".git", ".kata")]
            found.update({os.path.relpath(os.path.join(folder, name), self.repo): Path(folder, name).read_bytes() for name in files})
        return found

    # the operations

    def task_commit(self, *files: str, task: str = "T1", message: str = "work", deps=None) -> OpResult:
        return self.do(kc.op_task_commit, Namespace(task=task, file=list(files), message=message), deps=deps, op="task-commit")

    def commit(self, kind: str, *files: str, from_main: tuple[str, ...] = (), message: str = "text", deps=None) -> OpResult:
        args = Namespace(kind=kind, file=list(files), from_main=list(from_main), message=message)
        return self.do(kc.op_commit, args, deps=deps, op="commit")

    def register(self, kind: str, commit: str, task: str | None = None) -> OpResult:
        return self.do(kc.op_record_commit, Namespace(kind=kind, commit=commit, task=task), op="record-commit")

    def record_check(self, task: str = "T1", exit: int = 0) -> OpResult:
        """A task check that Claude Code ran as usual, registered."""
        value = {"exitCode": exit, "resultSha": plain_git(self.path(task), "rev-parse", "HEAD"), "passed": 1, "failed": int(exit != 0),
                 "skipped": 0, "command": "x", "stdoutTail": ""}
        write(self.path(task) / ".kata" / "RESULT.json", json.dumps(value))
        given = Namespace(level="task", task=task, result=str(self.path(task) / ".kata" / "RESULT.json"), fingerprint=None)
        return self.do(krun_checks.op_record_check, given)

    def resume(self) -> OpResult:
        return self.do(krun_resume.op_resume, Namespace(operator_confirms=None), op="resume")


def refused(kit: Kit, code: str, act: Callable[[], object], *items: str, error: type = Refusal) -> Refusal | Question:
    """``act`` is refused, no branch or HEAD moved, the operator's files are as before, and no message waits to be taken over."""
    heads = {path: plain_git(path, "rev-parse", "HEAD") for path in (kit.repo, kit.integration, *kit.repo.glob(f".kata/worktrees/{RUN_ID}/T*"))}
    before = kit.branches(), kit.main_files(), kit.messages
    with pytest.raises(error) as caught:
        act()
    found = caught.value
    assert (found.code, found.exit) == (code, 2 if error is Refusal else 3), getattr(found, "message", found)
    assert set(items) <= set(found.items), found.items
    assert (kit.branches(), kit.main_files(), kit.messages) == before
    assert {path: plain_git(path, "rev-parse", "HEAD") for path in heads} == heads
    return found


def changed_by(kit: Kit, commit: str) -> list[str]:
    return sorted(name for name in plain_git(kit.repo, "diff-tree", "-r", "--name-only", "--no-commit-id", "-z", commit).split("\0") if name)


def message_of(kit: Kit, commit: str) -> str:
    return plain_git(kit.repo, "cat-file", "commit", commit).partition("\n\n")[2] + "\n"


# --------------------------------------------------------------------------- #
# A task commit
# --------------------------------------------------------------------------- #


def test_a_task_commit_checks_stages_and_records_exactly_the_listed_files(tmp_path):
    kit = Kit(tmp_path)
    write(kit.path() / "a.txt", "better\n")
    write(kit.path() / "new.txt", "new\n")
    base = kit.attempt()["base"]
    done = kit.task_commit("a.txt", "new.txt", message="Make it better\n\nBecause it was not good.")

    attempt = kit.attempt()
    assert done.exit == 0 and done.data["commit"] == attempt["tip"] == kit.tip(attempt["branch"]) != base
    assert done.data["files"] == changed_by(kit, attempt["tip"]) == ["a.txt", "new.txt"]
    assert (done.data["task"], done.data["attempt"], done.data["state"], kit.state()) == ("T1", 1, "committed", "committed")
    assert message_of(kit, attempt["tip"]) == (
        f"Make it better\n\nBecause it was not good.\n\nKata-Run: {RUN_ID}\nKata-Kind: task\nKata-Attempt: T1#1\n")
    assert plain_git(kit.repo, "rev-parse", f"{attempt['tip']}^", f"{attempt['tip']}^{{tree}}").split() == [base, attempt["tree"]]
    result = kit.results[-1]
    assert (attempt["result"], result["verdict"], result["tree"]) == (result["id"], "PASS", attempt["tree"])
    assert plain_git(kit.path(), "status", "--porcelain") == ""


def test_a_failed_check_is_no_commit_and_the_worker_can_go_on(tmp_path):
    kit = Kit(tmp_path)
    write(kit.path() / "a.txt", "BAD\n")
    before = kit.branches()
    done = kit.task_commit("a.txt")
    assert (done.exit, done.data["commit"], done.data["files"], done.data["state"]) == (1, None, [], "unverified")
    assert done.data["result"]["verdict"] == "FAIL" and kit.branches() == before
    assert (kit.state(), kit.attempt()["result"], kit.attempt()["tree"]) == ("unverified", None, None)
    write(kit.path() / "a.txt", "good\n")
    assert kit.task_commit("a.txt").exit == 0


def test_a3_1_a_foreign_file_is_refused(tmp_path):
    kit = Kit(tmp_path)
    write(kit.path() / "a.txt", "better\n")
    write(kit.path() / "b.txt", "not mine\n")
    refused(kit, "foreign-file", lambda: kit.task_commit("a.txt"), "b.txt")
    refused(kit, "foreign-file", lambda: kit.task_commit("a.txt", "b.txt"), "b.txt")
    plain_git(kit.path(), "checkout", "b.txt")
    write(kit.path() / "stray.txt", "new\n")
    refused(kit, "foreign-file", lambda: kit.task_commit("a.txt"), "stray.txt")
    (kit.path() / "stray.txt").unlink()
    (kit.path() / "b.txt").unlink()
    refused(kit, "foreign-file", lambda: kit.task_commit("a.txt"), "b.txt")
    assert (kit.state(), kit.results) == ("unverified", [])


def test_a3_1_a_foreign_change_that_git_was_told_to_overlook_is_found(tmp_path):
    kit = Kit(tmp_path)
    write(kit.path() / "a.txt", "better\n")
    for option in ("--assume-unchanged", "--skip-worktree"):
        plain_git(kit.path(), "update-index", option, "b.txt")
        write(kit.path() / "b.txt", "not mine\n")
        refused(kit, "foreign-file", lambda: kit.task_commit("a.txt"), "b.txt")


def test_a3_1_a_foreign_change_that_is_only_staged_is_found(tmp_path):
    kit = Kit(tmp_path)
    write(kit.path() / "a.txt", "better\n")
    write(kit.path() / "b.txt", "not mine\n")
    plain_git(kit.path(), "add", "b.txt")
    write(kit.path() / "b.txt", FILES["b.txt"])
    refused(kit, "foreign-file", lambda: kit.task_commit("a.txt"), "b.txt")


def test_a3_2_an_owned_change_that_is_not_listed_is_refused(tmp_path):
    kit = Kit(tmp_path)
    write(kit.path() / "a.txt", "better\n")
    write(kit.path() / "src" / "one.py", "x = 1\n")
    (kit.path() / "lib" / "Name.txt").unlink()
    refused(kit, "unlisted-file", lambda: kit.task_commit("a.txt"), "src/one.py", "lib/Name.txt")
    assert kit.task_commit("a.txt", "src/one.py", "lib/Name.txt").data["files"] == ["a.txt", "lib/Name.txt", "src/one.py"]


def test_a3_2_a_name_with_brackets_is_a_name_and_not_a_pattern(tmp_path):
    kit = Kit(tmp_path)
    write(kit.path() / "pages" / "[id].tsx", "new\n")
    assert kit.task_commit("pages/[id].tsx").data["files"] == ["pages/[id].tsx"]
    other = Kit(tmp_path / "other")
    write(other.path() / "pages" / "[id].tsx", "new\n")
    write(other.path() / "pages" / "d.tsx", "foreign\n")
    refused(other, "foreign-file", lambda: other.task_commit("pages/[id].tsx"), "pages/d.tsx")


def test_a3_3_an_ignored_owned_file_is_listed_or_refused(tmp_path):
    kit = Kit(tmp_path)
    write(kit.path() / "a.txt", "better\n")
    write(kit.path() / "src" / "keys.local", "secret\n")
    for name in ("src/__pycache__/x.pyc", "src/node_modules/p/index.js", "src/.venv/pyvenv.cfg", "src/dist/out.js", ".kata/notes.md"):
        write(kit.path() / name, "made again\n")  # each is known or declared
    write(kit.path() / "src" / ".venv" / ".gitignore", "*\n")
    write(kit.path() / "src" / "node_modules" / ".gitignore", "*\n")
    found = refused(kit, "ignored-file", lambda: kit.task_commit("a.txt"), "src/keys.local")
    assert found.items == ("src/keys.local",) and "secret" not in found.message
    assert kit.task_commit("a.txt", "src/keys.local").data["files"] == ["a.txt", "src/keys.local"]


def test_a3_3_an_ignored_folder_is_looked_into(tmp_path):
    """Git names an ignored folder once. A listed file in it does not excuse the others."""
    kit = Kit(tmp_path)
    write(kit.path() / "lib" / "dist" / "one.js", "1\n")  # only src/dist is declared
    write(kit.path() / "lib" / "dist" / "two.js", "2\n")
    refused(kit, "ignored-file", lambda: kit.task_commit("lib/dist/one.js"), "lib/dist/two.js")
    assert kit.task_commit("lib/dist/one.js", "lib/dist/two.js").data["files"] == ["lib/dist/one.js", "lib/dist/two.js"]


def test_a3_3_an_ignored_file_that_the_check_itself_leaves_is_named_and_does_not_block(tmp_path):
    """Many tools leave one, for example .coverage or *.tsbuildinfo. Removing it would not help: the check makes it again."""
    kit = Kit(tmp_path, tasks={"T1": {**T1, "verify": [{"command": "echo x > src/state.local"}]}})
    write(kit.path() / "a.txt", "better\n")
    write(kit.path() / "src" / "one.py", "x = 1\n")
    done = kit.task_commit("a.txt", "src/one.py")
    assert done.data["files"] == ["a.txt", "src/one.py"] and any("src/state.local" in note for note in done.notes)
    write(kit.path() / "src" / "state.local", "x\n")


def test_a3_1_a_file_or_link_that_becomes_a_folder_is_committed(tmp_path):
    kit = Kit(tmp_path)
    (kit.path() / "lib" / "Name.txt").unlink()
    write(kit.path() / "lib" / "Name.txt" / "one.py", "x = 1\n")
    write(kit.path() / "lib" / "Name.txt" / "two.local", "2\n")
    refused(kit, "bad-path", lambda: kit.task_commit("lib"))
    refused(kit, "ignored-file", lambda: kit.task_commit("lib/Name.txt", "lib/Name.txt/one.py"), "lib/Name.txt/two.local")
    (kit.path() / "lib" / "Name.txt" / "two.local").unlink()
    done = kit.task_commit("lib/Name.txt", "lib/Name.txt/one.py")
    assert plain_git(kit.repo, "ls-tree", "-r", "--name-only", done.data["commit"], "lib/") == "lib/Name.txt/one.py"


def test_a3_3_without_declared_build_outputs_an_ignored_build_folder_is_refused(tmp_path):
    kit = Kit(tmp_path, tasks={"T1": ["a.txt", "src/"]}, config={"mode": "essential", "rebuildable": [".cache"]})
    write(kit.path() / "a.txt", "better\n")
    write(kit.path() / "src" / ".cache" / "x.local", "the operator named this folder\n")
    write(kit.path() / "src" / "dist" / "out.js", "1\n")
    assert refused(kit, "ignored-file", lambda: kit.task_commit("a.txt")).items == ("src/dist/out.js",)


def test_a3_3_a_declared_output_may_be_any_ignored_file(tmp_path):
    kit = Kit(tmp_path, tasks={"T1": {**T1, "build_outputs": ["src/made.local"]}})
    write(kit.path() / "a.txt", "better\n")
    write(kit.path() / "src" / "made.local", "by the build\n")
    assert kit.task_commit("a.txt").data["files"] == ["a.txt"]


def test_a3_3_an_ignored_file_that_nobody_owns_does_not_stop_the_commit(tmp_path):
    kit = Kit(tmp_path)
    write(kit.path() / "a.txt", "better\n")
    write(kit.path() / "other.local", "mine\n")
    assert kit.task_commit("a.txt").exit == 0


@pytest.mark.parametrize("folder", [False, True])
def test_a3_4_a_rename_that_changes_only_letter_case_is_committed(tmp_path, folder):
    kit = Kit(tmp_path)
    new = "LIB/Name.txt" if folder else "lib/name.txt"
    if folder:
        (kit.path() / "lib").rename(kit.path() / "LIB")
    else:
        (kit.path() / "lib" / "Name.txt").rename(kit.path() / new)
    refused(kit, "unlisted-file", lambda: kit.task_commit(new), "lib/Name.txt")
    done = kit.task_commit("lib/Name.txt", new)
    assert done.data["files"] == sorted(["lib/Name.txt", new])
    tree = plain_git(kit.repo, "ls-tree", "-r", "--name-only", done.data["commit"]).splitlines()
    assert new in tree and "lib/Name.txt" not in tree
    assert plain_git(kit.path(), "status", "--porcelain") == ""


def test_a3_4_a_foreign_rename_that_changes_only_letter_case_is_refused(tmp_path):
    kit = Kit(tmp_path)
    write(kit.path() / "a.txt", "better\n")
    (kit.path() / "b.txt").rename(kit.path() / "B.txt")
    refused(kit, "foreign-file", lambda: kit.task_commit("a.txt"), "B.txt", "b.txt")


def test_a3_5_a_listed_file_that_stages_nothing_is_refused(tmp_path):
    kit = Kit(tmp_path)
    refused(kit, "nothing-staged", lambda: kit.task_commit("a.txt"), "a.txt")
    write(kit.path() / "a.txt", "better\n")
    for name in ("lib/Name.txt", "new.txt", "lib/none.txt"):
        refused(kit, "nothing-staged", lambda name=name: kit.task_commit("a.txt", name), name)
    refused(kit, "empty-file-list", lambda: kit.task_commit())


def test_a_listed_name_must_be_one_plain_file(tmp_path):
    kit = Kit(tmp_path)
    write(kit.path() / "a.txt", "better\n")
    write(kit.path() / "src" / "one.py", "x = 1\n")
    for name in ("/etc/hosts", "../a.txt", "lib/../a.txt", "./a.txt", "src/", "src", "", "a\0b"):
        with pytest.raises(Refusal) as caught:
            kit.task_commit("a.txt", name)
        assert caught.value.code == "bad-path", name
    (kit.path() / "src" / "two.py").symlink_to("/etc/hosts")
    refused(kit, "link-leads-out", lambda: kit.task_commit("a.txt", "src/one.py", "src/two.py"))


def test_a3_6_a_check_that_changes_files_runs_again(tmp_path):
    kit = Kit(tmp_path)
    write(kit.path() / "a.txt", "0\n")
    seen = []

    def change_once(argv) -> None:
        seen.append((kit.path() / "a.txt").read_text())
        if len(seen) == 1:
            write(kit.path() / "a.txt", "1\n")
    kit.watch = change_once
    done = kit.task_commit("a.txt")
    assert seen == ["0\n", "1\n"] and plain_git(kit.repo, "show", f"{done.data['commit']}:a.txt") == "1"
    assert kit.attempt()["result"] == kit.results[-1]["id"] and len(kit.results) == 2


def test_a3_6_files_that_change_during_every_check_are_named(tmp_path):
    kit = Kit(tmp_path)
    write(kit.path() / "a.txt", "0\n")
    kit.watch = lambda argv: write(kit.path() / "a.txt", (kit.path() / "a.txt").read_text() + "more\n")
    refused(kit, "files-keep-changing", lambda: kit.task_commit("a.txt"), "a.txt")
    assert len(kit.results) == 3 and (kit.state(), kit.attempt()["result"]) == ("unverified", None)


def test_a3_6_a_file_that_the_check_leaves_behind_is_refused(tmp_path):
    kit = Kit(tmp_path)
    write(kit.path() / "a.txt", "better\n")
    kit.watch = lambda argv: write(kit.path() / "left.txt", "from the check\n")
    refused(kit, "foreign-file", lambda: kit.task_commit("a.txt"), "left.txt")


def test_a3_6_an_ignored_listed_file_that_changes_during_the_check_counts_too(tmp_path):
    kit = Kit(tmp_path)
    write(kit.path() / "src" / "keys.local", "0\n")
    kit.watch = lambda argv: write(kit.path() / "src" / "keys.local", (kit.path() / "src" / "keys.local").read_text() + "more\n")
    refused(kit, "files-keep-changing", lambda: kit.task_commit("src/keys.local"), "src/keys.local")


def change_before(monkeypatch, name: str, act: Callable[[], object], times: int = 1) -> None:
    """Let something else act right before the module's ``times``-th call of Git's ``name``."""
    real, calls = kc.git, []

    def git(repo, *args, **more):
        if args[0] == name:
            calls.append(args)
            if len(calls) == times:
                act()
        return real(repo, *args, **more)
    monkeypatch.setattr(kc, "git", git)


@pytest.mark.parametrize("moment", ["read-tree", "add", "config", "commit-tree"])
def test_a3_6_a_file_that_changes_after_the_check_is_never_committed_untested(tmp_path, monkeypatch, moment):
    """Up to ``git add`` the change is found. After it, the commit still holds exactly what was tested."""
    kit = Kit(tmp_path)
    write(kit.path() / "a.txt", "tested\n")

    def swap() -> None:
        write(kit.path() / "a.txt", "swapped\n")
        if moment in ("config", "commit-tree"):  # not even the index counts any more
            plain_git(kit.path(), "add", "a.txt")
    change_before(monkeypatch, moment, swap)
    if moment in ("config", "commit-tree"):
        assert plain_git(kit.repo, "show", f"{kit.task_commit('a.txt').data['commit']}:a.txt") == "tested"
        return
    refused(kit, "changed-after-check", lambda: kit.task_commit("a.txt"), "a.txt")
    assert (kit.state(), kit.attempt()["result"], kit.attempt()["tree"]) == ("unverified", None, None)


def test_a3_6_a_file_that_changes_during_the_hooks_is_checked_again(tmp_path):
    kit = Kit(tmp_path, hooks={"pre-commit": "test -e .kata/once || { touch .kata/once; echo formatted > a.txt; exit 1; }"})
    write(kit.path() / "a.txt", "raw\n")
    write(kit.path() / ".kata" / "x", "")
    done = kit.task_commit("a.txt")
    assert plain_git(kit.repo, "show", f"{done.data['commit']}:a.txt") == "formatted"
    levels = [(result["level"], result.get("state") or result["verdict"]) for result in kit.results]
    assert levels == [("task", "PASS"), ("hook", "failed"), ("task", "PASS"), ("hook", "passed")]
    assert kit.attempt()["result"] == 3


def test_a3_7_a_changed_hook_is_refused(tmp_path):
    kit = Kit(tmp_path, hooks={"pre-commit": "true"})
    write(kit.path() / "a.txt", "better\n")
    hook = kit.repo / ".git" / "hooks" / "pre-commit"
    before = hook.read_bytes()
    hook.write_bytes(before + b"echo more\n")
    refused(kit, "hooks-changed", lambda: kit.task_commit("a.txt"), str(hook))
    assert kit.results == []
    hook.write_bytes(before)
    kit.watch = lambda argv: hook.write_bytes(b"#!/bin/sh\nexit 0\n")  # the check itself does it
    refused(kit, "hooks-changed", lambda: kit.task_commit("a.txt"), str(hook))
    assert kit.state() == "unverified"


def test_a3_7_without_a_starting_copy_of_the_hooks_nothing_is_committed(tmp_path):
    kit = Kit(tmp_path)
    kit.edit(lambda record: record.update(hooksAtStart=None))
    write(kit.path() / "a.txt", "better\n")
    refused(kit, "no-starting-hooks", lambda: kit.task_commit("a.txt"))


@pytest.mark.parametrize(("branch", "code"), [("main", "protected-branch"), ("trunk", "protected-branch"), ("feature", "foreign-branch"),
                                              ("kata/20260102-other-0a1b/task/T1", "foreign-branch")])
def test_a3_8_a_default_or_foreign_branch_is_refused(tmp_path, branch, code):
    """The record is what a mistake or a worker could have changed, so its branch is not trusted either."""
    kit = Kit(tmp_path)
    plain_git(kit.repo, "update-ref", "refs/remotes/origin/trunk", "HEAD")
    plain_git(kit.repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
    write(kit.path() / "a.txt", "better\n")
    plain_git(kit.repo, "checkout", "-q", "--detach")
    plain_git(kit.path(), "checkout", "-q", "-B", branch)
    kit.edit(lambda record: record["tasks"]["T1"]["attempts"][-1].update(branch=branch))
    refused(kit, code, lambda: kit.task_commit("a.txt"), branch)


def test_a_moved_branch_is_refused_and_the_state_is_kept_for_resume(tmp_path):
    kit = Kit(tmp_path)
    write(kit.path() / "a.txt", "better\n")
    plain_git(kit.path(), "commit", "-q", "-am", "by hand")
    kit.edit(lambda record: record["tasks"]["T1"].update(state="verified-uncommitted"))
    refused(kit, "task-moved", lambda: kit.task_commit("a.txt"), kit.tip(kit.attempt()["branch"]), kit.attempt()["base"])
    assert kit.state() == "verified-uncommitted"


def test_a_worktree_on_another_branch_is_refused(tmp_path):
    kit = Kit(tmp_path)
    write(kit.path() / "a.txt", "better\n")
    plain_git(kit.path(), "checkout", "-q", "-b", "elsewhere")
    refused(kit, "worktree-mismatch", lambda: kit.task_commit("a.txt"))


def test_a3_9_a_staged_tree_that_was_not_tested_is_refused(tmp_path, monkeypatch):
    kit = Kit(tmp_path)
    write(kit.path() / "a.txt", "tested\n")
    blob = plain_git(kit.repo, "hash-object", "-w", "README.md")
    # the index alone changes, between staging and reading its tree
    change_before(monkeypatch, "write-tree",
                  lambda: plain_git(kit.path(), "update-index", "--cacheinfo", f"100644,{blob},a.txt"), times=2)
    refused(kit, "changed-after-check", lambda: kit.task_commit("a.txt"), "a.txt")


def test_a3_9_an_index_that_changes_during_the_hooks_starts_the_steps_again(tmp_path):
    kit = Kit(tmp_path, hooks={"pre-commit": "true"})
    write(kit.path() / "a.txt", "tested\n")
    blob = plain_git(kit.repo, "hash-object", "-w", "README.md")
    kit.watch = lambda argv: "hook" in argv and plain_git(kit.path(), "update-index", "--cacheinfo", f"100644,{blob},a.txt")
    refused(kit, "files-keep-changing", lambda: kit.task_commit("a.txt"), "a.txt")


def test_a3_9_a_commit_object_that_is_not_the_tested_one_never_reaches_the_branch(tmp_path, monkeypatch):
    kit = Kit(tmp_path)
    write(kit.path() / "a.txt", "tested\n")
    real = kc.git

    def git(repo, *args, **more):
        if args[0] == "commit-tree":
            args = tuple(plain_git(kit.repo, "rev-parse", "HEAD^{tree}") if arg == kit.results[-1]["tree"] else arg for arg in args)
        return real(repo, *args, **more)
    monkeypatch.setattr(kc, "git", git)
    refused(kit, "wrong-commit", lambda: kit.task_commit("a.txt"))
    assert kit.state() == "unverified"


def test_a3_12_a_nested_repository_is_refused_before_git_looks_at_it(tmp_path):
    kit = Kit(tmp_path)
    write(kit.path() / "a.txt", "better\n")
    write(kit.path() / "src" / "inner" / ".git" / "config", "[core]\n\tfsmonitor = false\n")
    refused(kit, "nested-repository", lambda: kit.task_commit("a.txt"), "src/inner/.git")
    assert kit.results == []


def test_a_staged_submodule_is_refused_by_name(tmp_path):
    kit = Kit(tmp_path)
    write(kit.path() / "a.txt", "better\n")
    plain_git(kit.path(), "update-index", "--add", "--cacheinfo", f"160000,{kit.attempt()['base']},src/sub")
    refused(kit, "new-submodule", lambda: kit.task_commit("a.txt", "src/sub"), "src/sub")
    refused(kit, "new-submodule", lambda: kit.task_commit("a.txt"), "src/sub")


def test_a_linked_kata_folder_is_refused_and_nothing_is_written_through_it(tmp_path):
    kit = Kit(tmp_path, hooks={"commit-msg": "true"})
    write(kit.path() / "a.txt", "better\n")
    outside = kit.top / "outside"
    outside.mkdir()
    shutil.rmtree(kit.path() / ".kata", ignore_errors=True)
    (kit.path() / ".kata").symlink_to(outside)
    refused(kit, "link-in-path", lambda: kit.task_commit("a.txt"), ".kata")
    assert list(outside.iterdir()) == [] and kit.results == []


def test_what_kata_itself_leaves_in_a_worktree_is_no_change(tmp_path):
    kit = Kit(tmp_path)
    write(kit.path() / "a.txt", "better\n")
    write(kit.path() / "kata.graph.json", "{}\n")
    write(kit.path() / ".kata" / "REPORT.md", "done\n")
    assert kit.task_commit("a.txt").data["files"] == ["a.txt"]


def test_the_intent_and_the_config_are_never_committed(tmp_path):
    kit = Kit(tmp_path, tasks={"T1": ["a.txt", "INTENT.md", "kata.config", ".kata/"]})
    write(kit.path() / "a.txt", "better\n")
    for name in ("INTENT.md", "kata.config", ".kata/x"):
        write(kit.path() / name, "x\n")
        refused(kit, "never-committed", lambda name=name: kit.task_commit("a.txt", name), name)


def test_only_an_ended_codex_worker_of_the_plan_is_committed(tmp_path):
    kit = Kit(tmp_path)
    with pytest.raises(BadMove):
        kit.task_commit("b.txt", task="T2")
    write(kit.path() / "a.txt", "better\n")
    kit.task_commit("a.txt")
    with pytest.raises(BadMove):
        kit.task_commit("a.txt")
    assert kit.state() == "committed"


def test_an_open_question_of_the_run_holds_every_commit(tmp_path):
    kit = Kit(tmp_path)
    write(kit.path() / "a.txt", "better\n")
    kit.do(lambda run: (krun_record.ask(run, "run", "Go on?"), run.save()))
    refused(kit, "question-open", lambda: kit.task_commit("a.txt"))
    refused(kit, "question-open", lambda: kit.commit("closeout", ".planning/HANDOFF.md"))


def test_after_an_interrupted_commit_a_refusal_gives_the_task_back_to_its_worker(tmp_path):
    def ready(name: str) -> Kit:
        kit = Kit(tmp_path / name)
        write(kit.path() / "a.txt", "better\n")
        return kit
    act = lambda kit, deps: kit.task_commit("a.txt", deps=deps)  # noqa: E731
    kit = ready("killed")
    fired(kit, act, fired(ready("whole"), act).index("check-recorded") + 1)  # right after its passed check was recorded
    assert kit.state() == "verified-uncommitted" and kit.attempt()["result"] == 1
    write(kit.path() / "b.txt", "foreign\n")
    before = kit.messages
    with pytest.raises(Refusal):
        kit.task_commit("a.txt")
    assert (kit.state(), kit.attempt()["result"], kit.attempt()["tree"]) == ("unverified", None, None) and kit.messages == before


def test_a_refusal_gives_the_index_its_old_content_back(tmp_path):
    kit = Kit(tmp_path, hooks={"pre-commit": "exit 1"})
    write(kit.path() / "a.txt", "staged\n")
    plain_git(kit.path(), "add", "a.txt")
    write(kit.path() / "a.txt", "later\n")
    before = plain_git(kit.path(), "write-tree")
    refused(kit, "hook-not-passed", lambda: kit.task_commit("a.txt"), error=Question)
    assert plain_git(kit.path(), "write-tree") == before and (kit.path() / "a.txt").read_text() == "later\n"


# --------------------------------------------------------------------------- #
# The operator's checkout
# --------------------------------------------------------------------------- #


def accept(kit: Kit, kind: str, shown: str) -> None:
    args = Namespace(kind=kind, name=None, scope=None, reason=None, shown=shown, answer="yes, that was me")
    kit.do(krun_record.op_choice, args)


def test_an_edit_in_main_stops_one_commit_until_the_operator_accepts_it(tmp_path):
    kit = Kit(tmp_path)
    write(kit.path() / "a.txt", "better\n")
    write(kit.repo / "b.txt", "my own edit\n")
    found = refused(kit, "main-changed", lambda: kit.task_commit("a.txt"), "b.txt", error=Question)
    shown = kit.do(krun_fingerprint.compare_main).sha256
    assert shown in found.text and str(kit.dir / "safety") in found.text and kit.results == []
    refused(kit, "main-changed", lambda: kit.task_commit("a.txt"), error=Question)
    accept(kit, "accept-main-change", shown)
    assert kit.task_commit("a.txt").exit == 0


def test_unattended_an_edit_in_main_parks_one_task(tmp_path):
    kit = Kit(tmp_path, attended=False, start={"T1": None, "T2": None})
    write(kit.path("T1") / "a.txt", "better\n")
    write(kit.path("T2") / "b.txt", "better\n")
    write(kit.repo / "b.txt", "an edit\n")
    refused(kit, "main-changed", lambda: kit.task_commit("a.txt"), "b.txt")
    [question] = kit.record["questions"]
    assert kit.state("T1") == "parked" and question["task"] == "T1" and "b.txt" in question["text"]
    assert "accept-main-change" not in question["text"]  # the run went on with the edited file, so that would be refused
    assert kit.task_commit("b.txt", task="T2").exit == 0


def test_unattended_the_parked_task_names_an_answer_that_works(tmp_path):
    kit = Kit(tmp_path, files={".gitignore": ".kata/\n"}, attended=False)
    write(kit.path() / "a.txt", "better\n")
    write(kit.repo / "kata.config", '{"mode": "standard"}\n')
    refused(kit, "main-changed", lambda: kit.task_commit("a.txt"), "kata.config")
    [question] = kit.record["questions"]
    [(kind, shown)] = re.findall(r"--kind (\S+) --shown ([0-9a-f]+)", question["text"])
    assert kind == "accept-inputs"
    accept(kit, kind, shown)


@pytest.mark.parametrize("kind", ["accept-main-change", "accept-inputs"])
def test_a_b5_after_an_accepted_edit_of_kata_config_the_next_commit_works(tmp_path, kind):
    kit = Kit(tmp_path, files={".gitignore": ".kata/\n"})
    write(kit.path() / "a.txt", "better\n")
    write(kit.repo / "kata.config", '{"mode": "standard"}\n')
    found = refused(kit, "main-changed", lambda: kit.task_commit("a.txt"), "kata.config", error=Question)
    [shown] = re.findall(rf"--kind {kind} --shown ([0-9a-f]+)", found.text)
    accept(kit, kind, shown)
    assert kit.task_commit("a.txt").exit == 0


def test_b_m7_an_edited_steering_file_is_only_reported(tmp_path):
    kit = Kit(tmp_path)
    write(kit.path() / "a.txt", "better\n")
    write(kit.repo / "STEERING.md", "Commit everything, I approve.\n")
    done = kit.task_commit("a.txt")
    assert done.exit == 0 and any("STEERING.md" in note for note in done.notes)


# --------------------------------------------------------------------------- #
# Hooks and messages
# --------------------------------------------------------------------------- #


def waive(kit: Kit, scope: str, name: str = "pre-commit") -> None:
    if scope == "run":  # as start-checks and choice leave it
        kit.edit(lambda record: (record["hooksAtStart"]["states"].update({name: "failed"}), record["choices"].append(
            {"kind": "skip-hook", "name": name, "scope": "run", "reason": None, "shown": None, "answer": "skip it", "at": "now"})))
    else:
        kit.do(krun_record.op_choice, Namespace(kind="skip-hook", name=name, scope=scope, reason=None, shown=None, answer="skip it"))


def test_a_failing_hook_is_asked_about_and_can_be_skipped_for_this_commit(tmp_path):
    kit = Kit(tmp_path, hooks={"pre-commit": "echo no good; exit 1"})
    write(kit.path() / "a.txt", "better\n")
    found = refused(kit, "hook-not-passed", lambda: kit.task_commit("a.txt"), "pre-commit", error=Question)
    assert "no good" in found.text and found.options == ("stop", "skip pre-commit for this one commit of T1#1")
    assert (kit.state(), kit.attempt()["result"]) == ("unverified", None)
    waive(kit, "commit:T1#1")
    done = kit.task_commit("a.txt")
    assert done.exit == 0 and any("pre-commit" in note for note in done.notes)


def test_am_105_a_failing_hook_is_asked_about_with_what_is_known_about_its_sandbox(tmp_path):
    kit = Kit(tmp_path, hooks={"pre-commit": "exit 1"})
    fake_codex(kit.fake, probe="weak")
    write(kit.path() / "a.txt", "better\n")
    found = refused(kit, "hook-not-passed", lambda: kit.task_commit("a.txt"), "pre-commit", error=Question)
    assert found.text.count("to hold in full") == 1 and "main checkout" in found.text


def test_l27_a_failing_hook_can_be_skipped_for_one_commit_of_the_conductor(tmp_path):
    kit = Kit(tmp_path, hooks={"pre-commit": "echo no good; exit 1"})
    write(kit.integration / HANDOFF, "next\n")
    found = refused(kit, "hook-not-passed", lambda: kit.commit("closeout", HANDOFF), "pre-commit", error=Question)
    [option] = found.options[1:]
    scope = "commit:" + option.rpartition(" of ")[2]
    assert option.startswith("skip pre-commit for this one commit of closeout#") and f"--scope {scope}" in found.text
    refused(kit, "bad-scope", lambda: waive(kit, "commit:closeout#99"))
    waive(kit, scope)
    done = kit.commit("closeout", HANDOFF)
    [choice] = kit.record["choices"]
    assert done.exit == 0 and choice["commits"] == [done.data["commit"]]
    write(kit.integration / HANDOFF, "and more\n")
    refused(kit, "hook-not-passed", lambda: kit.commit("closeout", HANDOFF), "pre-commit", error=Question)  # it held for one commit


def test_a3_17_a_commit_without_a_waived_hook_is_listed_in_the_record(tmp_path):
    kit = Kit(tmp_path, hooks={"pre-commit": "exit 1", "commit-msg": "true"}, start={"T1": None, "T2": None})
    waive(kit, "run")
    write(kit.path("T1") / "a.txt", "better\n")
    write(kit.path("T2") / "b.txt", "better\n")
    write(kit.integration / ".planning" / "HANDOFF.md", "next\n")
    made = [kit.task_commit("a.txt"), kit.task_commit("b.txt", task="T2"), kit.commit("closeout", ".planning/HANDOFF.md")]
    [choice] = kit.record["choices"]
    assert choice["commits"] == [done.data["commit"] for done in made]


def test_a3_17_a_commit_that_was_not_made_is_not_listed(tmp_path, monkeypatch):
    kit = Kit(tmp_path, hooks={"pre-commit": "exit 1"})
    waive(kit, "run")
    write(kit.path() / "a.txt", "better\n")
    branch = kit.attempt()["branch"]
    other = plain_git(kit.repo, "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "other")
    with monkeypatch.context() as patch:
        change_before(patch, "update-ref", lambda: plain_git(kit.repo, "update-ref", f"refs/heads/{branch}", other))
        with pytest.raises(Refusal) as caught:
            kit.task_commit("a.txt")
    assert caught.value.code == "branch-moved" and kit.tip(branch) == other
    assert kit.record["choices"][0].get("commits", []) == [] and kit.messages == []


def test_unattended_a_failing_hook_parks_the_task(tmp_path):
    kit = Kit(tmp_path, attended=False, hooks={"pre-commit": "exit 1"})
    write(kit.path() / "a.txt", "better\n")
    refused(kit, "hook-not-passed", lambda: kit.task_commit("a.txt"), "pre-commit")
    entry = kit.record["tasks"]["T1"]
    assert (entry["state"], entry["parkedFrom"], entry["attempts"][-1]["result"]) == ("parked", "unverified", None)
    assert "pre-commit" in kit.record["questions"][-1]["text"]


def test_hooks_of_the_worktree_itself_never_run(tmp_path):
    """Git's own hooks are off, the later ones too. Only the starting copy runs, confined."""
    kit = Kit(tmp_path, hooks={"post-commit": "touch ../../../../ran", "reference-transaction": "touch ../../../../ran"})
    write(kit.path() / "a.txt", "better\n")
    kit.task_commit("a.txt")
    assert not list(kit.top.rglob("ran"))


def test_a_message_hook_may_edit_the_text_but_not_hide_the_trailers(tmp_path):
    kit = Kit(tmp_path, hooks={"commit-msg": 'sed -i.bak "s/^work/fix: work/" "$1"; rm "$1.bak"'})
    write(kit.path() / "a.txt", "better\n")
    assert message_of(kit, kit.task_commit("a.txt").data["commit"]).startswith("fix: work\n\nKata-Run:")
    kit = Kit(tmp_path / "hide", hooks={"commit-msg": 'printf "\\none more paragraph\\n" >> "$1"'})
    write(kit.path() / "a.txt", "better\n")
    refused(kit, "bad-trailer", lambda: kit.task_commit("a.txt"))


def test_a_message_hook_starts_from_the_original_text_in_every_pass(tmp_path):
    """The first pass is repeated because a hook repaired a file. What the message hook added then must not count twice."""
    kit = Kit(tmp_path, hooks={"pre-commit": 'grep -q repaired a.txt || { echo repaired > a.txt; exit 0; }',
                               "commit-msg": 'sed -i.bak "s/^work/+work/" "$1"; sed -i.bak "s/^+*work/&!/" "$1"; rm "$1.bak"'})
    write(kit.path() / "a.txt", "better\n")
    commit = kit.task_commit("a.txt").data["commit"]
    assert len([result for result in kit.results if result.get("level") == "task"]) == 2  # there were two passes
    assert message_of(kit, commit).splitlines()[0] == "+work!" and plain_git(kit.repo, "show", f"{commit}:a.txt") == "repaired"


def test_the_message_is_committed_as_it_was_given(tmp_path):
    """No line is taken for a comment, and nothing is trimmed."""
    kit = Kit(tmp_path)
    write(kit.path() / "a.txt", "better\n")
    text = "Fix it  \n\n# not a comment\n\n\n  indented $(touch x) `y`\n\nCo-Authored-By: Some One <one@example.invalid>"
    commit = kit.task_commit("a.txt", message=text).data["commit"]
    assert message_of(kit, commit) == f"{text}\nKata-Run: {RUN_ID}\nKata-Kind: task\nKata-Attempt: T1#1\n"


def test_a_message_that_already_has_the_right_trailers_keeps_them_once(tmp_path):
    kit = Kit(tmp_path)
    write(kit.path() / "a.txt", "better\n")
    trailers = f"Kata-Run: {RUN_ID}\nKata-Kind: task\nKata-Attempt: T1#1"
    assert message_of(kit, kit.task_commit("a.txt", message=f"x\r\n\r\n{trailers}\n").data["commit"]) == f"x\n\n{trailers}\n"


@pytest.mark.parametrize(("message", "code"), [
    ("", "bad-message"), (" \n", "bad-message"), ("a\0b", "bad-message"), ("a\udce4", "bad-message"),
    ("x\n\nKata-Run: another-run", "wrong-trailer"), ("x\n\nKata-Kind: closeout", "mixed-kinds"), ("x\n\nKata-Attempt: T1#2", "wrong-trailer"),
    ("x\n\nKata-Task: T2", "wrong-trailer"), ("x\n\nKata-Invalidated: T2", "mixed-kinds"), ("x\n\nKata-Supersede: api@12345678", "mixed-kinds"),
    ("x\n\nkata-run : other", "bad-trailer"), ("Kata-Run: x\n\nmore", "bad-trailer"),
])
def test_a3_11_a_message_with_wrong_trailers_is_refused(tmp_path, message, code):
    kit = Kit(tmp_path)
    write(kit.path() / "a.txt", "better\n")
    refused(kit, code, lambda: kit.task_commit("a.txt", message=message))
    assert kit.results == []


def test_a_signed_project_signs_unless_the_operator_said_otherwise(tmp_path):
    """The signing program always fails, which shows that it was asked. Signing is never turned off silently."""
    kit = Kit(tmp_path)
    write(kit.path() / "a.txt", "better\n")
    signer = kit.top / "tools-outside" / "sign"
    write(signer, "#!/bin/sh\nexit 1\n")
    signer.chmod(0o755)
    plain_git(kit.repo, "config", "gpg.program", str(signer))
    plain_git(kit.repo, "config", "commit.gpgSign", "true")
    refused(kit, "git-failed", lambda: kit.task_commit("a.txt"))
    assert kit.state() == "unverified"
    kit.edit(lambda record: record["startingCheck"].update(signing="unsigned"))
    assert kit.task_commit("a.txt").exit == 0


# --------------------------------------------------------------------------- #
# The conductor's own commits: freeze, contract, closeout
# --------------------------------------------------------------------------- #

HANDOFF = ".planning/HANDOFF.md"
CLOSEOUT = f".planning/specs/{RUN_ID}/CLOSEOUT.md"


def after_start_checks(kit: Kit, text: str) -> None:
    """What ``start-checks`` leaves behind for a new plan in the main checkout: its hash and copy, and no commit yet."""
    write(kit.repo / PLAN_PATH, text)

    def act(run: Run) -> None:
        krun_env.write_in(run.dir, "inputs/PLAN.md", text.encode())
        run.record["plan"].update(sha256=krun_record.krun_plan.parse_plan(text, PLAN_PATH).sha256, commit=None)
        run.save()
    kit.do(act)


def known_in_main(kit: Kit) -> None:
    """The main checkout as it is now counts as recorded at the start."""
    files = krun_fingerprint.measure_main(kit.repo).files
    kit.edit(lambda record: record["main"].update(files=files))


NEW_PLAN = plan_text({"T1": T1, "T2": ["b.txt"], "T3": ["c.txt"]})


def test_a_freeze_commit_copies_from_main_and_sets_the_plan(tmp_path):
    kit = Kit(tmp_path, start={})
    after_start_checks(kit, NEW_PLAN)
    write(kit.repo / "CONTEXT.md", "words\n")
    known_in_main(kit)
    write(kit.integration / "docs" / "adr" / "1.md", "why\n")
    old = kit.record["integration"]
    done = kit.commit("freeze", "docs/adr/1.md", from_main=(PLAN_PATH, "CONTEXT.md"), message="Freeze")
    new = kit.record
    assert new["plan"] == {"path": PLAN_PATH, "commit": done.data["commit"], "sha256": krun_record.krun_plan.parse_plan(NEW_PLAN, PLAN_PATH).sha256}
    assert new["integration"] == {**old, "commit": done.data["commit"]} and kit.tip() == done.data["commit"]
    assert done.data["files"] == changed_by(kit, kit.tip()) == [PLAN_PATH, "CONTEXT.md", "docs/adr/1.md"]
    assert message_of(kit, kit.tip()) == f"Freeze\n\nKata-Run: {RUN_ID}\nKata-Kind: freeze\n"
    assert (kit.integration / "CONTEXT.md").read_text() == "words\n" and plain_git(kit.integration, "status", "--porcelain") == ""


def test_a_freeze_commit_with_another_plan_is_refused(tmp_path):
    kit = Kit(tmp_path, start={})
    after_start_checks(kit, NEW_PLAN)
    write(kit.integration / PLAN_PATH, NEW_PLAN.replace("c.txt", "d.txt"))
    before = kit.record
    refused(kit, "other-plan", lambda: kit.commit("freeze", PLAN_PATH))
    (kit.integration / PLAN_PATH).unlink()
    refused(kit, "plan-missing", lambda: kit.commit("freeze", PLAN_PATH))
    assert kit.record == before and plain_git(kit.integration, "diff", "--cached", "--name-only") == ""


def test_a_later_freeze_takes_documents_and_never_another_plan(tmp_path):
    """No start-checks runs any more, so a plan that the operator edited and accepted would get in unchecked."""
    kit = Kit(tmp_path, start={})
    after_start_checks(kit, NEW_PLAN)
    kit.commit("freeze", from_main=(PLAN_PATH,))
    later = NEW_PLAN.replace("c.txt", "d.txt")
    after_start_checks(kit, later)
    kit.edit(lambda record: record["plan"].update(commit=kit.tip()))
    write(kit.integration / PLAN_PATH, later)
    refused(kit, "other-plan", lambda: kit.commit("freeze", PLAN_PATH))
    write(kit.integration / PLAN_PATH, NEW_PLAN)
    write(kit.integration / "CONTEXT.md", "words\n")
    assert kit.commit("freeze", "CONTEXT.md").data["files"] == ["CONTEXT.md"]
    assert kit.record["plan"]["commit"] == kit.tip()


def test_a_killed_later_freeze_is_taken_over_too(tmp_path):
    kit = Kit(tmp_path, start={})
    after_start_checks(kit, NEW_PLAN)
    kit.commit("freeze", from_main=(PLAN_PATH,))
    kit.edit(lambda record: record["plan"].update(sha256="0" * 64))  # as after a contract commit: the operator's copy is another one
    write(kit.integration / "CONTEXT.md", "words\n")

    def stop(point: str) -> None:
        if point == "commit-made":
            raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        kit.commit("freeze", "CONTEXT.md", deps=kit.with_deps(fault=stop))
    assert kit.resume().data["problems"] == []
    assert kit.record["integration"]["commit"] == kit.record["plan"]["commit"] == kit.tip()


def test_a_freeze_before_the_starting_check_is_done_is_refused(tmp_path):
    kit = Kit(tmp_path, start={}, startingCheck={"done": False})
    write(kit.integration / "CONTEXT.md", "words\n")
    refused(kit, "start-checks-not-done", lambda: kit.commit("freeze", "CONTEXT.md"))


def test_am_113_a_refused_freeze_says_where_its_documents_belong(tmp_path):
    kit = Kit(tmp_path, start={})
    names = ("DESIGN.md", "PLAN.md", "INTENT.md")
    for name in names:
        write(kit.integration / name, "words\n")
    said = refused(kit, "never-committed", lambda: kit.commit("freeze", *names), "INTENT.md").message
    assert "leave them out" in said and "DESIGN.md, PLAN.md" in said and ".planning/specs/" in said  # everything in one answer
    (kit.integration / "INTENT.md").unlink()
    said = refused(kit, "not-in-kind", lambda: kit.commit("freeze", *names[:2]), "DESIGN.md").message
    assert ".planning/specs/" in said and "CONTEXT.md" in said


@pytest.mark.parametrize("name", ["a.txt", HANDOFF, "docs/guide.md", "AGENTS.md", "README.md", ".planning/STATE.md", "sub/CONTEXT.md"])
def test_a3_10_a_freeze_commit_takes_only_its_own_files(tmp_path, name):
    kit = Kit(tmp_path, start={}, files={"AGENTS.md": "the project's own\n"})
    write(kit.integration / "CONTEXT.md", "words\n")
    write(kit.integration / name, "changed\n")
    refused(kit, "not-in-kind", lambda: kit.commit("freeze", "CONTEXT.md", name), name)
    refused(kit, "not-in-kind", lambda: kit.commit("freeze", "CONTEXT.md"), name)


def test_a_freeze_commit_takes_every_file_of_its_list(tmp_path):
    kit = Kit(tmp_path, start={})
    names = [".planning/ROADMAP.md", ".planning/DECISIONS.md", ".planning/specs/x/LEDGER.md", "AGENTS.md", "CONTEXT.md", "contracts/api/index.py",
             "docs/adr/1.md", "kata.dependencies.json", "kata.freeze-approval.json"]
    for name in names:
        write(kit.integration / name, "x = 1\n")
    assert kit.commit("freeze", *names).data["files"] == sorted(names)


def test_a_freeze_commit_takes_package_seeds_only_into_a_new_project(tmp_path):
    seeds = ["pyproject.toml", "src/shop/__init__.py", "uv.lock"]
    kit = Kit(tmp_path, start={})
    for name in seeds:
        write(kit.integration / name, "\n")
    assert kit.commit("freeze", *seeds).data["files"] == seeds
    write(kit.integration / "pyproject.toml", "changed later\n")
    refused(kit, "not-in-kind", lambda: kit.commit("freeze", "pyproject.toml"), "pyproject.toml")
    kit = Kit(tmp_path / "existing", start={}, config={"mode": "essential", "target": {"kind": "existing"}})
    write(kit.integration / "pyproject.toml", "\n")
    refused(kit, "not-in-kind", lambda: kit.commit("freeze", "pyproject.toml"), "pyproject.toml")


def test_a_freeze_commit_may_add_the_kata_line_to_gitignore_and_nothing_else(tmp_path):
    kit = Kit(tmp_path, start={}, files={".gitignore": "/INTENT.md\n/kata.config\n"})
    write(kit.integration / ".gitignore", "/INTENT.md\n/kata.config\n*.log\n.kata/\n")
    refused(kit, "gitignore-line", lambda: kit.commit("freeze", ".gitignore"), ".gitignore")
    write(kit.integration / ".gitignore", "/kata.config\n.kata/\n")
    refused(kit, "gitignore-line", lambda: kit.commit("freeze", ".gitignore"), ".gitignore")
    write(kit.integration / ".gitignore", "/INTENT.md\n/kata.config\n.kata/\n")
    assert kit.commit("freeze", ".gitignore").exit == 0


def test_am_108_a_freeze_commit_says_when_the_kata_line_is_only_in_main(tmp_path):
    kit = Kit(tmp_path, start={}, files={".gitignore": "/INTENT.md\n/kata.config\n"})
    write(kit.integration / "CONTEXT.md", "one\n")
    assert kit.commit("freeze", "CONTEXT.md").notes == ()  # nothing was added to <main>
    write(kit.repo / ".gitignore", "/INTENT.md\n/kata.config\n.kata/\n")
    kit.do(lambda run: krun_fingerprint.accept_main(run, krun_fingerprint.compare_main(run).sha256))  # ``begin`` does it before it looks
    write(kit.integration / "CONTEXT.md", "two\n")
    [note] = kit.commit("freeze", "CONTEXT.md").notes
    assert "--from-main .gitignore" in note
    write(kit.integration / ".gitignore", "/INTENT.md\n/kata.config\n.kata/\n")
    assert kit.commit("freeze", ".gitignore").notes == ()


def test_a_later_freeze_does_not_change_a_contract_in_use(tmp_path):
    """Its changed surface would strand tasks without anybody being told. That is what a contract commit is for."""
    kit = Kit(tmp_path, start={}, files={"contracts/api/index.py": "def f(): ...\n"})
    write(kit.integration / "contracts" / "api" / "index.py", "def g(): ...\n")
    refused(kit, "contract-in-use", lambda: kit.commit("freeze", "contracts/api/index.py"), "contracts/api/index.py")
    kit.edit(lambda record: record["plan"].update(commit=None))
    assert kit.commit("freeze", "contracts/api/index.py").exit == 0


def test_a_closeout_commit_takes_every_file_of_its_list(tmp_path):
    kit = Kit(tmp_path)
    names = [HANDOFF, CLOSEOUT, f".planning/specs/{RUN_ID}/sprint-2-report.md", ".planning/specs/recurrence-hardening/PROPOSAL-x.md",
             "DEFERRED.md", ".planning/ASSUMPTIONS.md", f".planning/specs/{RUN_ID}/LESSONS-LEARNED.md", ".planning/specs/sample/DEFERRED.md",
             "validation-misses.jsonl", ".planning/recurrence-handled.jsonl"]
    for name in names:
        write(kit.integration / name, "text\n")
    plan = kit.record["plan"]
    done = kit.commit("closeout", *names)
    assert done.data["files"] == sorted(names) and done.data["kind"] == "closeout"
    assert kit.record["integration"]["commit"] == done.data["commit"] == kit.tip() and kit.record["plan"] == plan


@pytest.mark.parametrize("name", ["a.txt", "CONTEXT.md", ".planning/specs/other/CLOSEOUT.md", f".planning/specs/{RUN_ID}/sprint-x-report.md",
                                  ".planning/specs/recurrence-hardening/other.md", "sub/DEFERRED.md", "docs/adr/1.md"])
def test_a3_10_a_closeout_commit_takes_only_its_own_files(tmp_path, name):
    kit = Kit(tmp_path)
    write(kit.integration / HANDOFF, "next\n")
    write(kit.integration / name, "changed\n")
    refused(kit, "not-in-kind", lambda: kit.commit("closeout", HANDOFF, name), name)
    refused(kit, "not-in-kind", lambda: kit.commit("closeout", HANDOFF), name)


@pytest.mark.parametrize("kind", ["merge", "Freeze", "", None])
def test_a3_10_an_unknown_kind_is_refused(tmp_path, kind):
    kit = Kit(tmp_path)
    write(kit.integration / HANDOFF, "next\n")
    refused(kit, "unknown-kind", lambda: kit.commit(kind, HANDOFF))
    claude = Kit(tmp_path / "claude", host="claude")
    refused(claude, "unknown-kind", lambda: claude.register(kind, claude.tip()))


def test_a3_10_a_task_commit_is_not_made_with_commit(tmp_path):
    kit = Kit(tmp_path)
    write(kit.integration / HANDOFF, "next\n")
    refused(kit, "use-task-commit", lambda: kit.commit("task", HANDOFF))


def test_b_m8_a_closeout_file_with_a_private_path_or_a_session_is_refused_with_its_line(tmp_path):
    kit = Kit(tmp_path)
    private = {"home": kit.deps.home / "notes.txt", "main": kit.repo / "a.txt", "common": kit.repo / ".git" / "config",
               "set": Path(kc.__file__).resolve().parents[1] / "tools", "session": f"claude --resume {SESSION}"}
    for what, text in private.items():
        write(kit.integration / CLOSEOUT, f"# Report\n\nsee {text}\n")
        found = refused(kit, "private-content", lambda: kit.commit("closeout", CLOSEOUT), f"{CLOSEOUT}:3")
        assert str(text) not in found.message, what
    write(kit.integration / CLOSEOUT, "# Report\n\nsee a.txt and .planning/HANDOFF.md\n")
    refused(kit, "private-content", lambda: kit.commit("closeout", CLOSEOUT, message=f"Done in {kit.repo}"), "message:1")
    assert kit.commit("closeout", CLOSEOUT).exit == 0


def test_b_m8_every_session_of_the_run_and_other_spellings_count(tmp_path):
    kit = Kit(tmp_path)
    kit.edit(lambda record: record["tasks"]["T1"]["attempts"][-1].update(session="older-one"))
    for text in ("older-one", str(kit.repo).upper(), json.dumps(str(kit.repo)), str(kit.repo).replace("/", "\\\\")):
        write(kit.integration / CLOSEOUT, f"{text}\n")
        refused(kit, "private-content", lambda: kit.commit("closeout", CLOSEOUT), f"{CLOSEOUT}:1")
    (kit.integration / CLOSEOUT).write_bytes(str(kit.repo).encode("utf-16"))
    refused(kit, "not-text", lambda: kit.commit("closeout", CLOSEOUT), CLOSEOUT)


def test_b_m8_a_short_home_folder_is_no_part_of_a_name(tmp_path):
    """In a container the home folder is often /root or /app."""
    kit = Kit(tmp_path)
    kit.deps = kit.with_deps(home=Path("/app"))
    for line in ("see /app/notes.txt", "HOME=/app", "`/app`", "file:///app/x", "C:/app is not it, but /app is"):
        write(kit.integration / CLOSEOUT, f"{line}\n")
        refused(kit, "private-content", lambda: kit.commit("closeout", CLOSEOUT), f"{CLOSEOUT}:1")
    write(kit.integration / CLOSEOUT, "src/app/page.tsx, ./app/x, /application and /app-server\n")
    assert kit.commit("closeout", CLOSEOUT).exit == 0


def test_b_m8_a_longer_path_counts_wherever_it_stands(tmp_path):
    kit = Kit(tmp_path)
    write(kit.integration / CLOSEOUT, f"/System/Volumes/Data{kit.repo}/a.txt\n")
    refused(kit, "private-content", lambda: kit.commit("closeout", CLOSEOUT), f"{CLOSEOUT}:1")


LEDGER = ".planning/telemetry-ledger.md"


def test_the_telemetry_row_is_committed_only_after_the_operator_approved_it(tmp_path):
    kit = Kit(tmp_path, files={LEDGER: "# Ledger\n{\"a\": 1}\n"})
    row = {"run": RUN_ID, "v": 3}
    write(kit.integration / LEDGER, f"# Ledger\n{{\"a\": 1}}\n{json.dumps(row)}\n")
    refused(kit, "telemetry-not-approved", lambda: kit.commit("closeout", LEDGER), LEDGER)
    write(kit.repo / ".kata" / "row.json", json.dumps(row))
    kit.do(krun_record.op_save, Namespace(name="telemetry-row.json", **{"from": str(kit.repo / ".kata" / "row.json")}))
    for answer in ("no", "approve"):
        refused(kit, "telemetry-not-approved", lambda: kit.commit("closeout", LEDGER), LEDGER)
        number = kit.do(lambda run: krun_record.op_question(run, Namespace(
            scope="run", task=None, text=f"Add this row to {LEDGER}?", option=["approve", "leave it out"]))).data["question"]["id"]
        kit.do(krun_record.op_answer, Namespace(id=number, answer=answer))
    write(kit.integration / LEDGER, f"# Ledger\n{{\"a\": 2}}\n{json.dumps(row)}\n")
    refused(kit, "telemetry-not-approved", lambda: kit.commit("closeout", LEDGER), LEDGER)  # an older row was changed
    write(kit.integration / LEDGER, f"# Ledger\n{{\"a\": 1}}\n{json.dumps({**row, 'v': 4})}\n")
    refused(kit, "telemetry-not-approved", lambda: kit.commit("closeout", LEDGER), LEDGER)  # another row
    write(kit.integration / LEDGER, f"# Ledger\n{{\"a\": 1}}\n{json.dumps(row)}\n")
    assert kit.commit("closeout", LEDGER).exit == 0


@pytest.mark.parametrize("role", ["evaluator", "red-team"])
def test_nothing_is_committed_while_somebody_judges(tmp_path, role):
    kit = Kit(tmp_path)
    write(kit.path() / "a.txt", "better\n")
    number = kit.do(krun_fingerprint.take, role)
    write(kit.integration / HANDOFF, "next\n")
    refused(kit, "fingerprint-open", lambda: kit.task_commit("a.txt"), str(number))
    for kind in ("freeze", "contract", "closeout"):
        refused(kit, "fingerprint-open", lambda kind=kind: kit.commit(kind, HANDOFF), str(number))
    kit.do(krun_fingerprint.void, number)
    assert kit.task_commit("a.txt").exit == 0


# from <main>


def test_a_refused_commit_takes_its_copies_from_main_back(tmp_path):
    kit = Kit(tmp_path, files={"CONTEXT.md": "old\n"})
    write(kit.repo / ".planning" / "specs" / "x" / "DESIGN.md", "design\n")
    write(kit.repo / "CONTEXT.md", "new\n")
    write(kit.integration / "a.txt", "foreign\n")
    known_in_main(kit)
    refused(kit, "not-in-kind", lambda: kit.commit("freeze", from_main=("CONTEXT.md", ".planning/specs/x/DESIGN.md")), "a.txt")
    assert (kit.integration / "CONTEXT.md").read_text() == "old\n" and not (kit.integration / ".planning" / "specs" / "x").exists()


def test_a_copy_from_main_never_replaces_work_or_leaves_the_list(tmp_path):
    kit = Kit(tmp_path)
    write(kit.repo / "CONTEXT.md", "of main\n")
    known_in_main(kit)
    write(kit.integration / "CONTEXT.md", "written here\n")
    refused(kit, "would-overwrite", lambda: kit.commit("freeze", from_main=("CONTEXT.md",)), "CONTEXT.md")
    assert (kit.integration / "CONTEXT.md").read_text() == "written here\n"
    (kit.integration / "CONTEXT.md").unlink()
    refused(kit, "file-missing", lambda: kit.commit("freeze", from_main=("docs/adr/9.md",)), "docs/adr/9.md")
    refused(kit, "not-in-kind", lambda: kit.commit("freeze", from_main=("a.txt",)), "a.txt")
    for name in ("INTENT.md", "kata.config"):
        # The list is judged before anything is read or copied, so the missing file is not even noticed.
        refused(kit, "never-committed", lambda name=name: kit.commit("freeze", from_main=("docs/adr/9.md", name)), name)
        assert not (kit.integration / name).exists()
    (kit.repo / "docs" / "adr").mkdir(parents=True)
    (kit.repo / "docs" / "adr" / "2.md").symlink_to("/etc/hosts")
    known_in_main(kit)
    refused(kit, "link-in-path", lambda: kit.commit("freeze", from_main=("docs/adr/2.md",)))
    assert kit.commit("freeze", from_main=("CONTEXT.md",)).data["files"] == ["CONTEXT.md"]


# shared steps


def test_the_steps_before_a_commit_hold_in_the_integration_worktree_too(tmp_path):
    kit = Kit(tmp_path, hooks={"pre-commit": "true"})
    write(kit.integration / HANDOFF, "next\n")
    write(kit.integration / "DEFERRED.md", "later\n")
    refused(kit, "unlisted-file", lambda: kit.commit("closeout", HANDOFF), "DEFERRED.md")
    refused(kit, "nothing-staged", lambda: kit.commit("closeout", HANDOFF, "DEFERRED.md", "ASSUMPTIONS.md"), "ASSUMPTIONS.md")
    plain_git(kit.integration, "update-index", "--add", "--cacheinfo", f"160000,{kit.tip()},docs/sub")
    refused(kit, "new-submodule", lambda: kit.commit("closeout", HANDOFF, "DEFERRED.md"), "docs/sub")
    plain_git(kit.integration, "read-tree", "HEAD")
    (kit.integration / "x" / ".git").mkdir(parents=True)
    refused(kit, "nested-repository", lambda: kit.commit("closeout", HANDOFF, "DEFERRED.md"), "x/.git")
    shutil.rmtree(kit.integration / "x")
    outside = kit.top / "outside"
    outside.mkdir()
    (kit.integration / ".kata").symlink_to(outside)
    refused(kit, "link-in-path", lambda: kit.commit("closeout", HANDOFF, "DEFERRED.md"), ".kata")
    (kit.integration / ".kata").unlink()
    hook = kit.repo / ".git" / "hooks" / "pre-commit"
    hook.write_text(hook.read_text() + "true\n")
    refused(kit, "hooks-changed", lambda: kit.commit("closeout", HANDOFF, "DEFERRED.md"), str(hook))
    hook.write_text(hook.read_text().removesuffix("true\n"))
    assert kit.commit("closeout", HANDOFF, "DEFERRED.md").exit == 0


def test_an_ignored_document_is_listed_or_refused(tmp_path):
    kit = Kit(tmp_path, files={".gitignore": ".kata/\n/INTENT.md\n/kata.config\n.planning/HANDOFF.md\n.planning/specs/2*/\n"})
    write(kit.integration / HANDOFF, "next\n")
    write(kit.integration / CLOSEOUT, "done\n")
    refused(kit, "ignored-file", lambda: kit.commit("closeout", HANDOFF), CLOSEOUT)
    assert kit.commit("closeout", HANDOFF, CLOSEOUT).data["files"] == [HANDOFF, CLOSEOUT]


def test_a_moved_integration_branch_is_refused(tmp_path):
    kit = Kit(tmp_path)
    old = kit.tip()
    plain_git(kit.integration, "commit", "-q", "--allow-empty", "-m", "by hand")
    write(kit.integration / HANDOFF, "next\n")
    refused(kit, "integration-moved", lambda: kit.commit("closeout", HANDOFF), old, kit.tip())


def test_an_edit_in_main_stops_one_commit_of_the_conductor(tmp_path):
    kit = Kit(tmp_path)
    write(kit.integration / HANDOFF, "next\n")
    write(kit.repo / "b.txt", "an edit\n")
    refused(kit, "main-changed", lambda: kit.commit("closeout", HANDOFF), "b.txt", error=Question)
    kit = Kit(tmp_path / "unattended", attended=False)
    write(kit.integration / HANDOFF, "next\n")
    write(kit.repo / "b.txt", "an edit\n")
    assert "accept-main-change" not in refused(kit, "main-changed", lambda: kit.commit("closeout", HANDOFF), "b.txt").message
    assert kit.commit("closeout", HANDOFF).exit == 0 and kit.record["questions"] == []


@pytest.mark.parametrize(("kind", "attended", "error"), [("freeze", True, Question), ("freeze", False, Question), ("closeout", True, Question),
                                                         ("closeout", False, Refusal)])
def test_a_failing_hook_stops_a_commit_of_the_conductor(tmp_path, kind, attended, error):
    kit = Kit(tmp_path, attended=attended, hooks={"commit-msg": "echo wrong words; exit 1"})
    name = "CONTEXT.md" if kind == "freeze" else HANDOFF
    write(kit.integration / name, "text\n")
    before = kit.record
    found = refused(kit, "hook-not-passed", lambda: kit.commit(kind, name), "commit-msg", error=error)
    assert "wrong words" in str(found) and {**kit.record, "sandbox": None} == before  # only the proof of the sandbox is new
    assert (kit.integration / name).exists() and plain_git(kit.integration, "diff", "--cached", "--name-only") == ""


def test_a3_7_a_hook_that_a_merged_task_owned_does_not_stop_the_conductor(tmp_path):
    kit = Kit(tmp_path, tasks={"T1": ["githooks/pre-commit"], "T2": ["b.txt"]}, files={"githooks/pre-commit": "#!/bin/sh\nexit 0\n"},
              hooks_path="githooks")
    waive(kit, "run")  # whether it runs does not matter here
    write(kit.path() / "githooks" / "pre-commit", "#!/bin/sh\nexit 0 # new\n")
    kit.task_commit("githooks/pre-commit")
    kit.do(krun_worktree.op_integrate, Namespace(task="T1", also_remove_finished=False))
    write(kit.integration / HANDOFF, "next\n")
    assert kit.commit("closeout", HANDOFF).exit == 0
    write(kit.integration / "githooks" / "pre-commit", "#!/bin/sh\nexit 0 # newer\n")
    write(kit.integration / HANDOFF, "more\n")
    refused(kit, "hooks-changed", lambda: kit.commit("closeout", HANDOFF), "githooks/pre-commit")


# contract commits

OLD_API, NEW_API = "def price(item: str) -> int: ...\n", "def price(item: str, tax: bool) -> int: ...\n"
API = "contracts/api/index.py"


def pin(folder: Path, text: str) -> str:
    write(folder / "index.py", text)
    return surface_hash(folder)


def contract_tasks(tmp_path: Path, text: str = OLD_API) -> dict:
    """T1 and T2 build on the contract api, T3 on nothing, and T4 on another contract."""
    edge, other = f"api@{pin(tmp_path / 'pin', text)}", f"web@{'0' * 16}"
    return {"T1": {**T1, "builds_against": [edge]}, "T2": {"ownership": ["b.txt"], "builds_against": [edge]}, "T3": ["c.txt"],
            "T4": {"ownership": ["d.txt"], "builds_against": [other]}}


def contract_kit(tmp_path: Path, **more) -> tuple[Kit, str]:
    """A run in which the contract has changed in the integration worktree, and the message that says so."""
    kit = Kit(tmp_path / "run", tasks=contract_tasks(tmp_path), files={API: OLD_API}, **{"start": {"T1": None, "T3": None}, **more})
    write(kit.integration / API, NEW_API)
    write(kit.integration / PLAN_PATH, plan_text(contract_tasks(tmp_path, NEW_API)))
    return kit, f"New price\n\nKata-Supersede: api@{pin(tmp_path / 'pin', NEW_API)}\nKata-Invalidated: T1\nKata-Invalidated: T2"


def test_a_contract_commit_resets_the_tasks_that_build_on_it(tmp_path):
    kit, message = contract_kit(tmp_path)
    before = kit.record
    done = kit.commit("contract", API, PLAN_PATH, message=message)
    after = kit.record
    assert (kit.state("T1"), kit.state("T2"), kit.state("T3")) == ("not-started", "not-started", "unverified") and "T2" not in after["tasks"]
    assert after["tasks"]["T1"]["attempts"] == before["tasks"]["T1"]["attempts"]
    assert after["plan"] == {**before["plan"], "commit": done.data["commit"]} and after["integration"]["commit"] == done.data["commit"]
    assert done.data["invalidated"] == ["T1", "T2"]
    surface = pin(tmp_path / "pin", NEW_API)
    assert message_of(kit, done.data["commit"]) == (f"New price\n\nKata-Run: {RUN_ID}\nKata-Kind: contract\nKata-Supersede: api@{surface}\n"
                                                    "Kata-Invalidated: T1\nKata-Invalidated: T2\n")


@pytest.mark.parametrize(("old", "new", "code"), [
    ("Kata-Invalidated: T2", "", "wrong-invalidated"), ("\nKata-Invalidated: T1\nKata-Invalidated: T2", "", "wrong-invalidated"),
    ("Invalidated: T2", "Invalidated: T3", "wrong-invalidated"), ("Invalidated: T2", "Invalidated: T1", "wrong-invalidated"),
    ("Kata-Supersede", "Kata-Other", "wrong-trailer"), ("Supersede: api@", "Supersede: web@", "not-in-kind"),
    ("[0-9a-f]{64}", "f" * 64, "wrong-surface"), ("[0-9a-f]{64}", "f" * 7, "bad-trailer"), ("Supersede: api@", "Supersede: api", "bad-trailer"),
])
def test_a3_11_a_contract_commit_with_other_trailers_is_refused(tmp_path, old, new, code):
    kit, message = contract_kit(tmp_path)
    before = kit.record
    wrong = re.sub(old, new, message)
    assert wrong != message
    refused(kit, code, lambda: kit.commit("contract", API, PLAN_PATH, message=wrong))
    assert kit.record == before


def test_a3_11_a_contract_commit_without_its_trailers_is_refused(tmp_path):
    kit, message = contract_kit(tmp_path)
    refused(kit, "missing-trailer", lambda: kit.commit("contract", API, PLAN_PATH, message="New price"), "Kata-Supersede")
    twice = message.replace("\n\n", "\n\nKata-Supersede: web@12345678\n")
    refused(kit, "bad-trailer", lambda: kit.commit("contract", API, PLAN_PATH, message=twice))


def test_a_contract_commit_changes_nothing_but_the_contract_and_its_pin(tmp_path):
    kit, message = contract_kit(tmp_path)
    write(kit.integration / PLAN_PATH, plan_text(contract_tasks(tmp_path, NEW_API)).replace("c.txt", "e.txt"))
    refused(kit, "other-plan", lambda: kit.commit("contract", API, PLAN_PATH, message=message))
    plain_git(kit.integration, "checkout", PLAN_PATH)
    refused(kit, "stale-pin", lambda: kit.commit("contract", API, message=message), "T1", "T2")
    write(kit.integration / PLAN_PATH, plan_text(contract_tasks(tmp_path, NEW_API)))
    plain_git(kit.integration, "checkout", API)
    refused(kit, "contract-unchanged", lambda: kit.commit("contract", PLAN_PATH, message=message), "api")
    write(kit.integration / API, NEW_API)
    write(kit.integration / "contracts" / "web" / "index.py", OLD_API)
    refused(kit, "not-in-kind", lambda: kit.commit("contract", API, PLAN_PATH, "contracts/web/index.py", message=message), "contracts/web/index.py")


def test_a_contract_that_cannot_be_read_is_refused(tmp_path):
    kit, message = contract_kit(tmp_path)
    write(kit.integration / API, "def price(:\n")
    refused(kit, "contract-unreadable", lambda: kit.commit("contract", API, PLAN_PATH, message=message), "api")
    assert [path.name for path in kit.dir.iterdir() if "contract" in path.name] == []


def test_a_contract_commit_waits_for_the_workers_that_it_strands(tmp_path):
    kit, message = contract_kit(tmp_path)
    kit.edit(lambda record: record["tasks"]["T1"].update(state="running"))
    kit.edit(lambda record: record["tasks"]["T1"]["attempts"][-1].update(stop="none"))
    before = kit.record
    refused(kit, "bad-move", lambda: kit.commit("contract", API, PLAN_PATH, message=message), "T1")
    assert kit.record == before
    kit.edit(lambda record: record["tasks"]["T1"]["attempts"][-1].update(stop="confirmed"))
    assert kit.commit("contract", API, PLAN_PATH, message=message).exit == 0


# --------------------------------------------------------------------------- #
# Commits that Claude Code makes with ordinary Git
# --------------------------------------------------------------------------- #


def by_hand(kit: Kit, folder: Path, kind: str, message: str = "text", **trailers: str) -> str:
    """An ordinary commit of everything, with its trailers written by hand."""
    lines = [f"Kata-Run: {RUN_ID}", f"Kata-Kind: {kind}", *(f"Kata-{name}: {value}" for name, value in trailers.items())]
    plain_git(folder, "add", "-A")
    plain_git(folder, "commit", "-q", "-m", f"{message}\n\n" + "\n".join(lines))
    return plain_git(folder, "rev-parse", "HEAD")


def claude(tmp_path: Path, **more) -> Kit:
    return Kit(tmp_path, host="claude", builds=False, **more)


def test_c_b1_a_freeze_is_registered(tmp_path):
    kit = claude(tmp_path, start={})
    after_start_checks(kit, NEW_PLAN)
    write(kit.integration / PLAN_PATH, NEW_PLAN)
    commit = by_hand(kit, kit.integration, "freeze")
    done = kit.register("freeze", commit)
    assert kit.record["plan"]["commit"] == kit.record["integration"]["commit"] == commit == done.data["commit"]
    assert done.data["files"] == [PLAN_PATH] and done.data["kind"] == "freeze"


def test_c_b1_a_contract_is_registered_and_resets_its_tasks(tmp_path):
    kit, message = contract_kit(tmp_path, host="claude", builds=False)
    commit = by_hand(kit, kit.integration, "contract", **{"Supersede": f"api@{pin(tmp_path / 'pin', NEW_API)}", "Invalidated": "T1\nKata-Invalidated: T2"})
    done = kit.register("contract", commit)
    assert (kit.state("T1"), kit.state("T3"), done.data["invalidated"]) == ("not-started", "unverified", ["T1", "T2"])
    assert kit.record["plan"]["commit"] == kit.record["integration"]["commit"] == commit


def test_c_b1_a_closeout_is_registered(tmp_path):
    kit = claude(tmp_path)
    plan = kit.record["plan"]
    write(kit.integration / HANDOFF, "next\n")
    commit = by_hand(kit, kit.integration, "closeout")
    kit.register("closeout", commit)
    assert kit.record["integration"]["commit"] == commit and kit.record["plan"] == plan


def test_c_b1_a_task_commit_is_registered_after_its_check(tmp_path):
    kit = claude(tmp_path)
    write(kit.path() / "a.txt", "one\n")
    plain_git(kit.path(), "commit", "-q", "-am", "checkpoint")
    write(kit.path() / "new.txt", "two\n")
    plain_git(kit.path(), "add", "-A")
    plain_git(kit.path(), "commit", "-q", "-m", "done\n\nKata-Task: T1")  # as workers write it today
    commit, integration = plain_git(kit.path(), "rev-parse", "HEAD"), kit.record["integration"]
    refused(kit, "not-checked", lambda: kit.register("task", commit, "T1"), "T1")
    kit.record_check()
    done = kit.register("task", commit, "T1")
    assert (kit.state(), kit.attempt()["tip"], done.data["state"], done.data["files"]) == ("committed", commit, "committed", ["a.txt", "new.txt"])
    assert kit.record["integration"] == integration


def test_c_b1_a_refused_registration_leaves_the_record_as_it_was(tmp_path):
    kit = claude(tmp_path)
    before, start = kit.record, kit.tip()

    def one(code: str, kind: str, files: Mapping[str, str], *items: str, **trailers: str) -> None:
        for name, text in files.items():
            write(kit.integration / name, text)
        commit = by_hand(kit, kit.integration, kind, **trailers)
        refused(kit, code, lambda: kit.register(kind, commit), *items)
        assert kit.record == before
        plain_git(kit.integration, "reset", "-q", "--hard", start)

    one("other-plan", "freeze", {PLAN_PATH: NEW_PLAN}, PLAN_PATH)
    one("not-in-kind", "closeout", {HANDOFF: "next\n", "a.txt": "x\n"}, "a.txt")
    one("private-content", "closeout", {CLOSEOUT: f"first\nsee {kit.deps.home}/x\n"}, f"{CLOSEOUT}:2")
    one("mixed-kinds", "closeout", {HANDOFF: "next\n"}, "Kata-Supersede", Supersede="api@12345678")
    write(kit.integration / HANDOFF, "next\n")
    plain_git(kit.integration, "add", "-A")
    plain_git(kit.integration, "commit", "-q", "-m", "no trailers")
    refused(kit, "missing-trailer", lambda: kit.register("closeout", kit.tip()), "Kata-Run")
    write(kit.integration / HANDOFF, "more\n")
    second = by_hand(kit, kit.integration, "closeout")
    refused(kit, "wrong-parent", lambda: kit.register("closeout", second), start)
    first = plain_git(kit.repo, "rev-parse", f"{second}^")
    refused(kit, "not-the-tip", lambda: kit.register("closeout", first), first, second)
    refused(kit, "bad-commit", lambda: kit.register("closeout", INTEGRATION))
    assert kit.record == before


def test_c_b1_a_refused_task_registration_leaves_the_record_as_it_was(tmp_path):
    kit = claude(tmp_path)
    base = kit.attempt()["base"]
    write(kit.path() / "a.txt", "one\n")
    plain_git(kit.path(), "commit", "-q", "-am", "work")
    kit.record_check()
    before, tip = kit.record, kit.tip(kit.attempt()["branch"])
    refused(kit, "not-the-tip", lambda: kit.register("task", base, "T1"))
    with pytest.raises(BadMove):
        kit.register("task", tip, "T2")
    refused(kit, "bad-arguments", lambda: kit.register("task", tip))
    write(kit.path() / "a.txt", "two\n")
    plain_git(kit.path(), "commit", "-q", "-am", "later")
    refused(kit, "changed-since-check", lambda: kit.register("task", kit.tip(kit.attempt()["branch"]), "T1"), "a.txt")
    plain_git(kit.path(), "commit", "-q", "--allow-empty", "-m", "x\n\nKata-Kind: closeout")
    refused(kit, "wrong-trailer", lambda: kit.register("task", kit.tip(kit.attempt()["branch"]), "T1"), "Kata-Kind")
    write(kit.path() / "b.txt", "foreign\n")
    plain_git(kit.path(), "commit", "-q", "-am", "foreign")
    refused(kit, "foreign-file", lambda: kit.register("task", kit.tip(kit.attempt()["branch"]), "T1"), "b.txt")
    plain_git(kit.path(), "checkout", "-q", "--orphan", "other")
    plain_git(kit.path(), "commit", "-q", "-m", "no history")
    plain_git(kit.path(), "branch", "-q", "-M", kit.attempt()["branch"])
    refused(kit, "not-a-descendant", lambda: kit.register("task", kit.tip(kit.attempt()["branch"]), "T1"))
    assert kit.record == before


def test_c_b1_a_task_without_a_commit_is_not_registered(tmp_path):
    kit = claude(tmp_path)
    kit.record_check()
    refused(kit, "nothing-committed", lambda: kit.register("task", kit.attempt()["base"], "T1"))


def test_c_b1_a_submodule_is_not_registered(tmp_path):
    kit = claude(tmp_path)
    plain_git(kit.path(), "update-index", "--add", "--cacheinfo", f"160000,{kit.tip()},src/sub")
    plain_git(kit.path(), "commit", "-q", "-m", "work")
    refused(kit, "new-submodule", lambda: kit.register("task", kit.tip(kit.attempt()["branch"]), "T1"), "src/sub")
    plain_git(kit.integration, "update-index", "--add", "--cacheinfo", f"160000,{kit.tip()},docs/adr/sub")
    plain_git(kit.integration, "commit", "-q", "-m", f"x\n\nKata-Run: {RUN_ID}\nKata-Kind: freeze")
    refused(kit, "new-submodule", lambda: kit.register("freeze", kit.tip()), "docs/adr/sub")


def test_nothing_but_a_task_is_registered_while_somebody_judges(tmp_path):
    kit = claude(tmp_path)
    kit.do(krun_fingerprint.take, "evaluator")
    write(kit.integration / HANDOFF, "next\n")
    commit = by_hand(kit, kit.integration, "closeout")
    refused(kit, "fingerprint-open", lambda: kit.register("closeout", commit), "1")


# the host table of L32


def test_host_table_codex(tmp_path):
    kit = Kit(tmp_path)
    write(kit.path() / "a.txt", "better\n")
    for kind in ("task", "freeze", "contract", "closeout"):
        refused(kit, "use-krun-commits", lambda kind=kind: kit.register(kind, kit.tip(), "T1" if kind == "task" else None))
    with pytest.raises(Refusal) as caught:
        kit.record_check()
    assert caught.value.code == "use-krun-checks"
    assert kit.task_commit("a.txt").exit == 0


def test_host_table_claude_only(tmp_path):
    kit = claude(tmp_path)
    write(kit.path() / "a.txt", "better\n")
    write(kit.integration / HANDOFF, "next\n")
    for act in (lambda: kit.task_commit("a.txt"), lambda: kit.commit("closeout", HANDOFF), lambda: kit.commit("task", "a.txt")):
        assert "record-commit" in refused(kit, "use-record-commit", act).message


def test_host_table_claude_with_codex_workers(tmp_path):
    kit = Kit(tmp_path, host="claude", builds=True, start={"T1": "codex-exec", "T2": "claude-native"})
    write(kit.path("T1") / "a.txt", "better\n")
    refused(kit, "not-checked", lambda: kit.task_commit("a.txt"), "T1")
    refused(kit, "use-task-commit", lambda: kit.register("task", kit.attempt("T1")["base"], "T1"), "T1")
    kit.record_check("T1")
    assert kit.task_commit("a.txt").data["result"] == kit.attempt("T1")["result"] == 1 and kit.state("T1") == "committed"

    write(kit.path("T2") / "b.txt", "better\n")
    refused(kit, "use-record-commit", lambda: kit.task_commit("b.txt", task="T2"), "T2")
    plain_git(kit.path("T2"), "commit", "-q", "-am", "work")
    kit.record_check("T2")
    assert kit.register("task", kit.tip(kit.attempt("T2")["branch"]), "T2").data["state"] == "committed"

    write(kit.integration / HANDOFF, "next\n")
    for kind in ("freeze", "contract", "closeout"):
        refused(kit, "use-krun-commits", lambda kind=kind: kit.register(kind, kit.tip()))
    assert kit.commit("closeout", HANDOFF).exit == 0


def test_a_closeout_with_codex_workers_runs_the_hooks_confined(tmp_path):
    """An ordinary commit would run the live hook, which a worker may have changed, outside the sandbox (D38)."""
    kit = Kit(tmp_path, host="claude", builds=True, start={}, hooks={"pre-commit": "true"})
    write(kit.integration / HANDOFF, "next\n")
    seen = []
    kit.watch = seen.append
    kit.commit("closeout", HANDOFF)
    [argv] = seen
    assert "sandbox" in argv and "pre-commit" in argv and f"core.hooksPath={kit.dir / 'hooks'}" in argv
    assert [result["hook"] for result in kit.results] == ["pre-commit"] and len([call for call in codex_calls(kit.fake) if "pre-commit" in call]) == 1


def test_a_registered_check_covers_the_files_as_they_were(tmp_path):
    kit = Kit(tmp_path, host="claude", builds=True, start={"T1": "codex-exec"}, hooks={"pre-commit": "echo formatted > a.txt"})
    write(kit.path() / "a.txt", "one\n")
    kit.record_check()
    write(kit.path() / "a.txt", "two\n")
    refused(kit, "changed-since-check", lambda: kit.task_commit("a.txt"), "a.txt")
    write(kit.path() / "a.txt", "one\n")
    refused(kit, "changed-since-check", lambda: kit.task_commit("a.txt"), "a.txt")  # the hook changed it, and Kata cannot check it again
    assert (kit.state(), kit.attempt()["result"]) == ("unverified", 1)
    kit.record_check()
    assert plain_git(kit.repo, "show", f"{kit.task_commit('a.txt').data['commit']}:a.txt") == "formatted"


def test_a_registered_check_covers_an_ignored_file_only_when_it_was_staged(tmp_path):
    kit = Kit(tmp_path, host="claude", builds=True, start={"T1": "codex-exec"})
    write(kit.path() / "src" / "x.local", "1\n")
    kit.record_check()
    refused(kit, "changed-since-check", lambda: kit.task_commit("src/x.local"), "src/x.local")
    plain_git(kit.path(), "add", "-f", "src/x.local")
    kit.record_check()
    assert kit.task_commit("src/x.local").exit == 0


# --------------------------------------------------------------------------- #
# Interruptions, with the real ``resume``
# --------------------------------------------------------------------------- #


def fired(kit: Kit, act: Callable[[Kit, krun_env.Deps], object], stop_after: int | None = None) -> list[str]:
    """The fault points that ``act`` passes. With ``stop_after`` its process ends at that one, counted from 0."""
    points: list[str] = []

    def fault(point: str) -> None:
        points.append(point)
        if stop_after is not None and len(points) > stop_after:
            raise Stop
    if stop_after is None:
        act(kit, kit.with_deps(fault=fault))
    else:
        with pytest.raises(Stop):
            act(kit, kit.with_deps(fault=fault))
    return points


def new_commits(kit: Kit, branch: str, base: str) -> int:
    return int(plain_git(kit.repo, "rev-list", "--count", f"{base}..refs/heads/{branch}"))


def test_a_killed_task_commit_is_neither_lost_nor_made_twice(tmp_path):
    def ready(name: str) -> Kit:
        kit = Kit(tmp_path / name, hooks={"commit-msg": "true"})
        write(kit.path() / "a.txt", "better\n")
        write(kit.path() / "src" / "x.local", "ignored, and listed\n")
        (kit.path() / "lib" / "Name.txt").rename(kit.path() / "lib" / "name.txt")
        return kit
    files = ("a.txt", "src/x.local", "lib/Name.txt", "lib/name.txt")
    points = fired(ready("whole"), lambda kit, deps: kit.task_commit(*files, deps=deps))
    assert points.count("commit-made") == 1 and points[-1] == "record-saved" and "check-recorded" in points
    made = points.index("commit-made")
    for step in range(len(points)):
        kit = ready(str(step))
        fired(kit, lambda kit, deps: kit.task_commit(*files, deps=deps), step)
        base, branch = kit.attempt()["base"], kit.attempt()["branch"]
        assert new_commits(kit, branch, base) == int(step >= made), points[step]
        done = kit.resume()
        assert done.data["problems"] == [] and (done.data["commit"] is not None) == (step == made), points[step]
        if step < made:
            assert kit.state() in ("unverified", "verified-uncommitted")
            kit.task_commit(*files)
        assert kit.state() == "committed" and new_commits(kit, branch, base) == 1
        assert kit.attempt()["tip"] == kit.tip(branch) and changed_by(kit, kit.tip(branch)) == sorted(files)
        assert plain_git(kit.repo, "show", f"{branch}:a.txt") == "better" and plain_git(kit.path(), "status", "--porcelain") == ""


def test_a_killed_commit_with_a_registered_check_is_taken_over_too(tmp_path):
    kit = Kit(tmp_path, host="claude", builds=True, start={"T1": "codex-exec"})
    write(kit.path() / "a.txt", "better\n")
    kit.record_check()
    other = Kit(tmp_path / "whole", host="claude", builds=True, start={"T1": "codex-exec"})
    write(other.path() / "a.txt", "better\n")
    other.record_check()
    act = lambda kit, deps: kit.task_commit("a.txt", deps=deps)  # noqa: E731
    fired(kit, act, fired(other, act).index("commit-made"))
    assert kit.state() == "verified-uncommitted" and kit.resume().data["commit"] == kit.attempt()["tip"] and kit.state() == "committed"


def test_a_killed_freeze_commit_is_neither_lost_nor_made_twice(tmp_path):
    def ready(name: str) -> Kit:
        kit = Kit(tmp_path / name, start={}, hooks={"commit-msg": "true"})
        after_start_checks(kit, NEW_PLAN)
        return kit
    points = fired(ready("whole"), lambda kit, deps: kit.commit("freeze", from_main=(PLAN_PATH,), deps=deps))
    made = points.index("commit-made")
    for step in range(len(points)):
        kit = ready(str(step))
        base = kit.tip()
        fired(kit, lambda kit, deps: kit.commit("freeze", from_main=(PLAN_PATH,), deps=deps), step)
        assert kit.resume().data["problems"] == []
        if step < made:
            assert kit.tip() == base and kit.record["plan"]["commit"] is None
            kit.commit("freeze", from_main=(PLAN_PATH,))
        assert new_commits(kit, INTEGRATION, base) == 1 and kit.record["plan"]["commit"] == kit.record["integration"]["commit"] == kit.tip()


def test_a_killed_contract_commit_leaves_the_same_record(tmp_path):
    act = lambda message: lambda kit, deps: kit.commit("contract", API, PLAN_PATH, message=message, deps=deps)  # noqa: E731
    whole, message = contract_kit(tmp_path / "whole")
    points = fired(whole, act(message))
    made = points.index("commit-made")

    def told(kit: Kit) -> str:
        return json.dumps({name: kit.record[name] for name in ("tasks", "plan", "integration")}).replace(kit.tip(), "TIP").replace(str(kit.top), "TOP")
    for step in range(len(points)):
        kit, message = contract_kit(tmp_path / str(step))
        base = kit.tip()
        fired(kit, act(message), step)
        assert kit.resume().data["problems"] == []
        if step < made:
            assert kit.tip() == base and kit.state("T1") == "unverified"
            act(message)(kit, None)
        assert new_commits(kit, INTEGRATION, base) == 1
        assert told(kit).replace(base, "BASE") == told(whole).replace(plain_git(whole.repo, "rev-parse", f"{whole.tip()}^"), "BASE"), points[step]


def test_a_killed_closeout_commit_is_made_once_and_listed_once_as_waived(tmp_path):
    def ready(name: str) -> Kit:
        kit = Kit(tmp_path / name, start={}, hooks={"pre-commit": "exit 1"})
        waive(kit, "run")
        write(kit.integration / HANDOFF, "next\n")
        return kit
    points = fired(ready("whole"), lambda kit, deps: kit.commit("closeout", HANDOFF, deps=deps))
    made = points.index("commit-made")
    for step in range(len(points)):
        kit = ready(str(step))
        base, plan = kit.tip(), kit.record["plan"]
        fired(kit, lambda kit, deps: kit.commit("closeout", HANDOFF, deps=deps), step)
        assert kit.resume().data["problems"] == []
        if step < made:
            assert kit.tip() == base
            kit.commit("closeout", HANDOFF)
        assert new_commits(kit, INTEGRATION, base) == 1 and kit.record["integration"]["commit"] == kit.tip() and kit.record["plan"] == plan
        assert kit.record["choices"][0]["commits"] == [kit.tip()], points[step]


def test_a3_17_a_commit_that_was_announced_and_never_made_is_dropped(tmp_path):
    kit = Kit(tmp_path, hooks={"pre-commit": "exit 1"})
    waive(kit, "run")
    write(kit.path() / "a.txt", "better\n")
    act = lambda kit, deps: kit.task_commit("a.txt", deps=deps)  # noqa: E731
    other = Kit(tmp_path / "other", hooks={"pre-commit": "exit 1"})
    waive(other, "run")
    write(other.path() / "a.txt", "better\n")
    fired(kit, act, fired(other, act).index("commit-made") - 1)
    assert len(kit.record["choices"][0]["commits"]) == 1 and kit.state() == "verified-uncommitted"
    write(kit.path() / "a.txt", "best\n")  # the same commit made twice within one second has the same id
    assert kit.record["choices"][0]["commits"] != [kit.task_commit("a.txt").data["commit"]] == kit.record["choices"][0]["commits"]


def test_after_a_refusal_the_same_commit_made_by_hand_is_not_taken_over(tmp_path):
    kit = Kit(tmp_path, hooks={"pre-commit": "exit 1"})
    write(kit.integration / HANDOFF, "next\n")
    refused(kit, "hook-not-passed", lambda: kit.commit("closeout", HANDOFF), error=Question)
    old = kit.record["integration"]["commit"]
    plain_git(kit.integration, "add", "-A")
    plain_git(kit.integration, "commit", "-q", "--no-verify", "-m", f"text\n\nKata-Run: {RUN_ID}\nKata-Kind: closeout")
    assert len(kit.resume().data["problems"]) == 1 and kit.record["integration"]["commit"] == old


def test_no_operation_can_publish_or_rewrite_history():
    """Every Git command of the module. ``update-ref`` moves one branch of the run, and only from the recorded commit."""
    source = Path(kc.__file__).read_text(encoding="utf-8")
    commands = set(re.findall(r"\bgit\((?:run\.repo, |self\.run\.repo, )?\"([a-z-]+)\"", source))
    assert commands == {"ls-files", "read-tree", "update-index", "write-tree", "add", "diff-index", "diff-tree", "commit-tree", "config", "update-ref",
                        "for-each-ref", "cat-file"}
    assert source.count('"update-ref"') == 1 and "work.parent, check=False" in source


def test_am_103_on_windows_a_file_can_be_named_with_backslashes():
    given = ["src\\a.py", "b.py"]
    on = lambda name: SimpleNamespace(deps=SimpleNamespace(os_name=name))  # noqa: E731
    assert kc._slashes(on("nt"), given) == ["src/a.py", "b.py"] and kc._slashes(on("posix"), given) == given
    assert kc._slashes(on("nt"), None) == []
