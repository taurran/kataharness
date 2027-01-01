"""Tests for krun_worktree (plan task T11): real Git in ``tmp_path``, every operation through ``open_run``.

The process check is asked a made-up list, except where a test starts a real program.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from argparse import Namespace
from collections.abc import Callable, Mapping
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace
from unittest import mock

import pytest
from krun_runkit import PLAN_PATH, RUN_ID, SESSION, make_run, plan_text
from krun_testkit import copy_run, make_deps, moved, plain_git, put_text

import krun_env
import krun_fingerprint
import krun_process
import krun_record
import krun_worktree as kw
from contract_edges import surface_hash
from krun_env import Refusal
from krun_record import BadMove, Run, open_run

posix = pytest.mark.skipif(os.name == "nt", reason="Windows unverified")
real = pytest.mark.skipif(not krun_process.can_inspect(), reason="Windows unverified")
LIST_PROCESSES = krun_process.list_processes

FOUR = {"T1": ["a.txt"], "T2": ["b.txt"], "T3": ["c.txt"], "T4": ["d.txt"], "T5": {"ownership": ["e.txt"], "depends_on": ["T1"]}}


class Stop(BaseException):
    """The process ends here."""


def refused(code: str, *items: str):
    return pytest.raises(Refusal, check=lambda refusal: refusal.code == code and refusal.exit == 2
                         and (not items or set(items) <= set(refusal.items)))


@pytest.fixture(autouse=True)
def nothing_runs(monkeypatch) -> None:
    """The list of programs holds only this test. So an unrelated program of the machine changes no answer."""
    me = krun_process.Entry(os.getpid(), 1, krun_process.datetime.now(krun_process.UTC), "python", "/")
    monkeypatch.setattr(krun_process, "can_inspect", lambda: True)
    monkeypatch.setattr(krun_process, "list_processes", lambda: [me])


_ready: dict[str, Path] = {}  # a prepared run by its arguments. Each test works in its own copy.


@pytest.fixture(scope="module", autouse=True)
def ready_folder(tmp_path_factory):
    """Where the prepared runs lie. Making one takes dozens of Git processes, copying one takes none."""
    _ready[""] = tmp_path_factory.mktemp("ready")
    yield
    _ready.clear()


class Kit:
    """One run, and what a conductor does with it. ``landed`` names tasks that are already merged and checked."""

    def __init__(self, tmp_path: Path, tasks: Mapping = FOUR, host: str = "codex", *, integration: bool = True,
                 landed: tuple[str, ...] = (), **more) -> None:
        self.top = Path(os.path.realpath(tmp_path))
        self.deps = make_deps(install_root=self.top / "install")
        self.repo = self.top / "main"
        key = json.dumps([tasks, host, integration, landed, more], sort_keys=True)
        if key not in _ready:
            self._prepare(key, tasks, host, integration, landed, more)
        copy_run(_ready[key], self.top, RUN_ID)
        self.plan_commit = self.record["plan"]["commit"]
        self.integration = Path(self.record["integration"]["path"]) if integration else None

    def _prepare(self, key: str, tasks: Mapping, host: str, integration: bool, landed: tuple[str, ...], more: dict) -> None:
        """Make the run for the first test that asks for it."""
        first = object.__new__(Kit)
        first.top = Path(os.path.realpath(_ready[""])) / str(len(_ready))
        first.deps = make_deps(install_root=first.top / "install")
        first.repo = make_run(first.top, tasks, host, deps=first.deps, **more).repo
        if integration:
            first.integration = first.do(kw.create_integration)
        for task in landed:
            first.land(task)
        _ready[key] = first.top

    def do(self, act: Callable, *args, session: str = SESSION, deps=None, **named):
        """Call ``act(run, ...)`` as one operation. An exception keeps the record as it was last saved."""
        with open_run(self.repo, RUN_ID, session, write=True, op="test", deps=deps or self.deps) as run:
            return act(run, *args, **named)

    @property
    def dir(self) -> Path:
        return self.repo / ".git" / "kata" / "runs" / RUN_ID

    @property
    def record(self) -> dict:
        return json.loads((self.dir / "record.json").read_text(encoding="utf-8"))

    def attempt(self, task: str = "T1", number: int = -1) -> dict:
        return self.record["tasks"][task]["attempts"][number]

    def state(self, task: str = "T1") -> str:
        return self.record["tasks"].get(task, {"state": "not-started"})["state"]

    def path(self, task: str = "T1", number: int = -1) -> Path:
        return Path(self.attempt(task, number)["path"])

    def item(self, name: object, type: str = "worktree") -> dict:
        return [item for item in self.record["items"] if item["type"] == type and item["name"] == str(name)][-1]

    # the operations

    def tidying(self, tidy: bool):
        """Most tests look at a finished worktree themselves. Without ``tidy`` the operations leave it for them."""
        return nullcontext() if tidy else mock.patch.object(kw, "remove_finished", lambda run: {"removed": [], "kept": []})

    def start(self, task: str = "T1", *, deps=None, tidy: bool = False, **given) -> dict:
        known = {"task": task, "retry": False, "continue": False, "repair": None, "worker": None}
        with self.tidying(tidy):
            return self.do(kw.op_task_start, Namespace(**{**known, **given}), deps=deps).data

    def stopped(self, task: str = "T1", host_confirmed: bool = False) -> dict:
        return self.do(kw.op_task_stopped, Namespace(task=task, host_confirmed=host_confirmed)).data

    def stop_check(self, task: str = "T1", worker_replied: str | None = "yes", deps=None) -> krun_env.OpResult:
        return self.do(kw.op_stop_check, Namespace(task=task, worker_replied=worker_replied), deps=deps)

    def integrate(self, task: str = "T1", tidy: bool = False, deps=None) -> krun_env.OpResult:
        with self.tidying(tidy):
            return self.do(kw.op_integrate, Namespace(task=task), deps=deps)

    def restore(self, fingerprint: int | None = None) -> krun_env.OpResult:
        return self.do(kw.op_restore_integration, Namespace(fingerprint=fingerprint))

    def remove(self, path: object) -> kw.Removal:
        number = self.item(path)["id"]
        return self.do(lambda run: kw.remove(run, item_of(run, number)))

    # what other tasks of the plan do

    def commit(self, task: str = "T1", files: Mapping[str, str] | None = None) -> str:
        """Work, commit and record it, from ``running`` to ``committed``."""
        path = self.path(task)
        for rel, text in (files or {f"{task}.txt": f"{task} {self.attempt(task)['n']}\n"}).items():
            write(path / rel, text)
        plain_git(path, "add", "-A")
        plain_git(path, "commit", "-q", "-m", f"work of {task}")
        tip = plain_git(path, "rev-parse", "HEAD")

        def act(run: Run) -> None:
            run.record["tasks"][task]["attempts"][-1].update(tip=tip, stop="reported")
            for state in ("unverified", "verified-uncommitted", "committed"):
                krun_record.move(run, task, state)
        self.do(act)
        return tip

    def check(self, verdict: str = "PASS", **more) -> None:
        """What ``integration-check`` leaves behind."""
        def act(run: Run) -> None:
            known = run.record["integration"]
            number = krun_record.add_result(run, {"level": "integration", "commit": known["commit"], "verdict": verdict, "partial": False, **more}, "")
            known.update(check="passed" if verdict == "PASS" else "failed", checkResult=number)
            for task, entry in run.record["tasks"].items():
                if entry["state"] in ("merged-check-pending", "merged-check-failed"):
                    krun_record.move(run, task, "merged-and-checked" if verdict == "PASS" else "merged-check-failed")
        self.do(act)

    def land(self, task: str = "T1", files: Mapping[str, str] | None = None) -> None:
        """Start, commit, merge and check one task."""
        self.start(task)
        self.commit(task, files)
        self.integrate(task)
        self.check()

    def tip(self, branch: str | None = None) -> str:
        return plain_git(self.repo, "rev-parse", f"refs/heads/{branch or f'kata/{RUN_ID}/integration'}")

    def branches(self) -> dict[str, str]:
        listing = plain_git(self.repo, "for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads")
        return dict(line.split(" ") for line in listing.splitlines())

    def listed(self) -> str:
        """Git's list of worktrees, with each path spelled as Python spells it."""
        lines = plain_git(self.repo, "worktree", "list", "--porcelain").splitlines()
        return "\n".join(f"worktree {Path(line[9:])}" if line.startswith("worktree ") else line for line in lines)


def item_of(run: Run, number: int) -> dict:
    return next(item for item in run.record["items"] if item["id"] == number)


def write(path: Path, text: str) -> None:
    put_text(path, text)


def test_a_copied_run_names_no_path_of_its_model_on_windows():
    """There a path is written in three ways: by Python, by Git, and by both kinds of file that hold it."""
    source, target = PureWindowsPath(r"C:\t\ready0\1"), PureWindowsPath(r"C:\t\test_x0")
    text = json.dumps({"path": str(source / "main")}) + "\ngitdir: C:/t/ready0/1/main/.git\n" + str(source / "main")
    assert moved(text, source, target) == json.dumps({"path": str(target / "main")}) + "\ngitdir: C:/t/test_x0/main/.git\n" + str(target / "main")


def everything(top: Path) -> dict[str, str]:
    """Each file below a folder with its content, links with their targets, without Git's folder."""
    found = {}
    for folder, names, files in os.walk(top):
        names[:] = [name for name in names if name != ".git"]
        for name in [*files, *(name for name in names if os.path.islink(os.path.join(folder, name)))]:
            place = Path(folder, name)
            found[place.relative_to(top).as_posix()] = os.readlink(place) if place.is_symlink() else place.read_text(encoding="utf-8")
    return found


def stop_at(point: str, times: int = 1) -> Callable[[str], None]:
    seen = []

    def fault(name: str) -> None:
        seen.append(name)
        if seen.count(point) == times:
            raise Stop(point)
    return fault


PACKAGES = {
    "package.json": '{"name": "root", "workspaces": ["packages/*"], "dependencies": {"left-pad": "1"}}\n',
    "package-lock.json": "{}\n",
    "packages/own/package.json": '{"name": "own"}\n',
    "packages/own/index.js": "// own\n",
}


def install_packages(repo: Path) -> Path:
    """What a package manager leaves in ``<main>``: one installed package, one of the project itself."""
    modules = repo / "node_modules"
    write(modules / "left-pad" / "index.js", "// left-pad\n")
    write(modules / "left-pad" / "package.json", '{"name": "left-pad"}\n')
    os.symlink("../packages/own", modules / "own")
    return modules / "left-pad"


# --------------------------------------------------------------------------- #
# The integration worktree (L10)
# --------------------------------------------------------------------------- #


def test_l10_create_integration_makes_and_records_branch_and_worktree(tmp_path):
    kit = Kit(tmp_path)
    path = kit.repo / ".kata" / "worktrees" / RUN_ID / "integration"
    assert kit.integration == path
    known = kit.record["integration"]
    assert (known["path"], known["commit"], known["check"]) == (str(path), kit.plan_commit, "none")
    assert kit.tip() == kit.plan_commit
    assert plain_git(path, "symbolic-ref", "--short", "HEAD") == f"kata/{RUN_ID}/integration"
    assert [(item["type"], item["state"]) for item in kit.record["items"]] == [("branch", "created"), ("worktree", "created")]
    assert plain_git(kit.repo, "symbolic-ref", "--short", "HEAD") == "main"  # the operator's checkout never moves


def test_l10_a_worktree_root_of_the_conductor_is_used_for_every_worktree(tmp_path):
    kit = Kit(tmp_path, host="claude", integration=False)
    root = kit.top / "elsewhere"
    with refused("bad-path"):
        kit.do(kw.create_integration, worktree_root="elsewhere")
    assert kit.do(kw.create_integration, worktree_root=root) == root / "integration"
    assert kit.start()["path"] == str(root / "T1")
    assert kit.attempt()["worker"] == "claude-native"


