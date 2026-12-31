"""Tests for krun_resume (plan task T17).

``classify`` and ``gaps`` are asked with made-up records and snapshots. Every repair also runs against real Git, after the
command that leaves such a state was killed at the point in question.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
from argparse import Namespace
from collections.abc import Callable
from pathlib import Path

import pytest
from krun_runkit import PLAN_PATH, RUN_ID, SESSION, plan_text
from krun_testkit import NOW, make_deps, plain_git
from test_krun_sweep import leave_throwaway, outside, runs_in
from test_krun_worktree import (  # noqa: F401 - two of them are fixtures
    Kit,
    Stop,
    everything,
    nothing_runs,
    ready_folder,
    refused,
    stop_at,
    write,
)

import krun_env
import krun_fingerprint
import krun_plan
import krun_process
import krun_pushblock
import krun_record
import krun_resume
import krun_worktree as kw
from krun_env import OpResult, Question, Refusal
from krun_record import Run, open_run
from krun_resume import Commit, GitState, classify, gaps, run_steps

ONE = {"T1": ["a.txt"]}
TWO = {"T1": ["a.txt"], "T2": {"ownership": ["b.txt"], "depends_on": ["T1"]}}
WORDS = "yes, it has ended and its programs are gone"
BASE, TIP, MERGE, OTHER, TREE = ("0" * 40, "1" * 40, "2" * 40, "3" * 40, "4" * 40)
BRANCH, INTEGRATION = f"kata/{RUN_ID}/task/T1", f"kata/{RUN_ID}/integration"


@pytest.fixture(autouse=True)
def no_host(monkeypatch) -> None:
    """The host in which these tests happen to run says nothing."""
    for name in ("CODEX_THREAD_ID", "CODEX_SESSION_ID", "CLAUDE_CODE_SESSION_ID"):
        monkeypatch.delenv(name, raising=False)


# --------------------------------------------------------------------------- #
# Helpers for real runs
# --------------------------------------------------------------------------- #


def resume(kit: Kit, *, session: str | None = SESSION, confirms: str | None = None, deps: krun_env.Deps | None = None) -> OpResult:
    with open_run(kit.repo, RUN_ID, session, write=True, op="resume", deps=deps or kit.deps) as run:
        return krun_resume.op_resume(run, Namespace(operator_confirms=confirms))


def status(kit: Kit, session: str | None = SESSION) -> OpResult:
    with open_run(kit.repo, RUN_ID, session, write=False, op="status", deps=kit.deps) as run:
        return krun_resume.op_status(run, Namespace())


def killed(kit: Kit, act: Callable, point: str, times: int = 1) -> None:
    """``act(deps)`` ends at a fault point, as if its process had been killed there."""
    with pytest.raises(Stop):
        act(make_deps(install_root=kit.top / "install", fault=stop_at(point, times)))


def lock_session(kit: Kit) -> str | None:
    return krun_record.locks(kit.repo)[0]["session"]


def everything_of(kit: Kit) -> tuple:
    record = {path.relative_to(kit.dir).as_posix(): path.read_bytes() for path in kit.dir.rglob("*") if path.is_file()}
    return record, everything(kit.repo), kit.branches(), kit.listed(), krun_record.locks(kit.repo)


def checked(kit: Kit, task: str = "T1") -> tuple[str, str]:
    """Work, check and stage it, as ``task-commit`` does before it commits. Returns the tree and the message."""
    path, attempt = kit.path(task), kit.attempt(task)
    write(path / f"{task}.txt", "work\n")
    plain_git(path, "add", "-A")
    tree = plain_git(path, "write-tree")

    def act(run: Run) -> None:
        number = krun_record.add_result(run, {"level": "task", "task": task, "verdict": "PASS"}, "")
        run.record["tasks"][task]["attempts"][-1].update(tree=tree, result=number, stop="reported")
        krun_record.move(run, task, "unverified")
        krun_record.move(run, task, "verified-uncommitted")
    kit.do(act)
    return tree, f"work\n\nKata-Run: {RUN_ID}\nKata-Kind: task\nKata-Attempt: {task}#{attempt['n']}\n"


# --------------------------------------------------------------------------- #
# classify: nine states (A4.2), pure
# --------------------------------------------------------------------------- #


def made_up(state: str = "not-started", *, host: str = "codex", worker: str | None = None, check: str = "none", **attempt: object) -> dict:
    """A record with one task in ``state``. ``attempt`` changes the fields of its newest attempt."""
    merged = state.startswith("merged-")
    tip = TIP if merged or state == "committed" else None
    last = {"n": 1, "branch": BRANCH, "path": "/w/T1", "base": BASE, "session": SESSION, "worker": worker or f"{host}-native", "repair": None,
            "tip": tip, "tree": TREE if state == "verified-uncommitted" else None, "result": 1 if state == "verified-uncommitted" else None,
            "mergedAs": MERGE if merged else None, "stop": "none" if state == "running" else "reported", **attempt}
    tasks = {} if state == "not-started" else {"T1": {"state": state, "attempts": [last]}}
    if state == "parked":
        tasks["T1"].update(parkedFrom="unverified", question=1)
    return {
        "runId": RUN_ID, "host": host, "codexBuilds": host == "codex", "sessions": [{"id": SESSION, "from": NOW.isoformat()}],
        "integration": {"branch": INTEGRATION, "path": "/w/integration", "commit": MERGE if merged else BASE, "check": check},
        "plan": {"path": PLAN_PATH, "commit": BASE, "sha256": "x"}, "nextPlan": None, "earlierPlans": [], "startingCheck": {"done": True}, "items": [],
        "questions": [{"id": 1, "scope": "task", "task": "T1", "text": "Which one?", "options": [], "answer": None}] if state == "parked" else [],
        "tasks": tasks,
    }


def fits(record: dict, tasks: dict = TWO, **more: object) -> GitState:
    """A repository that agrees with the record."""
    known = {f"refs/heads/{INTEGRATION}": record["integration"]["commit"]}
    folders = {record["integration"]["path"]}
    for entry in record["tasks"].values():
        for attempt in entry["attempts"]:
            known[f"refs/heads/{attempt['branch']}"] = attempt["tip"] or attempt["base"]
            folders.add(attempt["path"])
    plan = krun_plan.parse_plan(plan_text(tasks), PLAN_PATH, BASE, codex_builds=True)
    return GitState(**{"refs": known, "folders": frozenset(folders), "plan": plan, "passed": frozenset({1}), **more})


@pytest.mark.parametrize(("state", "check", "step"), [
    ("not-started", "none", "krun task-start --task T1`"),
    ("running", "none", "Leave it alone while its worker is at work in /w/T1"),
    ("parked", "none", "Ask the operator question 1: Which one? Then run `krun answer --id 1"),
    ("unverified", "none", "krun task-commit --task T1"),
    ("verified-uncommitted", "none", "krun task-commit --task T1"),
    ("committed", "none", "krun integrate --task T1"),
    ("merged-check-pending", "pending", "krun integration-check"),
    ("merged-check-failed", "failed", "krun task-start --task T1 --repair"),
    ("merged-and-checked", "passed", "Nothing. It is merged and checked"),
])
def test_a4_2_each_state_has_its_next_step(state, check, step):
    record = made_up(state, check=check)
    git, before = fits(record), copy.deepcopy(record)
    found = classify(record, git)
    assert list(found) == ["T1", "T2"] and found["T1"].state == state
    assert step in found["T1"].next and found["T1"].agrees and not found["T1"].resume and gaps(record, git) == []
    assert record == before  # pure


def test_a4_2_the_states_are_those_of_the_record():
    assert set(krun_record.STATES) == {"not-started", "running", "parked", "unverified", "verified-uncommitted", "committed",
                                       "merged-check-pending", "merged-check-failed", "merged-and-checked"}


@pytest.mark.parametrize("state", ["merged-check-pending", "merged-check-failed", "merged-and-checked", "committed"])
def test_a4_2_finished_work_is_never_told_to_run_again(state):
    for new_session in (False, True):
        step = classify(made_up(state), fits(made_up(state)), new_session=new_session)["T1"].next
        assert "--retry" not in step and "--continue" not in step
        assert "task-start" not in step or "--repair" in step


def test_a4_2_unverified_work_goes_on_here_and_starts_again_elsewhere():
    record = made_up("unverified")
    here = classify(record, fits(record))["T1"].next
    assert "task-commit" in here and "--continue" in here
    elsewhere = classify(record, fits(record), new_session=True)["T1"].next
    assert "kept in /w/T1" in elsewhere and "--retry" in elsewhere and "--continue" not in elsewhere
    record["sessions"].append({"id": "session-2", "from": NOW.isoformat()})  # after resume the attempt is still one of the old session
    assert classify(record, fits(record))["T1"].next == elsewhere
    stopped = made_up("unverified", stop="confirmed")
    assert "--retry" in classify(stopped, fits(stopped))["T1"].next


def test_a4_2_a_running_or_parked_worker_of_another_session_needs_resume_first():
    running, parked = made_up("running"), made_up("parked")
    parked["tasks"]["T1"]["parkedFrom"] = "running"
    for record in (running, parked):
        found = classify(record, fits(record), new_session=True)["T1"]
        assert found.resume and "krun resume --operator-confirms" in found.next
        assert not classify(record, fits(record))["T1"].resume
    parked["tasks"]["T1"]["parkedFrom"] = "unverified"
    assert "Which one?" in classify(parked, fits(parked), new_session=True)["T1"].next


def test_a4_2_what_a_task_waits_for_is_named():
    record = made_up("committed", check="pending")
    found = classify(record, fits(record))
    assert "waits until the integration check has passed" in found["T1"].next and "krun integration-check" in found["T1"].next
    assert found["T2"].next == "It waits until these are merged and checked: T1 (committed)."
    record["integration"]["check"] = "failed"
    assert "waits, because the integration check failed" in classify(record, fits(record))["T2"].next
    assert "integrate" not in classify(record, fits(record))["T1"].next
    record["tasks"]["T1"]["attempts"][-1]["repair"] = {"reason": "r", "whileFailed": True}  # only this may be merged now
    assert classify(record, fits(record))["T1"].next == "Run `krun integrate --task T1`."


def test_a4_2_an_open_repair_is_judged_by_its_newest_attempt():
    record = made_up("merged-and-checked", check="passed")
    entry = record["tasks"]["T1"]
    entry["attempts"].append({**entry["attempts"][0], "n": 2, "branch": f"{BRANCH}-attempt2", "path": "/w/T1-attempt2", "base": MERGE, "tip": None,
                              "mergedAs": None, "stop": "confirmed", "repair": {"reason": "r", "whileFailed": False}})
    entry["state"] = "unverified"
    record["integration"]["check"] = "failed"
    found = classify(record, fits(record), new_session=True)["T1"]
    assert found.state == "unverified" and "/w/T1-attempt2" in found.next and "--retry" in found.next and "waits" not in found.next


def test_l32_the_steps_on_claude_code_name_its_own_commands():
    own, codex = made_up("unverified", host="claude"), made_up("verified-uncommitted", host="claude", worker="codex-exec")
    step = classify(own, fits(own))["T1"].next
    assert "krun record-check --level task" in step and "krun record-commit --kind task" in step and "task-commit" not in step
    step = classify(codex, fits(codex))["T1"].next
    assert "krun record-check --level task" in step and "krun task-commit" in step
    merged = made_up("merged-check-pending", host="claude", check="pending")
    assert "krun record-check --level integration" in classify(merged, fits(merged))["T1"].next


def test_a4_2_a_task_that_the_plan_dropped_is_not_started():
    record = made_up("unverified")
    record["tasks"]["T9"] = record["tasks"].pop("T1")
    record["tasks"]["T9"]["state"] = "not-started"
    assert "no longer has this task" in classify(record, fits(record))["T9"].next


# --------------------------------------------------------------------------- #
# gaps: what counts as Kata's own commit, pure
# --------------------------------------------------------------------------- #


def task_message(run: str = RUN_ID, kind: str = "task", attempt: str = "T1#1") -> str:
    return f"text\n\nKata-Run: {run}\nKata-Kind: {kind}\nKata-Attempt: {attempt}\n"


GOOD = Commit((BASE,), TREE, task_message())


@pytest.mark.parametrize(("commit", "passed", "kind"), [
    (GOOD, {1}, "commit-made"),
    (GOOD, set(), "branch-moved"),
    (Commit((BASE,), OTHER, task_message()), {1}, "branch-moved"),
    (Commit((OTHER,), TREE, task_message()), {1}, "branch-moved"),
    (Commit((BASE, OTHER), TREE, task_message()), {1}, "branch-moved"),
    (Commit((BASE,), TREE, task_message(run="20260102-other-0a1b")), {1}, "branch-moved"),
    (Commit((BASE,), TREE, task_message(kind="merge")), {1}, "branch-moved"),
    (Commit((BASE,), TREE, task_message(attempt="T1#2")), {1}, "branch-moved"),
    (Commit((BASE,), TREE, task_message(attempt="T2#1")), {1}, "branch-moved"),
    (Commit((BASE,), TREE, task_message() + "\nmore text\n"), {1}, "branch-moved"),
    (Commit((BASE,), TREE, "work\n"), {1}, "branch-moved"),
])
def test_a4_1_only_a_commit_with_every_mark_of_the_stopped_command_is_taken_over(commit, passed, kind):
    record = made_up("verified-uncommitted")
    git = fits(record, passed=frozenset(passed), commits={TIP: commit})
    git.refs[f"refs/heads/{BRANCH}"] = TIP
    assert [gap.kind for gap in gaps(record, git)] == [kind]
    found = classify(record, git)["T1"]
    assert not found.agrees and found.resume == (kind == "commit-made")
    if kind == "branch-moved":
        assert TIP in found.problems[0] and "Show the operator" in found.next


@pytest.mark.parametrize("state", ["running", "unverified", "committed"])
def test_a4_1_a_commit_that_no_check_preceded_is_never_taken_over(state):
    record = made_up(state, tree=TREE, result=1)
    git = fits(record, commits={OTHER: GOOD})
    git.refs[f"refs/heads/{BRANCH}"] = OTHER
    assert [gap.kind for gap in gaps(record, git)] == ["branch-moved"]


def merge_message(task: str = "T1") -> str:
    return f"Merge\n\nKata-Run: {RUN_ID}\nKata-Kind: merge\nKata-Task: {task}\n"


@pytest.mark.parametrize(("state", "commit", "kind"), [
    ("committed", Commit((BASE, TIP), TREE, merge_message()), "merge-made"),
    ("verified-uncommitted", Commit((BASE, TIP), TREE, merge_message()), "integration-moved"),
    ("committed", Commit((BASE, OTHER), TREE, merge_message()), "integration-moved"),
    ("committed", Commit((OTHER, TIP), TREE, merge_message()), "integration-moved"),
    ("committed", Commit((BASE, TIP), TREE, merge_message("T2")), "integration-moved"),
    ("committed", Commit((BASE, TIP), TREE, "Merge\n"), "integration-moved"),
    ("committed", Commit((BASE,), TREE, f"x\n\nKata-Run: {RUN_ID}\nKata-Kind: closeout\n"), "integration-moved"),  # Kata stored no such message
])
def test_a4_1_only_the_merge_of_committed_work_is_taken_over(state, commit, kind):
    record = made_up(state)
    git = fits(record, commits={MERGE: commit})
    git.refs[f"refs/heads/{INTEGRATION}"] = MERGE
    assert [gap.kind for gap in gaps(record, git)] == [kind]
    if kind == "integration-moved":
        assert any(MERGE in step and BASE in step for step in run_steps(record, git))


def test_a4_1_a_merge_of_work_that_waits_for_an_answer_is_not_taken_over():
    record = made_up("parked", tip=TIP)
    record["tasks"]["T1"]["parkedFrom"] = "committed"
    git = fits(record, commits={MERGE: Commit((BASE, TIP), TREE, merge_message())})
    git.refs[f"refs/heads/{INTEGRATION}"] = MERGE
    assert [gap.kind for gap in gaps(record, git)] == ["integration-moved"]


def test_l32_on_claude_code_a_new_conductor_commit_is_registered_and_not_guessed():
    record = made_up("committed", host="claude")
    git = fits(record, commits={MERGE: Commit((BASE,), TREE, f"x\n\nKata-Run: {RUN_ID}\nKata-Kind: freeze\n")})
    git.refs[f"refs/heads/{INTEGRATION}"] = MERGE
    [gap] = gaps(record, git)
    assert gap.kind == "unregistered" and not gap.repairable and f"krun record-commit --kind freeze --commit {MERGE}" in gap.text
    worker = made_up("running", host="claude")
    git = fits(worker, commits={TIP: Commit((BASE,), TREE, "x\n")})
    git.refs[f"refs/heads/{BRANCH}"] = TIP
    assert gaps(worker, git) == []  # its workers commit by themselves


# --------------------------------------------------------------------------- #
# The crash rows of section 4, with real Git (A4.1)
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("times", [1, 2])
def test_a4_1_killed_between_planned_and_made(tmp_path, times):
    kit = Kit(tmp_path, ONE)
    killed(kit, lambda deps: kit.start(deps=deps), "item-planned", times)
    assert status(kit).data["tasks"]["T1"]["next"].startswith("Run `krun resume` first")
    data = resume(kit).data
    assert "It was not made, so it was dropped" in data["repaired"][0]
    assert {item["state"] for item in kit.record["items"][2:]} == {"removed"}
    assert "--retry" in data["tasks"]["T1"]["next"] and "no worktree and no worker" in data["tasks"]["T1"]["next"]
    assert kit.stop_check().exit == 0  # the step that it names works
    assert kit.start(retry=True)["attempt"] == 2


def test_a4_1_killed_between_made_and_created(tmp_path):
    kit = Kit(tmp_path, ONE)
    killed(kit, lambda deps: kit.start(deps=deps), "item-created", 1)
    [branch] = [item for item in kit.record["items"] if item["name"] == kit.attempt()["branch"]]
    assert branch["state"] == "planned" and kit.item(kit.path())["state"] == "created"
    data = resume(kit).data
    assert "It exists, so it is recorded now" in data["repaired"][0] and data["problems"] == []
    assert kit.item(kit.attempt()["branch"], "branch")["state"] == "created"
    assert kit.state() == "running"  # in the same session a running task is left alone


def test_a4_1_a_folder_of_someone_else_never_becomes_katas(tmp_path):
    kit = Kit(tmp_path, ONE)
    killed(kit, lambda deps: kit.start(deps=deps), "item-planned", 2)
    write(kit.path() / "mine.txt", "mine\n")
    resume(kit)
    assert kit.item(kit.path())["state"] == "removed" and (kit.path() / "mine.txt").exists()


def test_a4_1_killed_between_commit_and_record(tmp_path):
    kit = Kit(tmp_path, ONE)
    kit.start()
    _, message = checked(kit)
    plain_git(kit.path(), "commit", "-q", "-m", message)
    tip = plain_git(kit.path(), "rev-parse", "HEAD")
    result = resume(kit)
    assert (kit.state(), kit.attempt()["tip"]) == ("committed", tip)
    assert result.data["commit"] == tip and result.data["files"] == ["T1.txt"]  # so that the action log explains it
    assert result.data["tasks"]["T1"]["next"] == "Run `krun integrate --task T1`." and result.data["problems"] == []
    kit.integrate()


def test_a4_1_any_other_tip_is_reported_and_kept(tmp_path):
    kit = Kit(tmp_path, ONE)
    kit.start()
    checked(kit)
    plain_git(kit.path(), "commit", "-q", "-m", "somebody else")
    tip, before = plain_git(kit.path(), "rev-parse", "HEAD"), everything(kit.path())
    result = resume(kit)
    assert kit.state() == "verified-uncommitted" and kit.attempt()["tip"] is None and result.data["commit"] is None
    assert tip in result.data["problems"][0] and any(tip in note for note in result.notes)
    assert kit.branches()[kit.attempt()["branch"]] == tip and everything(kit.path()) == before


def test_a4_1_killed_during_a_merge(tmp_path):
    kit = Kit(tmp_path, ONE)
    kit.start()
    tip = kit.commit()
    plain_git(kit.integration, "merge", "--no-ff", "--no-commit", tip)
    assert (kit.integration / "T1.txt").exists()
    result = resume(kit)
    assert "a merge was stopped halfway" in result.data["repaired"][0]
    assert not (kit.integration / "T1.txt").exists() and kit.tip() == kit.plan_commit and kit.state() == "committed"
    assert "krun integrate" in result.data["tasks"]["T1"]["next"]
    kit.integrate()  # redone
    assert kit.state() == "merged-check-pending"


def test_a4_1_killed_between_merge_and_record(tmp_path):
    kit = Kit(tmp_path, ONE)
    kit.start()
    kit.commit()
    killed(kit, lambda deps: kit.integrate(deps=deps), "merge-made")
    merge = kit.tip()
    assert kit.state() == "committed" and kit.record["integration"]["commit"] == kit.plan_commit != merge
    result = resume(kit)
    known = kit.record["integration"]
    assert (kit.state(), kit.attempt()["mergedAs"], known["commit"], known["check"]) == ("merged-check-pending", merge, merge, "pending")
    assert result.data["commit"] == merge and result.data["files"] == ["T1.txt"]
    assert kit.tip() == merge  # merged once
    kit.check()
    assert kit.state() == "merged-and-checked"


def test_c_m3_a4_1_killed_while_a_check_runs(tmp_path, monkeypatch):
    kit = Kit(tmp_path, ONE)
    kit.start()
    write(kit.path() / "a.txt", "work\n")
    path, before = leave_throwaway(kit, monkeypatch), everything(kit.path())
    result = resume(kit)
    assert "a stopped check left its worktree" in result.data["repaired"][0]
    assert not path.exists() and str(path) not in kit.listed() and kit.item(path)["state"] == "removed"
    assert everything(kit.path()) == before and kit.state() == "running" and kit.integration.exists()


def test_a12_10_a_leftover_that_cannot_be_deleted_is_reported_and_resume_ends(tmp_path, monkeypatch):
    kit = Kit(tmp_path, ONE)
    leave_throwaway(kit, monkeypatch)
    monkeypatch.setattr(kw, "_delete_all", lambda root, rel: [f"{rel}/busy.dll"])
    result = resume(kit, session="session-2", confirms=WORDS)
    assert any("busy.dll" in note for note in result.notes) and result.data["repaired"] == []
    assert lock_session(kit) == "session-2"


def test_a12_8_only_the_record_of_its_own_half_removed_worktree_is_cleared(tmp_path):
    kit = Kit(tmp_path, ONE, landed=("T1",))
    path, foreign = kit.path(), kit.top / "foreign"
    plain_git(kit.repo, "worktree", "add", "-q", "--detach", str(foreign))
    number = kit.item(path)["id"]
    kit.do(lambda run: krun_record.set_item(run, number, "removing"))
    shutil.rmtree(foreign)
    shutil.rmtree(path)
    assert str(path) in kit.listed() and str(foreign) in kit.listed()
    result = resume(kit)
    assert "Only that record was cleared" in result.data["repaired"][0]
    assert str(path) not in kit.listed() and kit.item(path)["state"] == "removed"
    assert str(foreign) in kit.listed()  # another missing worktree is none of our business


def test_a4_1_a_half_removed_folder_is_left_for_the_sweep(tmp_path):
    kit = Kit(tmp_path, ONE, landed=("T1",))
    number = kit.item(kit.path())["id"]
    kit.do(lambda run: krun_record.set_item(run, number, "removing"))
    result = resume(kit)
    assert kit.path().exists() and any("krun sweep" in step for step in result.data["next"])


def test_a4_1_checked_work_whose_worktree_is_gone_needs_a_new_attempt(tmp_path):
    kit = Kit(tmp_path, ONE)
    kit.start()
    checked(kit)
    shutil.rmtree(kit.path())
    result = resume(kit)
    assert kit.state() == "unverified" and "needs a new attempt" in result.data["repaired"][0]
    assert "stop-check" in result.data["tasks"]["T1"]["next"] and "--retry" in result.data["tasks"]["T1"]["next"]


@pytest.mark.parametrize("kind", ["freeze", "contract", "closeout"])
def test_a4_1_killed_after_a_commit_of_the_conductor(tmp_path, kind):
    kit = Kit(tmp_path, TWO, landed=("T1",))
    kit.start("T2")
    kit.commit("T2")
    old = kit.record["integration"]["commit"]
    trailers = f"Kata-Run: {RUN_ID}\nKata-Kind: {kind}\n"
    if kind == "contract":
        write(kit.integration / PLAN_PATH, plan_text({**TWO, "T3": ["c.txt"]}))
        trailers += "Kata-Supersede: c@01234567\nKata-Invalidated: T1\n"
    elif kind == "freeze":
        kit.do(lambda run: run.record["plan"].update(commit=None))
    message = f"text\n\n{trailers}"
    write(kit.integration / "docs.md", "x\n")
    plain_git(kit.integration, "add", "-A")
    plain_git(kit.integration, "commit", "-q", "-m", message)
    tip = kit.tip()
    result = resume(kit)  # a commit whose message Kata did not store is not its own
    assert kit.record["integration"]["commit"] == old and result.data["commit"] is None and tip in " ".join(result.data["problems"])
    write(kit.dir / "messages" / "1", message)
    result = resume(kit)
    assert kit.record["integration"]["commit"] == tip == result.data["commit"] and result.data["problems"] == []
    assert kit.record["plan"]["commit"] == (kit.plan_commit if kind == "closeout" else tip)
    assert (kit.state("T1"), kit.state("T2")) == ("not-started" if kind == "contract" else "merged-and-checked", "committed")


def test_a4_1_a_contract_commit_that_cannot_be_applied_whole_changes_nothing(tmp_path):
    kit = Kit(tmp_path, TWO, landed=("T1",))
    kit.start("T2")  # its worker was not stopped, so it cannot be set back
    before = kit.record
    message = f"text\n\nKata-Run: {RUN_ID}\nKata-Kind: contract\nKata-Supersede: c@01234567\nKata-Invalidated: T1\nKata-Invalidated: T2\n"
    plain_git(kit.integration, "commit", "-q", "--allow-empty", "-m", message)
    write(kit.dir / "messages" / "1", message)
    result = resume(kit)
    assert any("must be stopped first" in note for note in result.notes) and result.data["commit"] is None
    assert kit.record == before


def test_a4_1_a_freeze_commit_with_another_plan_is_not_taken_over(tmp_path):
    kit = Kit(tmp_path, ONE)
    kit.do(lambda run: run.record["plan"].update(commit=None))
    before = kit.record
    message = f"text\n\nKata-Run: {RUN_ID}\nKata-Kind: freeze\n"
    write(kit.integration / PLAN_PATH, plan_text(TWO))
    plain_git(kit.integration, "commit", "-q", "-am", message)
    write(kit.dir / "messages" / "1", message)
    result = resume(kit)
    assert any("not the one that start-checks checked" in note for note in result.notes) and result.data["commit"] is None
    assert kit.record == before


def test_a4_1_killed_during_begin_the_run_is_closed_and_begun_again(tmp_path):
    kit = Kit(tmp_path, ONE, integration=False)
    killed(kit, lambda deps: kit.do(kw.create_integration, deps=deps), "item-planned", 2)
    assert kit.record["integration"]["path"]
    data = resume(kit).data
    assert len(data["next"]) == 1 and "close-old" in data["next"][0] and "begin again" in data["next"][0]


@pytest.mark.parametrize("times", [1, 2, 3, 4])
def test_a4_1_resume_itself_can_be_killed(tmp_path, monkeypatch, times):
    kit = Kit(tmp_path, ONE)
    kit.start()
    write(kit.path() / "a.txt", "work\n")
    leave_throwaway(kit, monkeypatch)
    try:
        killed(kit, lambda deps: resume(kit, session="session-2", confirms=WORDS, deps=deps), "record-saved", times)
    except pytest.fail.Exception:
        assert times == 4  # it was done before
    resume(kit, session="session-2", confirms=WORDS)
    assert kit.state() == "unverified" and lock_session(kit) == "session-2"
    assert [session["id"] for session in kit.record["sessions"]] == [SESSION, "session-2"]
    assert (kit.path() / "a.txt").read_text() == "work\n"


# --------------------------------------------------------------------------- #
# Another session (A4.3, A4.7, B-B11)
# --------------------------------------------------------------------------- #


def test_a4_3_another_session_is_refused_until_it_resumed(tmp_path):
    kit = Kit(tmp_path, ONE)
    before = everything_of(kit)
    with refused("other-session"):
        kit.do(kw.op_task_start, Namespace(task="T1"), session="session-2")
    with pytest.raises(Question) as asked:
        resume(kit, session="session-2")
    assert asked.value.code == "confirm-resume" and asked.value.exit == 3
    for words in ("", "  "):
        with refused("no-answer"):
            resume(kit, session="session-2", confirms=words)
    assert everything_of(kit) == before
    result = resume(kit, session="session-2", confirms=WORDS)
    assert (result.data["session"], result.data["processCheck"], lock_session(kit)) == ("new", "confirmed", "session-2")
    last = kit.record["sessions"][-1]
    assert (last["id"], last["confirmed"], last["processCheck"]) == ("session-2", WORDS, "confirmed")
    with refused("other-session"):
        kit.do(lambda run: None)
    kit.do(lambda run: None, session="session-2")


def test_l9_a_running_task_is_unverified_in_the_new_session_and_its_work_stays(tmp_path):
    kit = Kit(tmp_path, ONE)
    kit.start()
    write(kit.path() / "a.txt", "half\n")
    result = resume(kit, session="session-2", confirms=WORDS)
    assert (kit.state(), kit.attempt()["stop"], result.data["stopped"]) == ("unverified", "confirmed", ["T1"])
    step = result.data["tasks"]["T1"]["next"]
    assert str(kit.path()) in step and "--retry" in step and (kit.path() / "a.txt").read_text() == "half\n"
    old = kit.path()
    data = kit.do(kw.op_task_start, Namespace(**{"task": "T1", "retry": True, "continue": False, "repair": None, "worker": None,
                                                "also_remove_finished": False}), session="session-2").data
    assert data["path"] != str(old) and (old / "a.txt").exists()


def test_b_b11_a_task_parked_while_it_ran_is_unverified_after_its_answer(tmp_path):
    kit = Kit(tmp_path, ONE)
    kit.start()
    kit.do(lambda run: krun_record.ask(run, "task", "Which one?", task="T1"))
    resume(kit)
    assert kit.record["tasks"]["T1"]["parkedFrom"] == "running"  # the same session still has its worker
    result = resume(kit, session="session-2", confirms=WORDS)
    assert (kit.state(), kit.record["tasks"]["T1"]["parkedFrom"], result.data["stopped"]) == ("parked", "unverified", ["T1"])
    assert "Which one?" in result.data["tasks"]["T1"]["next"]
    kit.do(krun_record.op_answer, Namespace(id=1, answer="the first"), session="session-2")
    assert kit.state() == "unverified" and "--retry" in status(kit, "session-2").data["tasks"]["T1"]["next"]
    args = {"task": "T1", "retry": True, "continue": False, "repair": None, "worker": None, "also_remove_finished": False}
    assert kit.do(kw.op_task_start, Namespace(**args), session="session-2").data["attempt"] == 2


def test_l9_in_the_same_session_nothing_changes(tmp_path):
    kit = Kit(tmp_path, ONE)
    kit.start()
    kit.do(lambda run: krun_fingerprint.take(run, "evaluator"))
    before = everything_of(kit)
    result = resume(kit)
    assert everything_of(kit) == before
    assert (result.data["session"], result.data["processCheck"], result.data["repaired"], result.data["voided"]) == ("same", None, [], [])


def test_l9_an_open_fingerprint_of_the_old_session_is_void(tmp_path):
    kit = Kit(tmp_path, ONE)
    number = kit.do(lambda run: krun_fingerprint.take(run, "evaluator"))
    assert any(f"krun verdict --fingerprint {number}" in step for step in status(kit).data["next"])
    assert resume(kit, session="session-2", confirms=WORDS).data["voided"] == [number]
    assert json.loads((kit.dir / "fingerprints" / f"{number}.json").read_text())["state"] == "void"


def test_a4_7_a_program_of_the_old_session_stops_the_takeover(tmp_path, monkeypatch):
    kit = Kit(tmp_path, ONE)
    kit.start()
    before = everything_of(kit)
    runs_in(monkeypatch, kit.path())
    with refused("still-running", "vim (4242)"):
        resume(kit, session="session-2", confirms=WORDS)
    assert everything_of(kit) == before


def test_a4_7_a_check_that_fails_is_no_exception(tmp_path, monkeypatch):
    kit = Kit(tmp_path, ONE)

    def cannot() -> None:
        raise krun_process.CannotInspect("lsof failed")
    monkeypatch.setattr(krun_process, "list_processes", cannot)
    with refused("may-be-running"):
        resume(kit, session="session-2", confirms=WORDS)
    assert lock_session(kit) == SESSION


def test_a4_7_where_nothing_can_be_looked_up_the_answer_counts_and_is_not_called_verified(tmp_path, monkeypatch):
    kit = Kit(tmp_path, ONE)
    kit.start()
    monkeypatch.setattr(krun_process, "can_inspect", lambda: False)
    with pytest.raises(Question):
        resume(kit, session="session-2")
    result = resume(kit, session="session-2", confirms=WORDS)
    assert result.data["processCheck"] == kit.record["sessions"][-1]["processCheck"] == "operator-stated, not verified"
    assert kit.attempt()["stop"] == "operator-stated" and "--retry" in result.data["tasks"]["T1"]["next"]


def test_am_46_without_a_session_id_resume_always_asks(tmp_path):
    kit = Kit(tmp_path, ONE, integration=False, session=None)
    with pytest.raises(Question):
        resume(kit, session=None)
    assert any("cannot tell" in note for note in status(kit, None).notes)
    result = resume(kit, session=None, confirms=WORDS)
    assert any("cannot tell" in note for note in result.notes) and len(kit.record["sessions"]) == 2


@pytest.mark.parametrize(("host", "environ", "goes"), [
    ("codex", {"CLAUDE_CODE_SESSION_ID": "c"}, False), ("codex", {"CODEX_THREAD_ID": "x"}, True), ("codex", {}, True),
    ("codex", {"CLAUDE_CODE_SESSION_ID": "c", "CODEX_SESSION_ID": "x"}, True),
    ("claude", {"CODEX_THREAD_ID": "x"}, False), ("claude", {"CLAUDE_CODE_SESSION_ID": "c"}, True),
])
def test_s_a4_3_a_run_goes_on_only_on_its_own_host(host, environ, goes):
    if goes:
        krun_resume.require_host({"host": host}, environ)
        return
    with pytest.raises(Refusal, match="Claude Code and goes on only there. This session is Codex" if host == "claude" else "Codex and goes on only there") as error:
        krun_resume.require_host({"host": host}, environ)
    assert error.value.code == "other-host"


def test_s_a4_3_resume_on_the_other_host_changes_nothing(tmp_path):
    kit = Kit(tmp_path, ONE)
    before = everything_of(kit)
    with refused("other-host", "codex"):
        resume(kit, session="c", confirms=WORDS, deps=make_deps(install_root=kit.top / "install", environ={"CLAUDE_CODE_SESSION_ID": "c"}))
    assert everything_of(kit) == before


# --------------------------------------------------------------------------- #
# No record, no hooks (A4.4, A4.5)
# --------------------------------------------------------------------------- #


def test_a4_4_without_a_record_codex_stops_and_reports(tmp_path):
    kit = Kit(tmp_path, ONE)
    shutil.rmtree(kit.dir)
    with refused("no-run"):
        resume(kit, confirms=WORDS)
    branches, listed = kit.branches(), kit.listed()
    refusal = krun_resume.no_record(kit.repo, RUN_ID, "codex")
    assert refusal.exit == 2 and refusal.items == (RUN_ID, INTEGRATION)
    assert "Stop here and tell the operator" in refusal.message and INTEGRATION in refusal.message and "restore" not in refusal.message
    assert "kata_restore.py" in krun_resume.no_record(kit.repo, RUN_ID, "claude").message
    assert kit.branches() == branches and kit.listed() == listed


def test_a4_5_status_and_resume_give_the_whole_step_without_any_hook(tmp_path):
    kit = Kit(tmp_path, TWO)
    kit.start()
    assert not (kit.repo / ".kata" / "hooks-seen").exists()
    seen, resumed = status(kit).data, resume(kit).data
    assert seen["hooks"] == resumed["hooks"] == "not seen"
    assert seen["tasks"] == resumed["tasks"] and "krun task-stopped --task T1" in seen["tasks"]["T1"]["next"]
    assert seen["tasks"]["T2"]["next"] == "It waits until these are merged and checked: T1 (running)."
    write(kit.repo / ".kata" / "hooks-seen" / f"{SESSION}.json", json.dumps({"at": "x", "event": "SessionStart", "session": SESSION}))
    active = status(kit).data
    assert active["hooks"] == "active" and active["tasks"] == seen["tasks"] and active["next"] == seen["next"]
    assert status(kit, "session-2").data["hooks"] == "not seen"


@pytest.mark.parametrize("content", ["", "[]", '{"session": "other"}'])
def test_l4_a_damaged_hooks_file_counts_as_not_seen(tmp_path, content):
    kit = Kit(tmp_path, ONE)
    write(kit.repo / ".kata" / "hooks-seen" / f"{SESSION}.json", content)
    assert status(kit).data["hooks"] == "not seen"


def test_l4_a_run_of_claude_code_does_not_say_that_its_hooks_were_not_seen(tmp_path):
    """Its hooks leave no file, so ``not seen`` would be said even after one that did run."""
    kit = Kit(tmp_path, ONE, host="claude")
    assert status(kit).data["hooks"] == "not recorded"
    write(kit.repo / ".kata" / "hooks-seen" / f"{SESSION}.json", json.dumps({"session": SESSION}))
    assert status(kit).data["hooks"] == "active"


def test_l6_status_answers_for_every_session_and_writes_nothing(tmp_path):
    kit = Kit(tmp_path, TWO)
    kit.start()
    kit.commit()
    killed(kit, lambda deps: kit.integrate(deps=deps), "merge-made")
    before = everything_of(kit)
    here, there = status(kit).data, status(kit, "session-2").data
    assert everything_of(kit) == before
    assert here["thisSession"] and here["open"] and here["next"][0].startswith("Run `krun resume`") and "not recorded" in here["problems"][0]
    assert not there["thisSession"] and "--operator-confirms" in there["next"][0] and "close-old" in there["next"][0]
    shutil.rmtree(kit.repo / ".git" / "kata" / "locks")
    closed = status(kit, "session-2").data
    assert not closed["open"] and closed["next"] == ["The run is closed. There is nothing to resume. To go on, begin a new run."]
    assert {task["next"] for task in closed["tasks"].values()} == {"Nothing. The run is closed."}


def test_a4_5_the_steps_of_the_run_itself(tmp_path):
    kit = Kit(tmp_path, ONE)
    kit.do(lambda run: krun_record.ask(run, "run", "Go on?"))
    assert any("question 1: Go on?" in step for step in status(kit).data["next"]) and status(kit).data["questions"][0]["id"] == 1
    kit.do(lambda run: (run.record["plan"].update(commit=None), run.record["questions"].clear()))
    assert "krun commit --kind freeze" in status(kit).data["next"][0] and status(kit).data["tasks"] == {}
    kit.do(lambda run: run.record["startingCheck"].update(done=False))
    assert f"krun start-checks --plan {PLAN_PATH}" in status(kit).data["next"][0]
    assert "--scan" in status(kit).data["next"][0]
    done = Kit(tmp_path / "done", ONE, landed=("T1",))
    assert "closeout" in status(done).data["next"][0]


# --------------------------------------------------------------------------- #
# Before every start (L9, for krun.py)
# --------------------------------------------------------------------------- #


def test_l9_no_task_starts_while_record_and_git_disagree(tmp_path):
    kit = Kit(tmp_path, {"T1": ["a.txt"], "T2": ["b.txt"]})
    kit.do(krun_resume.require_agreement)
    kit.start()
    kit.do(krun_resume.require_agreement)
    kit.commit()
    killed(kit, lambda deps: kit.integrate(deps=deps), "merge-made")
    with pytest.raises(Refusal, match="Use resume first") as error:
        kit.do(krun_resume.require_agreement)
    assert error.value.code == "resume-needed" and kit.state() == "committed"
    resume(kit)
    kit.do(krun_resume.require_agreement)


def test_l9_a_tip_that_resume_can_only_report_does_not_block_a_new_attempt(tmp_path):
    kit = Kit(tmp_path, ONE)
    kit.start()
    plain_git(kit.path(), "commit", "-q", "--allow-empty", "-m", "by a worker")
    kit.stop_check()
    step = resume(kit).data["tasks"]["T1"]["next"]
    assert "Kata did not make that commit" in step and "--retry" in step
    kit.do(krun_resume.require_agreement)
    assert kit.start(retry=True)["attempt"] == 2


def test_l34_a_push_block_whose_record_was_lost_is_found_again(tmp_path):
    kit = Kit(tmp_path, ONE)
    path = krun_pushblock.planned(kit.repo, RUN_ID)["path"]
    kit.do(lambda run: krun_record.plan_item(run, "hook", path, "push block"))
    krun_pushblock.install(kit.repo, RUN_ID)
    resume(kit)
    assert kit.record["pushBlock"]["state"] == "active" and kit.item(path, "hook")["state"] == "created"
    os.unlink(path)
    other = Kit(tmp_path / "other", ONE)
    path = krun_pushblock.planned(other.repo, RUN_ID)["path"]
    other.do(lambda run: krun_record.plan_item(run, "hook", path, "push block"))
    write(Path(path), "#!/bin/sh\necho mine\n")
    resume(other)
    assert other.record["pushBlock"] is None and other.item(path, "hook")["state"] == "removed" and Path(path).exists()


def test_l19_the_folder_for_checks_is_known_by_its_own_name(tmp_path):
    kit = Kit(tmp_path, ONE)
    folder = outside(kit, "checks") / "copies"
    kit.do(lambda run: krun_record.plan_item(run, "copy", str(folder), "mutation copies"))
    folder.mkdir(parents=True)
    resume(kit)
    assert kit.item(folder, "copy")["state"] == "created"