def test_l10_an_existing_name_is_refused_and_nothing_changes(tmp_path):
    kit = Kit(tmp_path, integration=False)
    branch, path = f"kata/{RUN_ID}/integration", kit.repo / ".kata" / "worktrees" / RUN_ID / "integration"
    before = kit.record
    plain_git(kit.repo, "branch", branch)
    with refused("name-exists", branch):
        kit.do(kw.create_integration)
    plain_git(kit.repo, "branch", "-D", branch)
    path.mkdir(parents=True)
    with refused("name-exists", str(path)):
        kit.do(kw.create_integration)
    path.rmdir()
    plain_git(kit.repo, "worktree", "add", "-q", "--detach", str(path))
    shutil.rmtree(path)  # gone, but Git still knows it
    with refused("name-exists", str(path)):
        kit.do(kw.create_integration)
    assert kit.record == before


def test_l10_an_integration_worktree_that_cannot_be_made_leaves_the_record_as_it_was(tmp_path):
    kit = Kit(tmp_path, {"T1": ["a.txt"]}, files=PACKAGES, integration=False)
    before, branches, listed = kit.record["integration"], kit.branches(), kit.listed()
    with refused("packages-not-linked"):
        kit.do(kw.create_integration)
    assert kit.record["integration"] == before and kit.branches() == branches and kit.listed() == listed
    assert {item["state"] for item in kit.record["items"]} == {"removed"}
    install_packages(kit.repo)
    assert kit.do(kw.create_integration).exists()


def test_l12_a_new_worktree_with_a_nested_repository_is_refused_and_taken_back(tmp_path, monkeypatch):
    kit = Kit(tmp_path, {"T1": ["a.txt"]}, files=PACKAGES, integration=False)
    branches, listed = kit.branches(), kit.listed()

    def links(source: object, target: Path) -> dict:
        write(target / "node_modules" / "x" / ".git", "gitdir: elsewhere\n")
        return {}
    monkeypatch.setattr(kw.package_links, "link_tree", links)
    with refused("nested-repository", "node_modules/x/.git"):
        kit.do(kw.create_integration)
    assert kit.branches() == branches and kit.listed() == listed


@posix
def test_l33_no_worktree_is_made_through_a_link(tmp_path):
    kit = Kit(tmp_path, integration=False)
    outside = kit.top / "outside"
    outside.mkdir()
    os.symlink(outside, kit.repo / ".kata")
    with refused("link-in-path"):
        kit.do(kw.create_integration)
    assert list(outside.iterdir()) == []


def test_l10_an_operation_without_an_integration_worktree_is_refused(tmp_path):
    with refused("no-integration"):
        Kit(tmp_path, integration=False).start()


# --------------------------------------------------------------------------- #
# Starting a task (L7, L8, L10)
# --------------------------------------------------------------------------- #


def test_l10_task_start_returns_the_path_and_the_brief(tmp_path):
    tasks = {"T1": {"ownership": ["a.txt", "src/"], "build_outputs": ["src/dist/"], "fixes_tests": ["t.py::x"]}}
    kit = Kit(tmp_path, tasks)
    data = kit.start()
    path = kit.repo / ".kata" / "worktrees" / RUN_ID / "T1"
    scope = data.pop("scope")
    assert scope["advisory"] == ["Nothing blocks a push by mistake."] and "credentials" in scope["askedEachTime"]
    assert data == {
        "task": "T1", "attempt": 1, "mode": "start", "state": "running", "worker": "codex-native", "path": str(path),
        "branch": f"kata/{RUN_ID}/task/T1", "base": kit.plan_commit, "repair": None, "ownedFiles": ["a.txt", "src/"],
        "verify": [{"command": "true"}], "buildOutputs": ["src/dist/"], "fixesTests": ["t.py::x"], "buildsAgainst": [],
        "dependsOn": [], "installs": False, "planPath": PLAN_PATH, "planCommit": kit.plan_commit, "commit": None, "files": [],
        "removed": [], "kept": [],
    }
    assert (path / "README.md").exists()
    assert plain_git(path, "symbolic-ref", "--short", "HEAD") == data["branch"]
    assert kit.state() == "running" and kit.attempt()["session"] == SESSION
    assert kit.item(path)["state"] == kit.item(data["branch"], "branch")["state"] == "created"


def test_a1_2_a_fourth_start_is_refused_with_no_change_and_works_after_one_ends(tmp_path):
    kit = Kit(tmp_path)
    for task in ("T1", "T2", "T3"):
        kit.start(task)
    before, branches = kit.record, kit.branches()
    with refused("no-free-slot", "T1", "T2", "T3"):
        kit.start("T4")
    assert kit.record == before and kit.branches() == branches
    kit.stopped("T2")
    assert kit.start("T4")["state"] == "running"
    with refused("no-free-slot"):
        kit.start("T2", **{"continue": True})


def test_l10_only_codex_attempts_count_for_the_limit(tmp_path):
    kit = Kit(tmp_path, {**FOUR, "T6": ["f.txt"]}, host="claude", codexBuilds=True)
    kit.start("T1")
    for task in ("T2", "T3", "T4"):
        kit.start(task, worker="codex-exec")
    kit.start("T6")  # a Claude worker needs no Codex slot
    assert [kit.state(task) for task in ("T1", "T2", "T3", "T4", "T6")] == ["running"] * 5


def test_a2_1_a_dependent_waits_until_the_work_is_merged_and_checked(tmp_path):
    kit = Kit(tmp_path)
    with refused("dependency-not-done", "T1"):
        kit.start("T5")
    kit.start("T1")
    kit.commit("T1")
    kit.integrate("T1")
    with refused("dependency-not-done", "T1"):  # merged, but not checked
        kit.start("T5")
    kit.check()
    data = kit.start("T5")
    assert data["base"] == kit.record["integration"]["commit"] != kit.plan_commit
    assert (kit.path("T5") / "T1.txt").exists()


def contract_kit(tmp_path: Path, pin: str | None = None, depends_on: list[str] | None = None) -> Kit:
    folder = tmp_path / "contract"
    write(folder / "api.py", "def call(x: int) -> int: ...\n")
    tasks = {"T1": ["contracts/api/"], "T2": {"ownership": ["b.txt"], "builds_against": [f"api@{pin or surface_hash(folder)}"],
                                              "depends_on": depends_on or []}}
    return Kit(tmp_path, tasks, files={"contracts/api/api.py": "def call(x: int) -> int: ...\n"})


def test_l10_a_contract_in_the_integration_branch_is_enough(tmp_path):
    kit = contract_kit(tmp_path)
    assert kit.start("T2")["state"] == "running"


def test_l10_a_contract_with_another_surface_or_with_uncommitted_edits_is_refused(tmp_path):
    kit = contract_kit(tmp_path)
    write(kit.integration / "contracts" / "api" / "api.py", "def call(x: str) -> int: ...\n")
    with refused("contract-missing"):
        kit.start("T2")
    plain_git(kit.integration, "commit", "-q", "-am", "another surface")
    kit.do(lambda run: run.record["integration"].update(commit=kit.tip()))
    with refused("contract-missing"):
        kit.start("T2")
    write(kit.integration / "contracts" / "api" / "api.py", "def call(x: int) -> int: ...\n")  # right, but not committed
    with refused("contract-missing"):
        kit.start("T2")


def test_l10_an_absent_contract_is_refused(tmp_path):
    kit = Kit(tmp_path, {"T2": {"ownership": ["b.txt"], "builds_against": ["api@0123456789abcdef"]}})
    with refused("contract-missing"):
        kit.start("T2")


def test_l10_a_contract_does_not_replace_a_dependency(tmp_path):
    kit = contract_kit(tmp_path, depends_on=["T1"])
    with refused("dependency-not-done", "T1"):
        kit.start("T2")


def test_l10_running_tasks_with_the_same_files_are_refused(tmp_path, monkeypatch):
    kit = Kit(tmp_path)
    kit.start("T1")
    plan = kit.do(kw._plan)
    monkeypatch.setattr(kw, "_plan", lambda run: plan)
    plan.ownership["T2"] = ["A.txt/inner.txt"]  # letter case does not count, and T1's file would be its folder
    with refused("files-overlap", "A.txt/inner.txt"):
        kit.start("T2")
    plan.ownership["T2"] = ["a.txt2"]
    assert kit.start("T2")["state"] == "running"


def test_l10_a_running_task_that_left_the_plan_blocks_a_start(tmp_path):
    kit = Kit(tmp_path)
    kit.start("T1")
    write(kit.repo / PLAN_PATH, plan_text({"T2": ["b.txt"]}))
    plain_git(kit.repo, "commit", "-q", "-am", "another plan")
    kit.do(lambda run: run.record["plan"].update(commit=plain_git(kit.repo, "rev-parse", "HEAD")))
    with refused("files-overlap", "T1"):
        kit.start("T2")


@pytest.mark.parametrize("alone", [
    {"ownership": ["a.txt"], "installs": True}, ["web/package.json"], ["web/Package-Lock.json"], ["uv.lock"], ["web/"],
])
def test_l8_a_task_that_changes_packages_runs_alone(tmp_path, alone):
    kit = Kit(tmp_path, {"T1": alone, "T2": ["b.txt"]}, files={"web/package.json": "{}\n"})
    kit.start("T1")
    with refused("runs-alone", "T1"):
        kit.start("T2")
    kit.stopped("T1")
    kit.start("T2")
    with refused("runs-alone", "T1"):
        kit.start("T1", **{"continue": True})


def test_l7_each_way_of_starting_has_its_own_states(tmp_path):
    kit = Kit(tmp_path)
    for given in ({"retry": True}, {"continue": True}, {"repair": "broken"}):
        with pytest.raises(BadMove):
            kit.start("T1", **given)
    kit.start("T1")
    for given in ({}, {"retry": True}, {"continue": True}, {"repair": "broken"}):
        with pytest.raises(BadMove):
            kit.start("T1", **given)
    kit.stopped("T1")
    for given in ({}, {"repair": "broken"}):
        with pytest.raises(BadMove):
            kit.start("T1", **given)
    kit.start("T1", **{"continue": True})
    kit.commit("T1")
    kit.integrate("T1")
    for given in ({}, {"retry": True}, {"repair": "broken"}):  # its check is pending
        with pytest.raises(BadMove):
            kit.start("T1", **given)


def test_l32_arguments_that_make_no_sense_are_refused(tmp_path):
    kit = Kit(tmp_path)
    with refused("bad-arguments", "retry", "continue"):
        kit.start("T1", retry=True, **{"continue": True})
    with refused("no-reason"):
        kit.start("T1", repair="  ")
    with refused("unknown-task"):
        kit.start("T9")
    for worker in ("claude-native", "someone"):
        with refused("bad-worker"):
            kit.start("T1", worker=worker)
    assert kit.record["tasks"] == {}


def test_l32_on_claude_code_codex_workers_need_a_run_begun_with_them(tmp_path):
    kit = Kit(tmp_path, host="claude", codexBuilds=False)
    for worker in ("codex-exec", "codex-native"):
        with refused("bad-worker"):
            kit.start("T1", worker=worker)


def test_l8_a_start_before_the_plan_is_committed_is_refused(tmp_path):
    kit = Kit(tmp_path)
    kit.do(lambda run: run.record["plan"].update(commit=None))
    with refused("plan-not-committed"):
        kit.start()


def test_l7_continue_goes_on_in_the_same_worktree(tmp_path):
    kit = Kit(tmp_path)
    first = kit.start()
    write(Path(first["path"]) / "a.txt", "half\n")
    kit.stopped()
    with refused("other-worker"):
        kit.start(**{"continue": True}, worker="codex-exec")
    again = kit.start(**{"continue": True})
    assert again == {**first, "mode": "continue"}
    assert (Path(again["path"]) / "a.txt").read_text() == "half\n"
    assert len(kit.record["tasks"]["T1"]["attempts"]) == 1 and kit.attempt()["stop"] == "none"


def test_l7_continue_needs_the_worktree_as_it_was_recorded(tmp_path):
    kit = Kit(tmp_path)
    kit.start()
    kit.stopped()
    plain_git(kit.path(), "switch", "-q", "-c", "other")
    with refused("worktree-mismatch"):
        kit.start(**{"continue": True})
    shutil.rmtree(kit.path())
    with refused("worktree-missing"):
        kit.start(**{"continue": True})
    assert kit.state() == "unverified"


def test_a2_5_while_the_check_is_failed_only_repairs_and_tasks_that_go_on_start(tmp_path):
    kit = Kit(tmp_path, landed=("T1",))
    kit.start("T2")
    kit.start("T3")
    kit.commit("T2")
    kit.integrate("T2")
    kit.check("FAIL")
    kit.stop_check("T3")
    with refused("integration-failed"):
        kit.start("T4")
    with refused("integration-failed"):
        kit.start("T3", retry=True)
    assert kit.start("T3", **{"continue": True})["attempt"] == 1
    # T1 had passed, and still owns the file that must change
    data = kit.start("T1", repair="the check needs another a.txt")
    assert (data["attempt"], data["repair"]) == (2, {"reason": "the check needs another a.txt", "whileFailed": True})
    assert data["base"] == kit.record["integration"]["commit"]
    assert Path(data["path"]).name == "T1-attempt2" and data["branch"] == f"kata/{RUN_ID}/task/T1-attempt2"
    kit.commit("T1", {"a.txt": "repaired\n"})
    kit.integrate("T1")
    assert kit.record["integration"]["check"] == "pending"
    assert kit.attempt("T1", 0)["mergedAs"] != kit.attempt("T1", 1)["mergedAs"]
    kit.check()
    assert [kit.state(task) for task in ("T1", "T2")] == ["merged-and-checked"] * 2


def test_l7_the_repair_of_a_task_does_not_wait_for_its_unchecked_dependencies(tmp_path):
    kit = Kit(tmp_path, landed=("T1",))
    kit.land("T5")
    kit.start("T1", repair="first")
    assert kit.start("T5", repair="second")["repair"]["whileFailed"] is False


def test_l7_a_retry_of_a_repair_is_a_repair_and_may_start_while_the_check_is_failed(tmp_path):
    kit = Kit(tmp_path)
    kit.start("T1")
    kit.commit("T1")
    kit.integrate("T1")
    kit.check("FAIL")
    kit.start("T1", repair="broken")
    kit.stop_check("T1")
    data = kit.start("T1", retry=True)
    assert (data["attempt"], data["repair"]) == (3, {"reason": "broken", "whileFailed": True})


def test_a2_6_new_dependents_of_a_task_under_repair_wait(tmp_path):
    tasks = {**FOUR, "T6": {"ownership": ["f.txt"], "depends_on": ["T1"]}}
    kit = Kit(tmp_path, tasks)
    kit.land("T1")
    kit.start("T5")
    kit.start("T1", repair="a finding")
    with refused("dependency-not-done", "T1"):
        kit.start("T6")
    assert kit.state("T5") == "running"  # one that is already running goes on
    kit.stopped("T5")
    assert kit.start("T5", **{"continue": True})["attempt"] == 1
    kit.commit("T1")
    kit.integrate("T1")
    kit.check()
    assert kit.start("T6")["state"] == "running"


def test_a5_1_nothing_starts_or_merges_while_a_run_question_is_open(tmp_path):
    kit = Kit(tmp_path)
    kit.start("T1")
    kit.commit("T1")
    kit.do(lambda run: krun_record.ask(run, "run", "Which one?"))
    before, branches = kit.record, kit.branches()
    with refused("question-open"):
        kit.start("T2")
    with refused("question-open"):
        kit.integrate("T1")
    assert kit.record == before and kit.branches() == branches


def test_l12_a_moved_integration_branch_stops_every_operation_that_uses_it(tmp_path):
    kit = Kit(tmp_path)
    kit.start("T1")
    kit.commit("T1")
    plain_git(kit.integration, "commit", "-q", "--allow-empty", "-m", "someone else")
    old, new = kit.plan_commit, kit.tip()
    for act in (lambda: kit.start("T2"), lambda: kit.integrate("T1"), kit.restore):
        with refused("integration-moved", old, new):
            act()
    assert kit.tip() == new


@posix
def test_l28_a_worktree_gets_package_links_that_are_recorded(tmp_path):
    kit = Kit(tmp_path, {"T1": ["a.txt"]}, files=PACKAGES, integration=False)
    target = install_packages(kit.repo)
    kit.do(kw.create_integration)
    path = Path(kit.start()["path"])
    links = kit.record["packages"]["links"][str(path)]
    assert links == {"node_modules/left-pad": str(target), "node_modules/own": str(path / "packages" / "own")}
    assert (path / "node_modules" / "left-pad" / "index.js").read_text() == "// left-pad\n"
    assert kit.item(path, "links")["state"] == "created"
    packages = kit.top / "set"  # a set of the run's own is used from then on
    write(packages / "node_modules" / "left-pad" / "index.js", "// new\n")
    kit.do(lambda run: run.record["packages"].update(set=str(packages)))
    kit.stop_check()
    again = Path(kit.start(retry=True)["path"])
    assert (again / "node_modules" / "left-pad" / "index.js").read_text() == "// new\n"


def test_l10_a_start_that_fails_leaves_nothing_and_can_be_repeated(tmp_path):
    kit = Kit(tmp_path, {"T1": ["a.txt"]})
    for rel, text in PACKAGES.items():  # packages come into the integration branch, but none is installed
        write(kit.integration / rel, text)
    plain_git(kit.integration, "add", "-A")
    plain_git(kit.integration, "commit", "-q", "-m", "packages")
    kit.do(lambda run: run.record["integration"].update(commit=kit.tip()))
    branches, listed = kit.branches(), kit.listed()
    with refused("packages-not-linked"):
        kit.start()
    assert kit.record["tasks"] == {} and kit.branches() == branches and kit.listed() == listed
    assert {item["state"] for item in kit.record["items"][2:]} == {"removed"}
    install_packages(kit.repo)
    assert kit.start()["attempt"] == 1


def test_l10_a_folder_that_someone_else_made_in_the_meantime_is_not_deleted(tmp_path, monkeypatch):
    kit = Kit(tmp_path)
    foreign, git = kit.integration.parent / "T1" / "notes.txt", kw.git

    def late(repo, *args, **named):
        if args[:2] == ("worktree", "add"):
            write(foreign, "someone's\n")
        return git(repo, *args, **named)
    monkeypatch.setattr(kw, "git", late)
    with refused("git-failed"):
        kit.start()
    assert foreign.read_text() == "someone's\n" and kit.record["tasks"] == {}
    monkeypatch.setattr(kw, "git", git)
    with refused("name-exists", str(foreign.parent)):
        kit.start()


def test_l10_a_failed_retry_keeps_the_earlier_attempt_as_it_was(tmp_path, monkeypatch):
    kit = Kit(tmp_path)
    kit.start()
    kit.stop_check()
    before = kit.record["tasks"]
    git = kw.git
    monkeypatch.setattr(kw, "git", lambda repo, *args, **named: git(repo, *("no-such-command" if part == "switch" else part for part in args), **named))
    with refused("git-failed"):
        kit.start(retry=True)
    assert kit.record["tasks"] == before
    assert not (kit.integration.parent / "T1-attempt2").exists()


def test_l10_a_start_that_cannot_be_taken_back_stays_an_attempt(tmp_path, monkeypatch):
    kit = Kit(tmp_path)
    git = kw.git

    def late(repo, *args, **named):
        done = git(repo, *args, **named)
        if args[0] == "switch":
            raise OSError("just after the branch was made")
        return done
    monkeypatch.setattr(kw, "git", late)
    with refused("half-made", f"kata/{RUN_ID}/task/T1"):
        kit.start()
    monkeypatch.setattr(kw, "git", git)
    assert kit.state() == "running" and kit.item(f"kata/{RUN_ID}/task/T1", "branch")["state"] == "created"
    kit.stop_check()
    assert kit.start(retry=True)["attempt"] == 2


@pytest.mark.parametrize(("point", "times", "made"), [("item-planned", 1, False), ("item-planned", 2, False), ("item-created", 1, True)])
def test_a4_1_a_start_that_is_killed_can_be_retried(tmp_path, point, times, made):
    kit = Kit(tmp_path)
    with pytest.raises(Stop):
        kit.start(deps=make_deps(install_root=kit.deps.install_root, fault=stop_at(point, times)))
    assert kit.state() == "running"  # the record names the attempt before anything exists
    assert kit.path().exists() is made
    assert kit.item(kit.path())["state"] == ("created" if made else "planned") if times == 2 or made else True
    assert kit.stop_check().data["status"] == "confirmed"
    data = kit.start(retry=True)
    assert data["attempt"] == 2 and Path(data["path"]).exists()


# --------------------------------------------------------------------------- #
# Stopping (L36)
# --------------------------------------------------------------------------- #


def test_l36_a_report_makes_the_task_unverified_and_is_not_enough_for_a_retry(tmp_path):
    kit = Kit(tmp_path)
    kit.start()
    data = kit.stopped()
    assert data == {"task": "T1", "attempt": 1, "state": "unverified", "stop": "reported", "settled": False}
    before = kit.record
    with pytest.raises(BadMove, match="not settled"):
        kit.start(retry=True)
    assert kit.record == before


def test_a7_3_an_unconfirmed_check_blocks_a_retry_and_a_confirmed_one_allows_it(tmp_path, monkeypatch):
    kit = Kit(tmp_path)
    kit.start()

    def fails(*args, **named):
        raise krun_process.CannotInspect("no list")
    monkeypatch.setattr(krun_process, "find_users", fails)
    result = kit.stop_check()
    assert result.exit == 1 and result.data["status"] == "unconfirmed" and "no list" in result.data["found"][0]["why"]
    assert "no replacement" in result.notes[-1]
    assert (kit.state(), kit.attempt()["stop"]) == ("running", "unconfirmed")
    kit.stopped()
    with pytest.raises(BadMove, match="not settled"):
        kit.start(retry=True)
    monkeypatch.undo()
    monkeypatch.setattr(krun_process, "can_inspect", lambda: True)
    monkeypatch.setattr(krun_process, "find_users", lambda *args, **named: [])
    monkeypatch.setattr(krun_process, "find_elsewhere", lambda *args, **named: [])
    result = kit.stop_check()
    assert (result.exit, result.data["status"], result.data["settled"]) == (0, "confirmed", True)
    kit.start(retry=True)


def test_a7_3_a_worker_that_did_not_reply_is_unconfirmed(tmp_path):
    kit = Kit(tmp_path)
    kit.start("T1")
    kit.start("T2", worker="codex-exec")
    for replied in ("no", None):
        assert kit.stop_check("T1", replied).data["status"] == "unconfirmed"
    assert kit.stop_check("T2", "no").exit == 1
    assert kit.stop_check("T2", None).data["status"] == "confirmed"  # its own process has ended
    assert (kit.state("T1"), kit.state("T2")) == ("running", "unverified")


def test_l36_an_unconfirmed_check_is_repeated_twice_only_after_the_turn_ended(tmp_path, monkeypatch):
    kit = Kit(tmp_path)
    kit.start()
    slept, asked = [], []
    answers = [("unconfirmed", []), ("unconfirmed", []), ("confirmed", [])]

    def status(worktree, *, turn_ended, launched, since):
        asked.append((str(worktree), turn_ended, since))
        return answers[len(asked) - 1]
    monkeypatch.setattr(krun_process, "stop_status", status)
    deps = make_deps(install_root=kit.deps.install_root, sleep=slept.append)
    assert kit.stop_check(deps=deps).data["status"] == "confirmed"
    assert slept == [2.0, 2.0] and asked == [(str(kit.path()), True, kit.record["sessions"][0]["from"])] * 3
    answers[:] = [("unconfirmed", [])] * 9
    asked.clear(), slept.clear()
    assert kit.stop_check(deps=deps).data["status"] == "unconfirmed" and len(asked) == 3
    asked.clear(), slept.clear()
    answers[0] = ("confirmed", [])
    assert kit.stop_check(deps=deps).exit == 0 and len(asked) == 1 and slept == []
    asked.clear()
    kit.stop_check(worker_replied="no", deps=deps)
    assert len(asked) == 1 and slept == []


def test_a7_4_a_retry_uses_a_new_path_and_keeps_the_old_worktree(tmp_path):
    kit = Kit(tmp_path)
    first = kit.start()
    write(Path(first["path"]) / "a.txt", "unfinished\n")
    kit.stop_check()
    second = kit.start(retry=True)
    assert second["path"] == f"{first['path']}-attempt2" and second["branch"] == f"{first['branch']}-attempt2"
    assert (Path(first["path"]) / "a.txt").read_text() == "unfinished\n"
    assert not (Path(second["path"]) / "a.txt").exists()


def test_a7_5_a_claude_worker_is_retried_after_host_confirmed(tmp_path):
    kit = Kit(tmp_path, host="claude", codexBuilds=True)
    kit.start("T1")
    kit.stopped("T1")
    with pytest.raises(BadMove):
        kit.start("T1", retry=True)
    assert kit.stopped("T1", host_confirmed=True)["settled"] is True
    assert kit.stopped("T1")["stop"] == "host-confirmed"  # a plain report takes nothing back
    assert kit.start("T1", retry=True)["attempt"] == 2
    kit.start("T2", worker="codex-exec")
    with refused("not-host-worker"):
        kit.stopped("T2", host_confirmed=True)
    assert kit.state("T2") == "running"


def test_a7_6_without_a_process_check_a_codex_retry_is_refused(tmp_path, monkeypatch):
    kit = Kit(tmp_path)
    kit.start()
    monkeypatch.setattr(krun_process, "can_inspect", lambda: False)
    slept = []
    result = kit.stop_check(deps=make_deps(install_root=kit.deps.install_root, sleep=slept.append))
    assert result.data["status"] == "unconfirmed" and slept == []
    kit.stopped()
    with pytest.raises(BadMove, match="not settled"):
        kit.start(retry=True)
    # what the operator confirmed in a new session is not taken back by a check that can see nothing
    kit.do(lambda run: run.record["tasks"]["T1"]["attempts"][-1].update(stop="operator-stated"))
    assert kit.stop_check().data["stop"] == "operator-stated"
    monkeypatch.setattr(krun_process, "can_inspect", lambda: True)
    monkeypatch.setattr(krun_process, "find_users", lambda *a, **n: [krun_process.Process(7, "", "node", "there")])
    assert kit.stop_check().data["stop"] == "unconfirmed"  # but one that finds a program does


def test_l36_a_parked_task_can_be_stopped_and_stays_parked(tmp_path):
    kit = Kit(tmp_path)
    kit.start()
    kit.do(lambda run: krun_record.ask(run, "task", "Which one?", task="T1"))
    assert kit.stop_check().data["state"] == "parked"
    assert kit.stopped()["stop"] == "confirmed" and kit.state() == "parked"


def test_l36_a_task_without_a_worker_has_nothing_to_stop(tmp_path):
    kit = Kit(tmp_path)
    kit.do(lambda run: krun_record.ask(run, "task", "Which one?", task="T2"))
    for task in ("T1", "T2"):
        with refused("no-worker"):
            kit.stopped(task)
        with refused("no-worker"):
            kit.stop_check(task)
    kit.start("T1")
    kit.commit("T1")
    with refused("no-worker"):
        kit.stopped("T1")


@pytest.fixture
def program():
    """Start a real program in a folder. Each one is stopped by its process id at the end."""
    started = []

    def begin(folder: Path) -> subprocess.Popen:
        code = "import time; print('ready', flush=True); time.sleep(120)"
        one = subprocess.Popen([sys.executable, "-c", code], cwd=folder, stdout=subprocess.PIPE, text=True)
        started.append(one)
        assert one.stdout.readline() == "ready\n"
        return one
    yield begin
    for one in started:
        one.kill()
        one.wait()
        one.stdout.close()


@real
def test_a7_1_a_real_program_in_the_worktree_is_found_and_blocks_retry_and_removal(tmp_path, monkeypatch, program):
    monkeypatch.setattr(krun_process, "list_processes", LIST_PROCESSES)
    kit = Kit(tmp_path, landed=("T1",))
    kit.start("T2")
    for task in ("T1", "T2"):
        program(kit.path(task))
    result = kit.stop_check("T2")
    assert result.exit == 1 and "its working folder is there" in result.data["found"][0]["why"]
    removal = kit.remove(kit.path("T1"))
    assert not removal.removed and "in use by" in removal.why and "its working folder is there" in removal.why
    assert (kit.path("T1") / "T1.txt").exists()


# --------------------------------------------------------------------------- #
# Merging (L14)
# --------------------------------------------------------------------------- #


def test_l14_integrate_merges_with_trailers_and_saves_a_snapshot(tmp_path):
    kit = Kit(tmp_path)
    write(kit.repo / ".kata" / "board.md", "# board\n")
    kit.start()
    tip = kit.commit()
    old = kit.tip()
    result = kit.integrate()
    new = kit.tip()
    assert result.data["commit"] == new and result.data["files"] == ["T1.txt"]
    assert plain_git(kit.repo, "show", "-s", "--format=%P", new) == f"{old} {tip}"
    message = plain_git(kit.repo, "show", "-s", "--format=%B", new)
    assert message == f"Merge task T1, attempt 1\n\nKata-Run: {RUN_ID}\nKata-Kind: merge\nKata-Task: T1"
    assert kit.state() == "merged-check-pending" and kit.attempt()["mergedAs"] == new
    known = kit.record["integration"]
    assert (known["commit"], known["check"], known["checkResult"]) == (new, "pending", None)
    assert result.data["snapshot"] == {"committed": plain_git(kit.repo, "rev-parse", "refs/kata/trail")}
    assert result.notes == ()


def test_l14_a_snapshot_that_fails_is_told_and_does_not_undo_the_merge(tmp_path, monkeypatch):
    kit = Kit(tmp_path)
    kit.start()
    kit.commit()
    monkeypatch.setattr(kw, "snapshot_board", lambda root: {"skipped": "ref-lock"})
    assert kit.integrate().notes == ("No snapshot of the board: ref-lock",)
    assert kit.state() == "merged-check-pending"


def test_a2_2_nothing_else_is_merged_while_the_check_is_pending_or_failed(tmp_path):
    kit = Kit(tmp_path)
    for task in ("T1", "T2"):
        kit.start(task)
        kit.commit(task)
    kit.integrate("T1")
    with refused("integration-pending"):
        kit.integrate("T2")
    kit.check("FAIL")
    tip = kit.tip()
    with refused("integration-failed"):
        kit.integrate("T2")
    assert kit.tip() == tip and kit.state("T2") == "committed"


def test_section_4_of_two_open_repairs_only_the_one_started_while_failed_is_merged(tmp_path):
    kit = Kit(tmp_path, landed=("T1", "T2"))
    kit.start("T1", repair="early")
    kit.start("T3")
    kit.commit("T3")
    kit.integrate("T3")
    kit.check("FAIL")
    kit.start("T2", repair="for the failure")
    kit.commit("T1")
    kit.commit("T2")
    with refused("integration-failed"):
        kit.integrate("T1")
    kit.integrate("T2")
    kit.check()
    kit.integrate("T1")


@pytest.mark.parametrize(("role", "state", "holds"), [
    ("evaluator", "open", True), ("red-team", "open", True), ("researcher", "open", False), ("evaluator", "matched", False), ("evaluator", "void", False),
])
def test_a6_4_no_merge_while_a_judges_fingerprint_is_open(tmp_path, role, state, holds):
    kit = Kit(tmp_path)
    kit.start()
    kit.commit()
    write(kit.dir / "fingerprints" / "4.json", json.dumps({"id": 4, "role": role, "state": state, "commit": kit.tip()}))
    if not holds:
        kit.integrate()
        return
    tip = kit.tip()
    with refused("fingerprint-open", "4"):
        kit.integrate()
    assert kit.tip() == tip


def test_l14_only_committed_work_at_its_recorded_commit_is_merged(tmp_path):
    kit = Kit(tmp_path)
    kit.start()
    with pytest.raises(BadMove):
        kit.integrate()
    old = kit.commit()
    plain_git(kit.path(), "commit", "-q", "--allow-empty", "-m", "one more")
    with refused("task-moved", old):
        kit.integrate()
    assert kit.tip() == kit.plan_commit


def test_l12_nothing_is_merged_into_a_worktree_on_another_branch(tmp_path):
    kit = Kit(tmp_path)
    kit.start()
    kit.commit()
    plain_git(kit.integration, "switch", "-q", "-c", "other")
    with refused("worktree-mismatch"):
        kit.integrate()
    assert kit.tip("other") == kit.tip() == kit.plan_commit and kit.state() == "committed"


def test_l14_a_conflict_is_aborted_and_refused(tmp_path):
    kit = Kit(tmp_path)
    for task in ("T1", "T2"):
        kit.start(task)
        kit.commit(task, {"README.md": f"{task}\n"})
    kit.integrate("T1")
    kit.check()
    before, tip = kit.record, kit.tip()
    write(kit.integration / "DEFERRED.md", "a note\n")  # the conductor's own note survives
    with refused("merge-conflict", "README.md"):
        kit.integrate("T2")
    assert kit.tip() == tip and kit.record == before
    assert plain_git(kit.integration, "status", "--porcelain") == "?? DEFERRED.md"
    assert (kit.integration / "README.md").read_text() == "T1\n"
    assert not kit.do(kw.abort_merge)


def test_l14_a_merge_that_git_refuses_changes_nothing(tmp_path):
    kit = Kit(tmp_path)
    kit.start()
    kit.commit("T1", {"a.txt": "work\n"})
    write(kit.integration / "a.txt", "in the way\n")
    before = kit.record
    with refused("merge-failed"):
        kit.integrate()
    assert (kit.integration / "a.txt").read_text() == "in the way\n"
    assert kit.record == before and kit.tip() == kit.plan_commit


def test_l14_work_that_is_already_contained_is_not_recorded_as_merged(tmp_path):
    kit = Kit(tmp_path)
    kit.start()
    kit.commit()
    plain_git(kit.integration, "merge", "-q", "--ff-only", f"kata/{RUN_ID}/task/T1")
    kit.do(lambda run: run.record["integration"].update(commit=kit.tip()))
    with refused("nothing-to-merge"):
        kit.integrate()
    assert kit.state() == "committed"


def test_l9_an_unfinished_merge_is_named_and_can_be_aborted(tmp_path):
    kit = Kit(tmp_path)
    kit.start()
    kit.commit()
    plain_git(kit.integration, "merge", "-q", "--no-ff", "--no-commit", f"kata/{RUN_ID}/task/T1")
    with refused("merge-unfinished"):
        kit.integrate()
    assert kit.do(kw.abort_merge) is True
    assert plain_git(kit.integration, "status", "--porcelain") == ""
    kit.integrate()


def test_l12_a_new_submodule_and_a_nested_repository_are_not_merged(tmp_path):
    kit = Kit(tmp_path)
    kit.start()
    path = kit.path()
    plain_git(path, "update-index", "--add", "--cacheinfo", f"160000,{kit.plan_commit},vendor/sub")
    (path / "vendor" / "sub").mkdir(parents=True)
    kit.commit()
    with refused("new-submodule", "vendor/sub"):
        kit.integrate()
    write(kit.integration / "inner" / ".git", "gitdir: elsewhere\n")
    with refused("nested-repository", "inner/.git"):
        kit.integrate()


def test_l25_a_merge_is_unsigned_only_when_the_operator_chose_that(tmp_path, monkeypatch):
    kit = Kit(tmp_path)
    kit.start()
    kit.commit()
    seen, git = [], kw.git
    monkeypatch.setattr(kw, "git", lambda repo, *args, **named: (seen.append(args), git(repo, *args, **named))[1])
    kit.do(lambda run: run.record["startingCheck"].update(signing="unsigned"))
    kit.integrate()
    assert "--no-gpg-sign" in next(args for args in seen if args[0] == "merge")
    kit.check()
    kit.do(lambda run: run.record["startingCheck"].update(signing="works"))
    kit.start("T2")
    kit.commit("T2")
    seen.clear()
    kit.integrate("T2")
    merge = next(args for args in seen if args[0] == "merge")
    assert "--no-gpg-sign" not in merge and {"--no-ff", "--no-verify"} <= set(merge)


@pytest.mark.parametrize(("point", "merged"), [("merge-started", False), ("merge-made", True)])
def test_a4_1_a_killed_merge_leaves_the_record_as_it_was(tmp_path, point, merged):
    kit = Kit(tmp_path)
    kit.start()
    kit.commit()
    before = kit.record
    with pytest.raises(Stop):
        kit.integrate(deps=make_deps(fault=stop_at(point)))
    assert kit.record == before
    assert (kit.tip() != kit.plan_commit) is merged
    if merged:  # what resume does with a merge commit that names this run and task
        kit.do(kw.record_merge, "T1", kit.tip())
        assert kit.state() == "merged-check-pending" and kit.record["integration"]["commit"] == kit.tip()
    else:
        kit.integrate()


# --------------------------------------------------------------------------- #
# Removing finished worktrees (L19, L20)
# --------------------------------------------------------------------------- #


def test_l19_a_merged_and_checked_worktree_is_removed_and_its_branch_stays(tmp_path):
    kit = Kit(tmp_path, landed=("T1",))
    path, branches = kit.path(), kit.branches()
    write(path / ".kata" / "reports" / "T1.json", "{}\n")
    write(path / ".kata" / "uv-cache" / "x", "cache\n")
    write(path / "kata.graph.json", "{}\n")
    write(path / "__pycache__" / "a.pyc", "x")
    write(kit.repo / ".git" / "info" / "exclude", "__pycache__/\n")
    removal = kit.remove(path)
    assert removal.removed and removal.size > 0 and removal.undeclared == ()
    assert not path.exists() and str(path) not in kit.listed()
    assert kit.item(path)["state"] == "removed"
    assert kit.branches() == branches  # no branch is deleted
    saved = kit.dir / "diffs" / f"worktree-{kit.item(path)['id']}"
    assert everything(saved) == {".kata/reports/T1.json": "{}\n", "kata.graph.json": "{}\n"}
    assert kit.remove(path) == kw.Removal(True, "it was removed before", 0)


def test_am_108_katas_own_files_do_not_keep_a_worktree_where_git_does_not_ignore_them(tmp_path):
    """``begin --add-ignore-line`` adds the line only to ``<main>``. Without it in the freeze commit Git calls these files untracked."""
    kit = Kit(tmp_path, landed=("T1",), files={".gitignore": "__pycache__/\n"})
    path = kit.path()
    write(path / ".kata" / "reports" / "py.json", "{}\n")
    write(path / ".kata" / "uv-cache" / "x", "cache\n")
    write(path / "notes.txt", "mine\n")
    keep(kit, path, "notes.txt")
    assert ".kata" not in kit.remove(path).why
    (path / "notes.txt").unlink()
    assert kit.remove(path).removed and not path.exists() and str(path) not in kit.listed()
    assert everything(kit.dir / "diffs" / f"worktree-{kit.item(path)['id']}") == {".kata/reports/py.json": "{}\n"}


@posix
def test_am_108_a_link_among_katas_untracked_files_still_keeps_the_worktree(tmp_path):
    kit = Kit(tmp_path, landed=("T1",), files={".gitignore": "__pycache__/\n"})
    write(kit.path() / ".kata" / "x", "")
    os.symlink("/etc/hosts", kit.path() / ".kata" / "y")
    keep(kit, kit.path(), ".kata/y")


@posix
def test_am_108_a_file_of_kata_that_cannot_be_deleted_keeps_the_worktree(tmp_path):
    kit = Kit(tmp_path, landed=("T1",), files={".gitignore": "__pycache__/\n"})
    path = kit.path()
    write(path / ".kata" / "closed" / "x", "1\n")
    (path / ".kata" / "closed").chmod(0o555)
    try:
        for _ in range(2):
            removal = kit.remove(path)
            assert not removal.removed and ".kata/closed/x" in removal.why and path.exists()
    finally:
        (path / ".kata" / "closed").chmod(0o755)
    assert kit.remove(path).removed


@pytest.mark.parametrize("change", ["gone", "new", "changed"])
def test_am_108_only_what_was_saved_is_deleted(tmp_path, monkeypatch, change):
    """A program can still write between the copy and the removal."""
    kit = Kit(tmp_path, landed=("T1",), files={".gitignore": "__pycache__/\n"})
    path, unlink = kit.path(), kw._unlink_packages
    write(path / ".kata" / "a", "one\n")

    def late(run, place):
        unlink(run, place)
        if change == "gone":
            (place / ".kata" / "a").unlink(missing_ok=True)
        else:
            write(place / ".kata" / ("a" if change == "changed" else "b"), "two\n")
    monkeypatch.setattr(kw, "_unlink_packages", late)
    assert kit.remove(path).removed is (change == "gone")
    monkeypatch.setattr(kw, "_unlink_packages", unlink)  # not undo(): nothing_runs has to stay
    if change != "gone":
        assert (path / ".kata" / ("a" if change == "changed" else "b")).read_text(encoding="utf-8") == "two\n"
        assert kit.remove(path).removed
    saved = everything(kit.dir / "diffs" / f"worktree-{kit.item(path)['id']}")
    assert saved == {"gone": {".kata/a": "one\n"}, "new": {".kata/a": "one\n", ".kata/b": "two\n"}, "changed": {".kata/a": "two\n"}}[change]


@posix
@pytest.mark.parametrize("kind", ["link", "file"])
def test_am_108_a_cache_that_is_no_folder_does_not_keep_the_worktree(tmp_path, kind):
    kit = Kit(tmp_path, landed=("T1",), files={".gitignore": "__pycache__/\n"})
    path, target = kit.path(), tmp_path / "elsewhere"
    write(target / "x", "stays\n")
    (path / ".kata").mkdir(exist_ok=True)
    if kind == "link":
        (path / ".kata" / "uv-cache").symlink_to(target)
    else:
        write(path / ".kata" / "uv-cache", "one\n")
    removal = kit.remove(path)
    assert removal.removed, removal.why
    assert (target / "x").read_text(encoding="utf-8") == "stays\n"


def keep(kit: Kit, path: Path, *words: str) -> None:
    """The worktree must be kept, untouched and with the reason."""
    files, item, listed = everything(path), kit.item(path), kit.listed()
    removal = kit.remove(path)
    assert not removal.removed
    for word in words:
        assert word in removal.why, removal.why
    assert everything(path) == files and kit.item(path) == item and kit.listed() == listed


def test_a12_2_unmerged_and_unchecked_worktrees_are_kept(tmp_path):
    kit = Kit(tmp_path)
    kit.start()
    path = kit.path()
    keep(kit, path, "not merged")
    kit.commit()
    keep(kit, path, "not merged")
    kit.integrate()
    keep(kit, path, "no integration check has passed")
    kit.check("FAIL")
    keep(kit, path, "no integration check has passed")


def replaced(tmp_path: Path, spoil: Callable[[Path], None] = lambda path: None, finish: bool = True) -> tuple[Kit, Path]:
    """A task whose first worker was stopped, and whose second attempt is merged and checked when ``finish`` is true."""
    kit = Kit(tmp_path)
    kit.start()
    path = kit.path()
    spoil(path)
    kit.stop_check()
    kit.start(retry=True)
    if finish:
        kit.commit()
        kit.integrate()
        kit.check()
    return kit, path


def test_l19_an_empty_worktree_of_a_replaced_attempt_is_removed(tmp_path):
    kit, path = replaced(tmp_path)
    write(path / ".kata" / "reports" / "T1.json", "{}\n")
    branches = kit.branches()
    removal = kit.remove(path)
    assert removal.removed and "a later attempt" in removal.why and not path.exists() and f"{path}\n" not in kit.listed()
    assert kit.branches() == branches
    assert everything(kit.dir / "diffs" / f"worktree-{kit.item(path)['id']}") == {".kata/reports/T1.json": "{}\n"}


def test_l19_a_replaced_attempt_goes_with_the_next_request(tmp_path):
    kit, path = replaced(tmp_path)
    data = kit.start("T2", tidy=True)
    assert not path.exists() and str(path) in [each["path"] for each in data["removed"]]


def own_commit(path: Path) -> None:
    write(path / "own.txt", "own\n")
    plain_git(path, "add", "-A")
    plain_git(path, "commit", "-q", "-m", "own work")


@pytest.mark.parametrize("spoil, word", [
    (lambda path: write(path / "a.txt", "unfinished\n"), "a.txt"),
    (own_commit, "not merged"),
])
def test_l19_a_replaced_attempt_with_work_in_it_is_kept(tmp_path, spoil, word):
    kit, path = replaced(tmp_path, spoil)
    keep(kit, path, word)


def test_l19_a_replaced_attempt_is_kept_until_the_later_one_is_merged_and_checked(tmp_path):
    kit, path = replaced(tmp_path, finish=False)
    keep(kit, path, "not merged")


@pytest.mark.parametrize("result", [
    {"level": "task"}, {"level": "integration", "verdict": "FAIL"}, {"level": "integration", "partial": True},
    {"level": "integration", "commit": None}, {"level": "integration", "commit": "start"}, {"level": "integration", "commit": "0" * 40},
])
def test_a12_2_only_a_passed_integration_check_of_the_merge_counts(tmp_path, result):
    kit = Kit(tmp_path)
    kit.start()
    kit.commit()
    kit.integrate()
    stored = {"verdict": "PASS", "partial": False, "commit": kit.tip(), **result}
    if stored["commit"] == "start":
        stored["commit"] = kit.plan_commit
    kit.do(lambda run: krun_record.add_result(run, stored, ""))
    keep(kit, kit.path(), "no integration check has passed")


def test_a12_2_a_moved_or_uncontained_branch_keeps_the_worktree(tmp_path):
    kit = Kit(tmp_path, landed=("T1",))
    path, tip = kit.path(), kit.attempt()["tip"]
    plain_git(path, "commit", "-q", "--allow-empty", "-m", "one more")
    keep(kit, path, "but the record says")
    moved = plain_git(path, "rev-parse", "HEAD")
    kit.do(lambda run: run.record["tasks"]["T1"]["attempts"][0].update(tip=moved))
    keep(kit, path, "does not contain its work")
    kit.do(lambda run: run.record["tasks"]["T1"]["attempts"][0].update(tip=tip))
    plain_git(path, "switch", "-q", "--detach", tip)
    plain_git(kit.repo, "branch", "-f", f"kata/{RUN_ID}/task/T1", tip)
    keep(kit, path, "not on kata/")
    plain_git(path, "switch", "-q", f"kata/{RUN_ID}/task/T1")
    assert kit.remove(path).removed


def changed_file(path: Path) -> None:
    write(path / "README.md", "changed\n")


def staged_file(path: Path) -> None:
    write(path / "new.txt", "staged\n")
    plain_git(path, "add", "new.txt")


def hidden_file(path: Path) -> None:
    plain_git(path, "update-index", "--assume-unchanged", "README.md")
    changed_file(path)


def linked_kata(path: Path) -> None:
    write(path.parents[4] / "outside" / "keep.txt", "keep\n")
    os.symlink(path.parents[4] / "outside", path / ".kata")


def linked_empty_kata(path: Path) -> None:
    (path.parents[4] / "outside").mkdir()
    os.symlink(path.parents[4] / "outside", path / ".kata")


@pytest.mark.parametrize(("spoil", "words"), [
    (changed_file, ["uncommitted or untracked", "README.md"]),
    (lambda path: (path / "README.md").unlink(), ["uncommitted or untracked", "README.md"]),
    (staged_file, ["uncommitted or untracked", "new.txt"]),
    (lambda path: write(path / "notes" / "idea.txt", "x"), ["uncommitted or untracked", "notes/idea.txt"]),
    (hidden_file, ["told not to look", "README.md"]),
    (lambda path: write(path / ".env.local", "SECRET=1\n"), ["ignored files", ".env.local"]),
    (lambda path: write(path / "logs" / "a.log", "x"), ["ignored files", "logs/a.log"]),
    (lambda path: write(path / "inner" / ".git", "gitdir: elsewhere\n"), ["inner/.git"]),
    (lambda path: write(path / ".git", "gitdir: elsewhere\n"), ["names another repository"]),
    (lambda path: write(path / ".kata" / "launched" / "7.json", "broken"), ["launcher record"]),
    pytest.param(linked_kata, [".kata"], marks=posix),
    pytest.param(linked_empty_kata, [".kata"], marks=posix),
    pytest.param(lambda path: (write(path / ".kata" / "x", ""), os.symlink("/etc/hosts", path / ".kata" / "y")), [".kata/y"], marks=posix),
], ids=["changed", "deleted", "staged", "untracked", "hidden", "env", "log", "nested", "pointer", "launcher", "linked-kata", "linked-empty-kata", "link-in-kata"])
def test_a12_2_each_unsafe_worktree_is_kept_with_its_reason(tmp_path, monkeypatch, spoil, words):
    monkeypatch.setattr(kw, "SAVED_AT_MOST", 0)  # with more than Kata saves in the record
    kit = Kit(tmp_path, landed=("T1",))
    write(kit.repo / ".git" / "info" / "exclude", ".env.local\n*.log\n.kata\n")
    spoil(kit.path())
    keep(kit, kit.path(), *words)


@posix
def test_a12_9_a_linked_kata_folder_keeps_the_worktree_also_without_a_process_check(tmp_path, monkeypatch):
    kit = Kit(tmp_path, landed=("T1",))
    write(kit.repo / ".git" / "info" / "exclude", ".kata\n")
    monkeypatch.setattr(krun_process, "can_inspect", lambda: False)
    linked_empty_kata(kit.path())
    keep(kit, kit.path(), ".kata")


def test_a12_2_a_tracked_code_map_that_was_changed_keeps_the_worktree(tmp_path):
    kit = Kit(tmp_path, files={"kata.graph.json": "{}\n"}, landed=("T1",))
    write(kit.path() / "kata.graph.json", '{"edited": true}\n')
    keep(kit, kit.path(), "kata.graph.json")


def test_l20_build_output_inside_installed_packages_is_not_listed(tmp_path):
    kit = Kit(tmp_path, landed=("T1",))
    write(kit.repo / ".git" / "info" / "exclude", "dist/\n")
    write(kit.path() / "node_modules" / "p" / "dist" / "x.js", "x")
    assert kit.remove(kit.path()).undeclared == ()


def test_a12_2_every_reason_is_named_but_never_a_content(tmp_path, monkeypatch):
    monkeypatch.setattr(kw, "SAVED_AT_MOST", 0)  # with more than Kata saves in the record
    kit = Kit(tmp_path, landed=("T1",))
    write(kit.repo / ".git" / "info" / "exclude", ".env.local\n")
    write(kit.path() / ".env.local", "SECRET=1\n")
    changed_file(kit.path())
    why = kit.remove(kit.path()).why
    assert ".env.local" in why and "README.md" in why and "SECRET" not in why


def submodule_kit(tmp_path: Path) -> Kit:
    kit = Kit(tmp_path, integration=False)
    plain_git(kit.repo, "update-index", "--add", "--cacheinfo", f"160000,{kit.plan_commit},vendor/sub")
    write(kit.repo / ".gitmodules", '[submodule "vendor/sub"]\n\tpath = vendor/sub\n\turl = ../sub\n')
    plain_git(kit.repo, "add", ".gitmodules")
    plain_git(kit.repo, "commit", "-q", "-m", "submodule")
    kit.do(lambda run: run.record["start"].update(commit=plain_git(kit.repo, "rev-parse", "HEAD")))
    kit.integration = kit.do(kw.create_integration)
    return kit


def test_l13_a_worktree_with_an_empty_submodule_folder_goes_and_one_with_content_stays(tmp_path):
    kit = submodule_kit(tmp_path)
    kit.land("T1")
    kit.land("T2")
    write(kit.path("T1") / "vendor" / "sub" / "lost.txt", "only copy\n")
    assert plain_git(kit.path("T1"), "status", "--porcelain") == ""  # Git does not see it
    keep(kit, kit.path("T1"), "submodule folder", "vendor/sub/lost.txt")
    assert kit.remove(kit.path("T2")).removed


def test_a12_3_declared_undeclared_and_unowned_build_output(tmp_path, monkeypatch):
    monkeypatch.setattr(kw, "SAVED_AT_MOST", 0)  # with more than Kata saves in the record
    tasks = {
        "T1": {"ownership": ["web/"], "build_outputs": ["web/dist/"]}, "T2": ["api/"], "T3": ["c.txt"], "T4": ["lib/dist/hand.js"],
    }
    kit = Kit(tmp_path, tasks, config={"mode": "essential", "rebuildable": ["out"]}, files={"web/a": "", "api/a": "", "lib/a": ""})
    write(kit.repo / ".git" / "info" / "exclude", "dist/\nout/\nnode_modules/\n")
    write(kit.repo / "kata.config", '{"mode": "essential", "rebuildable": ["cache"]}\n')  # an edit during the run counts for nothing
    for task in tasks:
        kit.land(task)
        write(kit.path(task) / ("web" if task == "T1" else "api" if task == "T2" else "lib") / "dist" / "x.js", "x")
        write(kit.path(task) / "out" / "x", "x")
        write(kit.path(task) / "node_modules" / "p" / "dist" / "x", "x")
    assert kit.remove(kit.path("T1")).undeclared == ()
    keep(kit, kit.path("T2"), "api/dist/")
    assert kit.remove(kit.path("T3")).undeclared == ("lib/dist",)
    keep(kit, kit.path("T4"), "lib/dist/")


def test_l20_a_folder_that_holds_only_rebuildable_files_does_not_keep_the_worktree(tmp_path):
    kit = Kit(tmp_path, landed=("T1",))
    write(kit.repo / ".git" / "info" / "exclude", "__pycache__/\ndist/*\n")
    write(kit.path() / "old_package" / "__pycache__" / "a.pyc", "x")
    write(kit.path() / "dist" / "a.js", "x")
    removal = kit.remove(kit.path())
    assert removal.removed and removal.undeclared == ("dist",)


def test_l20_a_task_that_left_the_plan_counts_as_owner_of_everything(tmp_path, monkeypatch):
    monkeypatch.setattr(kw, "SAVED_AT_MOST", 0)  # with more than Kata saves in the record
    kit = Kit(tmp_path, landed=("T1",))
    write(kit.repo / ".git" / "info" / "exclude", "dist/\n")
    write(kit.path() / "dist" / "x", "x")
    write(kit.repo / PLAN_PATH, plan_text({"T2": ["b.txt"]}))
    plain_git(kit.repo, "commit", "-q", "-am", "another plan")
    kit.do(lambda run: run.record["plan"].update(commit=plain_git(kit.repo, "rev-parse", "HEAD")))
    keep(kit, kit.path(), "dist/")


@posix
def test_a12_6_package_links_go_one_by_one_and_their_targets_stay(tmp_path):
    kit = Kit(tmp_path, {"T1": ["a.txt"], "T2": ["b.txt"]}, files=PACKAGES, integration=False)  # node_modules is not ignored here
    install_packages(kit.repo)
    installed = everything(kit.repo / "node_modules")
    kit.do(kw.create_integration)
    kit.start()
    write(kit.path() / "T1.txt", "x")
    path = kit.path()
    plain_git(path, "add", "T1.txt")
    plain_git(path, "commit", "-q", "-m", "work")
    tip = plain_git(path, "rev-parse", "HEAD")

    def commit(run: Run) -> None:
        run.record["tasks"]["T1"]["attempts"][0]["tip"] = tip
        for state in ("unverified", "verified-uncommitted", "committed"):
            krun_record.move(run, "T1", state)
    kit.do(commit)
    kit.integrate()
    kit.check()
    link = path / "node_modules" / "left-pad"
    target = os.readlink(link)
    link.unlink()
    os.symlink("/etc", link)  # no longer Kata's own link, so Git's untracked file counts
    keep(kit, path, "node_modules/left-pad")
    link.unlink()
    os.symlink(target, link)
    assert kit.remove(path).removed
    assert not path.exists() and everything(kit.repo / "node_modules") == installed
    assert str(path) not in kit.record["packages"]["links"] and kit.item(path, "links")["state"] == "removed"


@posix
def test_a12_6_a_replaced_link_in_an_ignored_folder_is_rebuildable(tmp_path):
    kit = Kit(tmp_path, {"T1": ["a.txt"]}, files={**PACKAGES, ".gitignore": ".kata/\n/INTENT.md\n/kata.config\nnode_modules/\n"}, integration=False)
    install_packages(kit.repo)
    kit.do(kw.create_integration)
    kit.land()
    outside = kit.top / "outside"
    write(outside / "keep.txt", "keep\n")
    link = kit.path() / "node_modules" / "left-pad"
    link.unlink()
    os.symlink(outside, link)
    assert kit.remove(kit.path()).removed
    assert everything(outside) == {"keep.txt": "keep\n"} and (kit.repo / "node_modules" / "left-pad" / "index.js").exists()


def test_a12_9_without_a_process_check_a_merged_worktree_is_removed(tmp_path, monkeypatch):
    kit = Kit(tmp_path, landed=("T1", "T2"))

    def never(*args, **named):
        raise krun_process.CannotInspect("not possible")
    monkeypatch.setattr(krun_process, "find_users", never)
    keep(kit, kit.path("T1"), "not possible")  # a check that fails where it is possible is a doubt
    monkeypatch.setattr(krun_process, "can_inspect", lambda: False)
    assert kit.remove(kit.path("T1")).removed
    changed_file(kit.path("T2"))
    keep(kit, kit.path("T2"), "README.md")  # only that one condition is dropped


@posix
@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root can delete everything")
def test_a12_9_a_deletion_that_fails_partway_leaves_the_item_removing(tmp_path, monkeypatch):
    kit = Kit(tmp_path, landed=("T1",))
    write(kit.repo / ".git" / "info" / "exclude", "__pycache__/\n")
    path = kit.path()
    closed = path / "__pycache__"
    write(closed / "a.pyc", "x")
    monkeypatch.setattr(krun_process, "can_inspect", lambda: False)
    closed.chmod(0o555)
    try:
        removal = kit.remove(path)
        assert not removal.removed and "still in use" in removal.why
        assert path.exists() and str(path) not in kit.listed()
        assert kit.item(path)["state"] == "removing" and "still in use" in kit.item(path)["why"]
        again = kit.remove(path)  # Git has dropped its record, so only sweep can finish
        assert not again.removed and "only a part" in again.why and closed.exists()
    finally:
        closed.chmod(0o755)


def test_a12_4_a_removal_killed_at_its_start_goes_on(tmp_path):
    kit = Kit(tmp_path, landed=("T1",))
    path = kit.path()
    number = kit.item(path)["id"]
    with pytest.raises(Stop):
        kit.do(lambda run: kw.remove(run, item_of(run, number)), deps=make_deps(fault=stop_at("remove-started")))
    assert kit.item(path)["state"] == "removing" and (path / "T1.txt").exists()
    assert kit.remove(path).removed and not path.exists()


def test_a12_4_a_removal_killed_while_git_deletes_goes_on_and_still_keeps_new_work(tmp_path):
    kit = Kit(tmp_path, landed=("T1", "T2"))
    for task in ("T1", "T2"):
        path = kit.path(task)
        kit.do(lambda run, name=str(path): krun_record.set_item(run, next(i["id"] for i in run.record["items"] if i["name"] == name), "removing"))
        (path / ".git").unlink()
        (path / "README.md").unlink()
    write(kit.path("T2") / "late.txt", "someone wrote here\n")
    assert kit.remove(kit.path("T1")).removed
    removal = kit.remove(kit.path("T2"))
    assert not removal.removed and "late.txt" in removal.why
    assert (kit.path("T2") / "late.txt").read_text() == "someone wrote here\n"


def test_section_4_a_folder_that_is_gone_only_loses_gits_record_of_it(tmp_path):
    kit = Kit(tmp_path, landed=("T1", "T2"))
    kit.start("T3")
    for task in ("T1", "T2", "T3"):
        shutil.rmtree(kit.path(task))
    assert kit.remove(kit.path("T1")) == kw.Removal(True, "its work is merged and checked", 0)
    assert str(kit.path("T1")) + "\n" not in kit.listed() + "\n" and str(kit.path("T2")) in kit.listed()  # a foreign stale record survives
    removal = kit.remove(kit.path("T3"))
    assert not removal.removed and "not merged" in removal.why
    plain_git(kit.repo, "worktree", "remove", str(kit.path("T2")))
    assert kit.remove(kit.path("T2")) == kw.Removal(True, "it was already gone", 0)
    assert kit.item(kit.path("T2"))["state"] == "removed"


def test_l5_only_recorded_worktrees_of_this_run_are_removed(tmp_path):
    kit = Kit(tmp_path)
    foreign = kit.top / "foreign"
    plain_git(kit.repo, "worktree", "add", "-q", "--detach", str(foreign))
    kit.do(lambda run: krun_record.plan_item(run, "worktree", str(foreign), "a mistake"))
    keep(kit, foreign, "Use resume")
    kit.do(lambda run: krun_record.set_item(run, run.record["items"][-1]["id"], "created"))
    keep(kit, foreign, "names no task")
    kit.start("T1")
    unknown = {**kit.item(kit.path()), "id": 99}
    assert "does not name it" in kit.do(lambda run: kw.remove(run, unknown)).why and kit.path().exists()
    with pytest.raises(ValueError, match="not a worktree"):
        kit.do(lambda run: kw.remove(run, run.record["items"][0]))


def test_l19_the_integration_worktree_goes_when_it_is_clean_and_its_evidence_is_saved(tmp_path):
    kit = Kit(tmp_path)
    path = kit.integration
    write(path / ".kata" / "RESULT.json", "{}\n")
    write(path / "DEFERRED.md", "a note\n")
    keep(kit, path, "DEFERRED.md")
    (path / "DEFERRED.md").unlink()
    plain_git(path, "commit", "-q", "--allow-empty", "-m", "someone else")
    keep(kit, path, "not at its recorded commit")
    kit.do(lambda run: run.record["integration"].update(commit=kit.tip()))
    assert kit.remove(path).removed
    assert everything(kit.dir / "diffs" / f"worktree-{kit.item(path)['id']}") == {".kata/RESULT.json": "{}\n"}
    assert f"kata/{RUN_ID}/integration" in kit.branches()


def test_l19_finished_worktrees_go_with_the_next_request(tmp_path):
    kit = Kit(tmp_path, landed=("T1", "T2"))
    write(kit.repo / ".git" / "info" / "exclude", "dist/\n")
    write(kit.path("T1") / "dist" / "x", "x")
    changed_file(kit.path("T2"))
    data = kit.start("T3", tidy=True)
    assert [(one["path"], one["undeclared"]) for one in data["removed"]] == [(str(kit.path("T1")), ["dist"])]
    assert [one["path"] for one in data["kept"]] == [str(kit.path("T2"))] and "README.md" in data["kept"][0]["why"]
    assert not kit.path("T1").exists() and kit.path("T2").exists() and kit.path("T3").exists()
    plain_git(kit.path("T2"), "restore", "README.md")
    kit.commit("T3")
    data = kit.integrate("T3", tidy=True).data
    assert [one["path"] for one in data["removed"]] == [str(kit.path("T2"))] and data["kept"] == []
    assert kit.path("T3").exists()  # merged just now, and not yet checked


def test_l7_the_merged_attempt_before_a_repair_is_removed_and_the_repair_is_not(tmp_path):
    kit = Kit(tmp_path, landed=("T1",))
    kit.start("T1", repair="a finding")
    data = kit.start("T2", tidy=True)
    assert [one["path"] for one in data["removed"]] == [str(kit.path("T1", 0))]
    assert kit.path("T1", 1).exists()


# --------------------------------------------------------------------------- #
# Throwaway worktrees (L19)
# --------------------------------------------------------------------------- #


def use_throwaway(kit: Kit, act: Callable[[Run, Path], object] = lambda run, path: None, *, commit: str | None = None, deps=None):
    def inside(run: Run):
        with kw.throwaway(run, "integration", commit or kit.plan_commit) as path:
            return act(run, path)
    return kit.do(inside, deps=deps)


@posix
def test_r_b5_a_throwaway_worktree_lies_outside_and_is_gone_afterwards(tmp_path):
    kit = Kit(tmp_path, {"T1": ["a.txt"]}, files=PACKAGES, integration=False)
    install_packages(kit.repo)
    installed, branches = everything(kit.repo), kit.branches()

    def look(run: Run, path: Path) -> Path:
        assert path == krun_env.outside_folder(kit.repo, RUN_ID, "checks", kit.deps) / "1"
        assert not path.is_relative_to(kit.repo)
        assert (path / "node_modules" / "left-pad" / "index.js").read_text() == "// left-pad\n"
        assert os.path.realpath(path / "node_modules" / "own") == str(path / "packages" / "own")
        assert plain_git(path, "rev-parse", "HEAD") == kit.plan_commit
        assert plain_git(path, "rev-parse", "--abbrev-ref", "HEAD") == "HEAD"  # on no branch
        assert kit.item(path)["state"] == "created" and kit.item(path)["why"] == "throwaway: integration"
        # what a check can leave behind
        changed_file(path)
        write(path / "new" / "file", "x")
        write(path / "nested" / ".git", "gitdir: elsewhere\n")
        write(path / "closed" / "file", "x")
        (path / "closed").chmod(0o000)
        os.symlink(kit.repo, path / "way-back")
        plain_git(path, "commit", "-q", "--allow-empty", "-m", "a signing test")
        return path
    path = krun_env.outside_folder(kit.repo, RUN_ID, "checks", kit.deps) / "1"
    try:
        assert use_throwaway(kit, look) == path
    finally:
        if (path / "closed").exists():  # otherwise pytest cannot delete it either
            (path / "closed").chmod(0o700)
    assert not os.path.lexists(path) and str(path) not in kit.listed() and kit.item(path)["state"] == "removed"
    assert everything(kit.repo) == installed and kit.branches() == branches
    assert kit.record["packages"]["links"] == {}
    assert use_throwaway(kit, lambda run, path: path.name) == "2"


def test_l19_a_throwaway_worktree_goes_after_an_error_and_the_error_stays(tmp_path):
    kit = Kit(tmp_path)

    def fails(run: Run, path: Path) -> None:
        raise Stop("in the check")
    with pytest.raises(Stop, match="in the check"):
        use_throwaway(kit, fails)
    assert kit.do(kw.leftover_throwaway) is None and "checks" not in kit.listed()

    def breaks(run: Run, path: Path) -> None:
        run.deps = SimpleNamespace(**{**vars(run.deps), "fault": lambda point: 1 / 0})
        raise Stop("first")
    with pytest.raises(Stop, match="first"):
        use_throwaway(kit, breaks)


def test_l19_a_second_throwaway_worktree_is_refused_while_one_is_recorded(tmp_path):
    kit = Kit(tmp_path)

    def again(run: Run, path: Path) -> None:
        with refused("throwaway-exists", str(path)):
            with kw.throwaway(run, "other", kit.plan_commit):
                raise AssertionError("two exist")
        assert path.exists()
    use_throwaway(kit, again)


def test_am_98_what_could_not_be_deleted_yet_does_not_stop_the_next_check(tmp_path, monkeypatch):
    kit, real = Kit(tmp_path), kw._delete_all
    monkeypatch.setattr(kw, "_delete_all", lambda root, rel: [f"{rel}/busy.dll"])
    use_throwaway(kit)
    assert kit.do(kw.leftover_throwaway)["state"] == "removing"
    with refused("throwaway-exists"):
        use_throwaway(kit)
    monkeypatch.setattr(kw, "_delete_all", real)
    use_throwaway(kit)
    assert kit.do(kw.leftover_throwaway) is None


def test_am_98_on_windows_a_deletion_is_tried_again_and_a_read_only_file_goes(tmp_path, monkeypatch):
    write(tmp_path / "top" / "sub" / "a.txt", "a")
    (tmp_path / "top" / "sub" / "a.txt").chmod(0o400)
    real, seen = kw.remove_in, []

    def busy(root, rel):
        if rel == "top/sub/a.txt":
            seen.append(os.lstat(tmp_path / rel).st_mode & 0o200)
            if len(seen) < 3:
                raise PermissionError(13, "in use")
        real(root, rel)
    monkeypatch.setattr(kw, "remove_in", busy)
    monkeypatch.setattr(kw.krun_disk, "delete_quickly", lambda folder: None)  # it met the same file, so the slow way has to do it
    monkeypatch.setattr(kw.time, "sleep", lambda seconds: None)
    assert kw._delete_all(tmp_path, "top", "posix") == ["top/sub/a.txt"] and len(seen) == 1
    assert kw._delete_all(tmp_path, "top", "nt") == [] and seen[-1] and not (tmp_path / "top").exists()


def test_am_99_on_windows_a_new_worktree_has_a_cache_folder_that_git_ignores(tmp_path):
    kit = Kit(tmp_path, integration=False)

    def on(name: str) -> Callable:
        def act(run: Run) -> bool:
            run.deps = replace(run.deps, os_name=name)  # not before the lock, which is another one on Windows
            with kw.throwaway(run, "integration", kit.plan_commit) as path:
                assert plain_git(path, "status", "--porcelain", "--untracked-files=all") == ""
                return (path / ".pytest_cache" / ".gitignore").exists()
        return act
    assert kit.do(on("nt")) and not kit.do(on("posix")) and kit.do(kw.leftover_throwaway) is None


@pytest.mark.parametrize(("point", "times", "state"), [
    ("item-planned", 1, "planned"), ("item-created", 1, "created"), ("remove-started", 1, "removing"),
])
def test_c_m3_a_leftover_throwaway_worktree_is_removed_from_every_state(tmp_path, point, times, state):
    kit = Kit(tmp_path)
    kit.start()
    with pytest.raises(Stop):
        use_throwaway(kit, lambda run, path: write(path / "made-by-the-check", "x"),
                      deps=make_deps(install_root=kit.deps.install_root, fault=stop_at(point, times)))
    left = kit.do(kw.leftover_throwaway)
    path = Path(left["name"])
    assert left["state"] == state and path.exists() is (state != "planned")
    if state != "removing":  # its removal had begun, so the next check would only end it (AM-98)
        with refused("throwaway-exists", str(path)):
            use_throwaway(kit)
    assert kit.remove(path).removed and not path.exists() and str(path) not in kit.listed()  # through remove
    assert kit.path().exists()  # the task beside it is not touched
    assert kit.do(lambda run: kw.remove_throwaway(run, left)).removed is True
    use_throwaway(kit)


def test_c_m3_a_throwaway_worktree_killed_while_git_made_it_is_removed(tmp_path):
    kit = Kit(tmp_path)
    folder = krun_env.outside_folder(kit.repo, RUN_ID, "checks", kit.deps)
    plain_git(kit.repo, "worktree", "add", "-q", "--detach", "--lock", "--reason", "initializing", str(folder / "1"))
    kit.do(lambda run: krun_record.plan_item(run, "worktree", str(folder / "1"), "throwaway: x"))
    assert kit.remove(folder / "1").removed and "checks" not in kit.listed()


def test_c_m3_only_a_throwaway_worktree_is_deleted_without_conditions(tmp_path):
    kit = Kit(tmp_path)
    kit.start()
    folder = krun_env.outside_folder(kit.repo, RUN_ID, "checks", kit.deps)
    write(folder / "copies" / "x", "x")
    write(folder / "1" / "2" / "x", "x")
    for name in (kit.path(), folder / "copies", folder / "1" / "2", folder, folder / "1"):
        def act(run: Run, name: Path = name) -> kw.Removal:
            if name == folder / "1":  # the right place, but the record does not name it
                return kw.remove_throwaway(run, {"id": 99, "type": "worktree", "name": str(name), "state": "created"})
            number = krun_record.plan_item(run, "worktree", str(name), "a mistake")
            krun_record.set_item(run, number, "created")
            return kw.remove_throwaway(run, item_of(run, number))
        assert not kit.do(act).removed
    assert kit.path().exists() and (folder / "copies" / "x").exists() and (folder / "1" / "2" / "x").exists()
    exposed = make_deps(install_root=kit.repo / "install")  # inside the project nothing counts as throwaway
    item = {"id": 1, "type": "worktree", "name": str(kit.repo / "install" / "checks" / "1"), "state": "created"}
    assert kit.do(lambda run: kw.is_throwaway(run, item), deps=exposed) is False


def test_l19_a_throwaway_worktree_that_cannot_be_deleted_stays_recorded(tmp_path, monkeypatch):
    kit = Kit(tmp_path)
    remove_in = kw.remove_in

    def stuck(root, rel):
        if rel.endswith("README.md"):
            raise PermissionError("in use")
        remove_in(root, rel)
    monkeypatch.setattr(kw, "remove_in", stuck)
    monkeypatch.setattr(kw.krun_disk, "delete_quickly", lambda folder: None)
    use_throwaway(kit)  # nothing is raised
    left = kit.do(kw.leftover_throwaway)
    assert left["state"] == "removing" and "README.md" in left["why"]
    monkeypatch.setattr(kw, "remove_in", remove_in)
    assert kit.remove(left["name"]).removed


def test_l19_a_throwaway_worktree_that_cannot_be_made_leaves_nothing(tmp_path):
    kit = Kit(tmp_path)
    for commit in ("main", "0" * 40, "--force"):
        with pytest.raises(Refusal):
            use_throwaway(kit, commit=commit)
    assert kit.do(kw.leftover_throwaway) is None and "checks" not in kit.listed()


# --------------------------------------------------------------------------- #
# Restoring the integration worktree (L14)
# --------------------------------------------------------------------------- #


def test_l14_restore_integration_saves_everything_and_never_moves_a_branch(tmp_path):
    kit = Kit(tmp_path, files={"src/a.py": "a\n", "src/b.py": "b\n", "c.txt": "c\n", "d.txt": "d\n"})
    write(kit.repo / ".git" / "info" / "exclude", "*.log\n")
    path, before, branches = kit.integration, everything(kit.integration), kit.branches()
    write(path / "src" / "a.py", "edited\n")
    (path / "src" / "b.py").unlink()
    staged_file(path)
    write(path / "c.txt", "staged version\n")
    plain_git(path, "add", "c.txt")
    write(path / "c.txt", "later version\n")
    plain_git(path, "update-index", "--assume-unchanged", "d.txt")  # hides the next edit from Git
    write(path / "d.txt", "hidden\n")
    write(path / "deep" / "er" / "note.txt", "note\n")
    write(path / "run.log", "ignored\n")
    result = kit.restore()
    assert result.exit == 0 and result.data["left"] == {} and result.data["saved"] == "diffs/restore-1"
    assert result.data["files"] == ["c.txt", "d.txt", "deep/er/note.txt", "new.txt", "src/a.py", "src/b.py"]
    assert result.data["restoredTo"] == kit.plan_commit and result.data["commit"] is None
    assert everything(path) == {**before, "run.log": "ignored\n"}
    assert plain_git(path, "status", "--porcelain") == "" and not (path / "deep").exists()
    assert kit.branches() == branches
    saved = kit.dir / "diffs"
    assert everything(saved / "restore-1") == {"new.txt": "staged\n", "deep/er/note.txt": "note\n"}
    patch, staged = ((saved / f"restore-1{ending}").read_text() for ending in (".patch", ".staged.patch"))
    for text in ("+edited", "-b", "+later version", "+hidden"):
        assert text in patch
    assert "+staged version" in staged and not (saved / "restore-1.index").exists()
    scratch = kit.top / "again"  # the saved patch really brings the edits back
    plain_git(kit.repo, "worktree", "add", "-q", "--detach", str(scratch), kit.plan_commit)
    plain_git(scratch, "apply", str(saved / "restore-1.patch"))
    assert (scratch / "d.txt").read_text() == "hidden\n" and not (scratch / "src" / "b.py").exists()


def test_l14_restoring_a_clean_worktree_saves_nothing_and_each_difference_gets_its_own_name(tmp_path):
    kit = Kit(tmp_path)
    result = kit.restore()
    assert (result.exit, result.data["saved"], result.data["files"], result.notes) == (0, None, [], ())
    for number in ("1", "2"):
        write(kit.integration / "x.txt", number)
        assert kit.restore().data["saved"] == f"diffs/restore-{number}"
    assert (kit.dir / "diffs" / "restore-1" / "x.txt").read_text() == "1"


def test_l14_restore_needs_the_integration_branch_in_its_worktree(tmp_path):
    kit = Kit(tmp_path)
    plain_git(kit.integration, "switch", "-q", "-c", "other")
    changed_file(kit.integration)
    with refused("worktree-mismatch"):
        kit.restore()
    assert (kit.integration / "README.md").read_text() == "changed\n"


def test_l12_restore_refuses_a_nested_repository(tmp_path):
    kit = Kit(tmp_path)
    changed_file(kit.integration)
    write(kit.integration / "inner" / ".git", "gitdir: elsewhere\n")
    with refused("nested-repository", "inner/.git"):
        kit.restore()
    assert (kit.integration / "README.md").read_text() == "changed\n" and not (kit.dir / "diffs").exists()


def test_l14_restore_forgets_an_unfinished_merge(tmp_path):
    kit = Kit(tmp_path)
    for task in ("T1", "T2"):
        kit.start(task)
        kit.commit(task, {"README.md": f"{task}\n"})
    kit.integrate("T1")
    kit.check()
    plain_git(kit.integration, "merge", "-q", f"kata/{RUN_ID}/task/T2", check=False)
    tip = kit.tip()
    result = kit.restore()
    assert result.exit == 0 and "README.md" in result.data["files"]
    assert plain_git(kit.integration, "status") == f"On branch kata/{RUN_ID}/integration\nnothing to commit, working tree clean"
    assert kit.tip() == tip


@posix
def test_l14_links_are_noted_and_never_followed(tmp_path):
    kit = Kit(tmp_path, {"T1": ["a.txt"]}, files={**PACKAGES, "src/a.py": "a\n"}, integration=False)
    install_packages(kit.repo)
    installed = everything(kit.repo / "node_modules")
    path = kit.do(kw.create_integration)
    outside = kit.top / "outside"
    write(outside / "a.py", "outside\n")
    (path / "src" / "a.py").unlink()
    (path / "src").rmdir()
    os.symlink(outside, path / "src")  # a tracked folder replaced by a link
    (path / "node_modules" / "left-pad").unlink()
    os.symlink(outside, path / "node_modules" / "left-pad")
    (path / "node_modules" / "own").unlink()
    result = kit.restore()
    assert result.exit == 0, result
    assert json.loads((kit.dir / "diffs" / "restore-1.links.json").read_text()) == {"node_modules/left-pad": str(outside), "src": str(outside)}
    assert (path / "src" / "a.py").read_text() == "a\n" and not (path / "src").is_symlink()
    assert everything(outside) == {"a.py": "outside\n"} and everything(kit.repo / "node_modules") == installed
    assert os.readlink(path / "node_modules" / "left-pad") == str(kit.repo / "node_modules" / "left-pad")
    assert os.readlink(path / "node_modules" / "own") == str(path / "packages" / "own")
    (path / "node_modules" / "own").unlink()
    write(path / "node_modules" / "own" / "index.js", "a real folder\n")
    result = kit.restore()  # moved out like any other untracked file, then linked again
    assert result.exit == 0 and (kit.dir / "diffs" / "restore-2" / "node_modules" / "own" / "index.js").exists()


@posix
def test_l14_right_package_links_are_left_alone(tmp_path, monkeypatch):
    kit = Kit(tmp_path, {"T1": ["a.txt"]}, files=PACKAGES, integration=False)
    install_packages(kit.repo)
    kit.do(kw.create_integration)

    def never(*args: object) -> None:
        raise AssertionError("nothing to link")
    monkeypatch.setattr(kw.package_links, "link_tree", never)
    result = kit.restore()
    assert result.exit == 0 and result.data["saved"] is None


@posix
def test_l14_a_package_link_that_cannot_come_back_is_named(tmp_path):
    ignore = {".gitignore": ".kata/\n/INTENT.md\n/kata.config\nnode_modules/\n"}
    kit = Kit(tmp_path, {"T1": ["a.txt"]}, files={**PACKAGES, **ignore}, integration=False)
    install_packages(kit.repo)
    path = kit.do(kw.create_integration)
    (path / "node_modules" / "left-pad").unlink()
    os.symlink("/etc", path / "node_modules" / "left-pad")  # Git ignores it, but the recorded link is known
    assert kit.restore().exit == 0
    assert json.loads((kit.dir / "diffs" / "restore-1.links.json").read_text()) == {"node_modules/left-pad": "/etc"}
    (path / "node_modules" / "left-pad").unlink()
    write(path / "node_modules" / "left-pad" / "index.js", "planted\n")
    result = kit.restore()
    assert result.exit == 1 and result.data["left"] == {"integration": ["node_modules/left-pad"]}


def test_l13_files_in_a_submodule_folder_are_moved_out(tmp_path):
    kit = submodule_kit(tmp_path)
    write(kit.integration / "vendor" / "sub" / "deep" / "x.txt", "x\n")
    (kit.integration / "vendor" / "sub" / "empty").mkdir()
    result = kit.restore()
    assert result.exit == 0 and "vendor/sub/deep/x.txt" in result.data["files"]
    assert list((kit.integration / "vendor" / "sub").iterdir()) == []
    assert (kit.dir / "diffs" / "restore-1" / "vendor" / "sub" / "deep" / "x.txt").read_text() == "x\n"


@posix
@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root can read everything")
def test_l14_a_file_that_cannot_be_saved_stops_the_restore_before_any_change(tmp_path):
    kit = Kit(tmp_path)
    changed_file(kit.integration)
    write(kit.integration / "closed.txt", "x")
    (kit.integration / "closed.txt").chmod(0o000)
    with refused("file-unreadable", "closed.txt"):
        kit.restore()
    assert (kit.integration / "README.md").read_text() == "changed\n" and (kit.integration / "closed.txt").exists()


def judged(kit: Kit) -> int:
    """A real evaluator fingerprint of T12, open, with evidence in the integration worktree."""
    write(kit.integration / ".kata" / "RESULT.json", "before\n")
    kit.do(lambda run: krun_fingerprint.copy_main(run, krun_fingerprint.measure_main(run.repo)))
    return kit.do(krun_fingerprint.take, "evaluator")


def spoiled(kit: Kit) -> int:
    """The same after a judge that changed the worktree and the evidence. Kata closed it as void."""
    number = judged(kit)
    changed_file(kit.integration)
    write(kit.integration / "new.txt", "new\n")
    write(kit.integration / ".kata" / "RESULT.json", "edited\n")
    assert set(kit.do(krun_fingerprint.settle, number).changed) == {"integration", "evidence"}
    return number


def test_l14_restore_with_a_fingerprint_brings_back_worktree_and_evidence(tmp_path):
    kit = Kit(tmp_path)
    number = spoiled(kit)
    result = kit.restore(number)
    assert result.data["left"] == {} and result.exit == 0
    assert (kit.integration / ".kata" / "RESULT.json").read_text() == "before\n"
    assert plain_git(kit.integration, "status", "--porcelain") == ""
    again = kit.do(krun_fingerprint.take, "evaluator")
    assert kit.do(krun_fingerprint.settle, again).matched


def test_l14_what_still_differs_from_the_fingerprint_is_named(tmp_path, monkeypatch):
    kit = Kit(tmp_path)
    number = spoiled(kit)

    def restore_evidence(run: Run, n: int) -> None:
        raise Refusal("not-restored", "still different", ("RESULT.json",))
    monkeypatch.setattr(krun_fingerprint, "restore_evidence", restore_evidence)
    result = kit.restore(number)
    assert result.data["left"] == {"fingerprint": ["RESULT.json"]} and result.exit == 1
    assert "Nothing may be judged" in " ".join(result.notes)


def test_l14_restore_with_a_fingerprint_that_cannot_be_used_changes_nothing(tmp_path):
    kit = Kit(tmp_path)
    number = judged(kit)
    changed_file(kit.integration)
    with refused("no-fingerprint"):
        kit.restore(number + 1)
    with refused("not-void"):
        kit.restore(number)
    place = kit.dir / "fingerprints" / f"{number}.json"
    write(place, json.dumps({**json.loads(place.read_text(encoding="utf-8")), "commit": "0" * 40}))
    with refused("other-commit"):
        kit.restore(number)
    assert (kit.integration / "README.md").read_text() == "changed\n"
