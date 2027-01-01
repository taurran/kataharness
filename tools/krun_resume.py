"""krun_resume.py - what to do next in a run, and repairing its record after an interruption.

``snapshot`` reads the repository once. ``gaps`` and ``classify`` are pure: from a record and a snapshot they say where
the two disagree, and give each task its state and its next step. ``op_status`` prints that and writes nothing.
``op_resume`` closes the gaps one at a time and hands the run to the calling session.

Git wins where the two disagree, but only a commit that this very run can have made is taken over. Any other one is
reported and left alone. Nothing here removes work or a branch, and finished work is never set to run again, except for the
tasks that a contract commit names in ``Kata-Invalidated``.

``krun.py`` calls ``require_agreement`` before each ``task-start``, ``require_host`` before every operation on a run, and
``no_record`` when there is no run to open.

Contract: DESIGN L9, L6 (sessions, hosts), L7 (states), L4 (``status`` and hooks), L36, and the crash rows of section 4.
"""
from __future__ import annotations

import copy
import json
import os
import re
from argparse import Namespace
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import krun_env
import krun_fingerprint
import krun_permission
import krun_plan
import krun_record
import krun_sweep
import krun_worktree as kw
from krun_env import OpResult, Question, Refusal
from krun_git import git, refs, worktrees
from krun_plan import Plan
from krun_record import SETTLED, Run, move

#: The commits that the conductor makes in the integration worktree (L17).
KINDS = ("freeze", "contract", "closeout")
#: States in which a task's newest attempt has not been merged.
_BEFORE_MERGE = ("running", "unverified", "verified-uncommitted", "committed")
_SESSION_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
_TRAILER = re.compile(r"(Kata-[A-Za-z-]+): (.*\S)\s*")


# --------------------------------------------------------------------------- #
# What the repository says
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Commit:
    """What identifies a commit as one of Kata's: ``trailers`` are those at the end of ``message``."""

    parents: tuple[str, ...]
    tree: str
    message: str

    @property
    def trailers(self) -> dict[str, list[str]]:
        found: dict[str, list[str]] = {}
        for line in self.message.rstrip().rpartition("\n\n")[2].splitlines():
            if match := _TRAILER.fullmatch(line):
                found.setdefault(match[1], []).append(match[2])
        return found


@dataclass(frozen=True)
class GitState:
    """Everything outside ``record.json`` that ``gaps`` and ``classify`` need.

    ``refs`` and ``worktrees`` are Git's own lists. ``folders`` are the recorded paths that exist, ``made`` the ids of
    planned items whose thing exists. ``commits`` holds the tips of the run's branches. ``plan`` is the frozen plan, or None
    before the freeze commit. ``passed`` are the numbers of stored results that passed, ``messages`` the commit messages
    that Kata stored before it committed, ``fingerprints`` the open ones. ``throwaway`` is the path of a leftover one.
    ``judged`` is the last overall result, or None when there is none or when work came after it.
    """

    refs: Mapping[str, str] = field(default_factory=dict)
    worktrees: Mapping[str, Mapping] = field(default_factory=dict)
    folders: frozenset[str] = frozenset()
    made: frozenset[int] = frozenset()
    commits: Mapping[str, Commit] = field(default_factory=dict)
    merging: bool = False
    plan: Plan | None = None
    passed: frozenset[int] = frozenset()
    messages: frozenset[str] = frozenset()
    fingerprints: tuple[Mapping, ...] = ()
    throwaway: str | None = None
    judged: Mapping | None = None


def snapshot(run: Run) -> GitState:
    """Read the repository and the run's folder. Changes nothing."""
    record = run.record
    known, listed = refs(run.repo), worktrees(run.repo)
    integration = record["integration"]
    attempts = [attempt for entry in record["tasks"].values() for attempt in entry["attempts"]]
    paths = {item["name"] for item in record["items"] if item["type"] == "worktree"}
    paths |= {attempt["path"] for attempt in attempts} | ({integration["path"]} if integration["path"] else set())
    folders = frozenset(path for path in paths if os.path.lexists(path))
    tips = {known.get(f"refs/heads/{branch}") for branch in (integration["branch"], *(attempt["branch"] for attempt in attempts))}
    usable = integration["path"] in listed and integration["path"] in folders
    left = kw.leftover_throwaway(run)
    return GitState(
        refs=known, worktrees=listed, folders=folders,
        made=frozenset(item["id"] for item in record["items"]
                       if item["state"] == "planned" and krun_sweep.was_made(run, item, known, listed)),
        commits={tip: _commit(run, tip) for tip in tips if tip},
        merging=usable and kw._merging(run, Path(integration["path"])),
        plan=kw._plan(run) if record["plan"]["commit"] else None,
        passed=frozenset(result["id"] for result in krun_record.results(run) if result.get("verdict") == "PASS"),
        messages=_messages(run.dir / "messages"),
        fingerprints=tuple(krun_record.open_fingerprints(run)),
        throwaway=left["name"] if left else None,
        judged=_judged(run),
    )


def _judged(run: Run) -> dict | None:
    said = krun_record.last_verdict(run)
    return said if said and said["verdict"] != "void" and not work_since(run, said["tested"]) else None


def work_since(run: Run, tested: str) -> list[str]:
    """The commits of the integration branch since the evaluated one that can hold more than documents."""
    made = git(run.repo, "rev-list", "--first-parent", f"{tested}..{run.record['integration']['commit']}").out.split()
    return [commit for commit in made if _commit(run, commit).trailers.get("Kata-Kind") not in (["freeze"], ["closeout"])]


def _commit(run: Run, commit: str) -> Commit:
    parents, tree, message = git(run.repo, "show", "-s", "--format=%P%x00%T%x00%B", commit).out.split("\0", 2)
    return Commit(tuple(parents.split()), tree, message.rstrip("\n") + "\n")


def _messages(folder: Path) -> frozenset[str]:
    if not kw._is_real_folder(folder):
        return frozenset()
    found = [krun_env.read_in(folder, name) for name in os.listdir(folder) if not kw._is_real_folder(folder / name)]
    return frozenset(data.decode("utf-8", "replace").rstrip("\n") + "\n" for data in found)


# --------------------------------------------------------------------------- #
# Where record and repository disagree (section 4)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Gap:
    """One disagreement. ``kind`` is a key of ``_REPAIRS`` when ``resume`` can close it, otherwise the name of a report."""

    kind: str
    text: str
    task: str | None = None
    name: str = ""
    commit: str | None = None
    item: int | None = None

    @property
    def repairable(self) -> bool:
        return self.kind in _REPAIRS


def gaps(record: Mapping, git: GitState) -> list[Gap]:
    """Every disagreement, in the order in which ``resume`` closes them. Pure."""
    found = [Gap("planned", f"it was planned, and nobody recorded whether the {item['type']} {item['name']} was made", item=item["id"],
                 name=item["name"], task=_task_of(record, item["name"]))
             for item in record["items"] if item["state"] == "planned" and item["name"] != git.throwaway]
    if git.throwaway:
        found.append(Gap("throwaway", f"a stopped check left its worktree {git.throwaway}", name=git.throwaway))
    if git.merging:
        found.append(Gap("merging", "a merge was stopped halfway in the integration worktree"))
    if record["integration"]["path"]:
        found += _integration_gaps(record, git)
    for task, entry in record["tasks"].items():
        found += _task_gaps(record, git, task, entry)
    for item in record["items"]:
        if item["type"] == "worktree" and item["state"] == "removing" and item["name"] not in git.folders and item["name"] != git.throwaway:
            found.append(Gap("half-removed", f"the folder of the removed worktree {item['name']} is gone, but not its record", item=item["id"],
                             name=item["name"]))
    return found


def _task_of(record: Mapping, name: str) -> str | None:
    return next((task for task, entry in record["tasks"].items() for attempt in entry["attempts"]
                 if name in (attempt["path"], attempt["branch"])), None)


def _integration_gaps(record: Mapping, git: GitState) -> list[Gap]:
    """The integration branch is not at its recorded commit: by a command that was killed, or by something else."""
    known = record["integration"]
    branch, old = known["branch"], known["commit"]
    tip = git.refs.get(f"refs/heads/{branch}")
    if tip == old or (tip is None and any(item["name"] == branch and item["state"] == "planned" for item in record["items"])):
        return []
    if tip is None:
        return [Gap("integration-gone", f"the integration branch {branch} is gone; the record has it at {old}", name=branch)]
    commit = git.commits[tip]
    trailers = commit.trailers
    if trailers.get("Kata-Run") == [record["runId"]]:
        kind, task = trailers.get("Kata-Kind"), (trailers.get("Kata-Task") or [None])[0]
        entry = record["tasks"].get(task)
        if kind == ["merge"] and entry and entry["state"] == "committed" and commit.parents == (old, entry["attempts"][-1]["tip"]):
            return [Gap("merge-made", f"the merge of {task} was made, but not recorded", task, branch, tip)]
        if len(kind or ()) == 1 and kind[0] in KINDS and commit.parents == (old,):
            if not record["codexBuilds"]:  # there the conductor commits by itself and registers it
                return [Gap("unregistered", f"the {kind[0]} commit {tip} is not registered. Run "
                            f"`krun record-commit --kind {kind[0]} --commit {tip}`", name=branch, commit=tip)]
            if commit.message in git.messages:
                return [Gap("kind-commit-made", f"the {kind[0]} commit was made, but not recorded", name=branch, commit=tip)]
    return [Gap("integration-moved", f"{branch} is at {tip}, but the record says {old}. Kata did not make that commit, so nothing is merged or "
                "committed until the operator has looked at it", name=branch, commit=tip)]


def _task_gaps(record: Mapping, git: GitState, task: str, entry: Mapping) -> list[Gap]:
    """The newest attempt of a task whose work is not merged yet."""
    state = entry["parkedFrom"] if entry["state"] == "parked" else entry["state"]
    if state not in _BEFORE_MERGE or not entry["attempts"]:
        return []
    attempt = entry["attempts"][-1]
    branch, path = attempt["branch"], attempt["path"]
    planned = {item["name"] for item in record["items"] if item["state"] == "planned"}
    found = []
    tip, expected = git.refs.get(f"refs/heads/{branch}"), attempt["tip"] or attempt["base"]
    if tip is None and branch not in planned and any(item["name"] == branch and item["state"] != "removed" for item in record["items"]):
        found.append(Gap("branch-gone", f"its branch {branch} is gone", task, branch))
    elif tip not in (None, expected) and (attempt["worker"] != "claude-native" or attempt["tip"]):
        if _is_own_commit(record, git, task, entry, tip):
            found.append(Gap("commit-made", "its commit was made, but not recorded", task, branch, tip))
        else:
            found.append(Gap("branch-moved", f"{branch} is at {tip}, but the record says {expected}. Kata did not make that commit. It was left as it is",
                             task, branch, tip))
    if path not in git.folders and path not in planned and state != "committed":
        fix = entry["state"] == "verified-uncommitted" and not any(gap.kind == "commit-made" for gap in found)
        found.append(Gap("work-gone" if fix else "worktree-gone", f"its worktree {path} does not exist", task, path))
    return found


def _is_own_commit(record: Mapping, git: GitState, task: str, entry: Mapping, tip: str) -> bool:
    """True when a stopped ``task-commit`` made this commit: run, kind, attempt, base, checked tree and passed result all match."""
    attempt, commit = entry["attempts"][-1], git.commits[tip]
    expected = {"Kata-Run": [record["runId"]], "Kata-Kind": ["task"], "Kata-Attempt": [f"{task}#{attempt['n']}"]}
    return (entry["state"] == "verified-uncommitted" and all(commit.trailers.get(name) == value for name, value in expected.items())
            and commit.parents == (attempt["base"],) and commit.tree == attempt["tree"] and attempt["result"] in git.passed)


# --------------------------------------------------------------------------- #
# The next step of each task (L7, L9)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class TaskState:
    """A task as it stands. ``next`` is the whole next step in words, with its command.

    ``agrees`` is false while record and repository disagree about it; ``problems`` says how. With ``resume`` true the
    command of that name must come first.
    """

    state: str
    next: str
    agrees: bool = True
    problems: tuple[str, ...] = ()
    resume: bool = False


def classify(record: Mapping, git: GitState, *, new_session: bool = False) -> dict[str, TaskState]:
    """The state and next step of every task of the plan and of the record, in that order. Pure (L9).

    ``new_session`` says that the caller is not the session that holds the lock, so its workers are out of reach.
    """
    different = gaps(record, git)
    whole = any(gap.repairable and gap.task is None and gap.kind != "half-removed" for gap in different)
    found = {}
    for task in dict.fromkeys([*(git.plan.tasks if git.plan else ()), *record["tasks"]]):
        entry = record["tasks"].get(task) or {"state": "not-started", "attempts": []}
        mine = [gap for gap in different if gap.task == task]
        resume = whole or any(gap.repairable for gap in mine) or (new_session and _has_worker(entry))
        if resume:
            text = "Run `krun resume` first. It repairs the record." if not new_session else (
                "Ask the operator whether the old session has ended and its programs are gone. Then run "
                "`krun resume --operator-confirms \"<the operator's own words>\"`.")
        else:
            text = _next_step(record, git, task, entry, mine, new_session)
        found[task] = TaskState(entry["state"], text, not mine, tuple(gap.text for gap in mine), resume)
    return found


def _has_worker(entry: Mapping) -> bool:
    return entry["state"] == "running" or entry.get("parkedFrom") == "running"


def _next_step(record: Mapping, git: GitState, task: str, entry: Mapping, mine: list[Gap], new_session: bool) -> str:
    state = entry["state"]
    last = entry["attempts"][-1] if entry["attempts"] else None
    moved = next((gap.text for gap in mine if gap.kind in ("branch-moved", "branch-gone")), None)
    check = record["integration"]["check"]
    if state == "not-started":
        return _start(record, git, task, f"`krun task-start --task {task}`")
    if state == "parked":
        question = next(question for question in record["questions"] if question["id"] == entry["question"])
        return (f"Ask the operator question {question['id']}: {question['text']} Then run `krun answer --id {question['id']} --answer "
                f"\"<the operator's own words>\"`. After it the task is {entry['parkedFrom']} again.")
    if state == "running":
        if last["path"] not in git.folders:
            return (f"Its start was interrupted, so it has no worktree and no worker. Run `krun stop-check --task {task} --worker-replied yes`, "
                    f"then `krun task-start --task {task} --retry`.")
        return (f"Leave it alone while its worker is at work in {last['path']}. When the worker has reported, run `krun task-stopped --task {task}`. "
                f"To replace the worker, or if none was started, run `krun stop-check --task {task}` and, once that is confirmed, "
                f"`krun task-start --task {task} --retry`.")
    if state == "unverified":
        return _unverified(record, git, task, last, moved, new_session)
    if state == "verified-uncommitted":
        if moved:
            return f"Show the operator what is wrong: {moved}. Kata cannot commit there."
        return f"{_commit_step(record, task, last)} It checks the work again first." if last["worker"] != "claude-native" else _commit_step(record, task, last)
    if state == "committed":
        if moved:
            return f"Show the operator what is wrong: {moved}. Kata does not merge it."
        if check == "pending" or (check == "failed" and not (last["repair"] or {}).get("whileFailed") and not kw.is_built_again(entry)):
            return f"It waits until the integration check has passed. {_integration_step(record)}"
        return f"Run `krun integrate --task {task}`."
    if state == "merged-check-pending":
        return f"It is merged. {_integration_step(record)} Until it passes, nothing else is merged."
    if state == "merged-check-failed":
        return (f"The integration check failed. {_integration_step(record)} If this task's files caused the failure, repair it: "
                f"`krun task-start --task {task} --repair \"<reason>\"`. Until the check passes, only such a repair is merged.")
    return "Nothing. It is merged and checked, and is not done again."


def _start(record: Mapping, git: GitState, task: str, command: str) -> str:
    """The step for a new attempt that is no repair, or what it waits for."""
    if not record["startingCheck"]["done"] or not record["plan"]["commit"]:
        return "It waits until the start of the run is finished."
    again = task in record["tasks"] and kw.is_built_again(record["tasks"][task])
    failed = record["integration"]["check"] == "failed"
    if failed and not again:
        return f"It waits, because the integration check failed. {_integration_step(record)}"
    if git.plan and task not in git.plan.tasks:
        return "Nothing. The plan no longer has this task."
    states = {other: record["tasks"].get(other, {}).get("state", "not-started") for other in (git.plan.depends_on[task] if git.plan else ())}
    enough = ("merged-and-checked", "merged-check-failed") if failed else ("merged-and-checked",)
    waiting = [f"{other} ({state})" for other, state in states.items() if state not in enough]
    if waiting:
        return f"It waits until these are merged and checked: {', '.join(waiting)}."
    return f"Run {command}."


def _unverified(record: Mapping, git: GitState, task: str, last: Mapping, moved: str | None, new_session: bool) -> str:
    command = f"`krun task-start --task {task} --retry`"
    again = f"Run {command}." if last["repair"] else _start(record, git, task, command)
    kept = f"The unfinished work is kept in {last['path']}. " if last["path"] in git.folders else ""
    if new_session or last["session"] != record["sessions"][-1]["id"]:
        return f"{kept}Its worker is gone, so it starts again in a new worktree. {again}"
    if moved or not kept:
        lead = f"{moved}. " if moved else "Its worktree is gone. "
        settle = "" if last["stop"] in SETTLED else f"Run `krun stop-check --task {task}` until it is confirmed. "
        return f"{lead}It needs a new attempt. {settle}{again}"
    if last["stop"] in SETTLED:
        return f"{kept}Its worker was stopped. To start again in a new worktree: {again} To use the work as it is: {_commit_step(record, task, last)}"
    return (f"{_commit_step(record, task, last)} If it fails, run `krun task-start --task {task} --continue` and tell the same worker what to fix.")


def _commit_step(record: Mapping, task: str, last: Mapping) -> str:
    """How finished work is checked and committed, by who conducts and who worked (table in L32)."""
    register = f"`krun record-check --level task --task {task} --result <file>`"
    if last["worker"] == "claude-native":
        return f"Run the task's checks, then {register} and `krun record-commit --kind task --task {task} --commit <commit>`."
    commit = f"`krun task-commit --task {task} --file <file> --message \"<message>\"`"
    return f"Run {commit}." if record["host"] == "codex" else f"Run the task's checks, then {register} and {commit}."


def _integration_step(record: Mapping) -> str:
    if record["host"] == "codex":
        return "Run `krun integration-check`."
    return "Run the integration check, then `krun record-check --level integration --result <file>`."


def run_steps(record: Mapping, git: GitState, *, is_open: bool = True, new_session: bool = False) -> list[str]:
    """What concerns the run as a whole, the first step first. Empty when only the tasks have something to do. Pure."""
    if not is_open:
        return ["The run is closed. There is nothing to resume. To go on, begin a new run."]
    different = gaps(record, git)
    steps = []
    if new_session:
        steps.append("This session does not hold the run. Ask the operator whether the old session has ended and its programs are gone. Then run "
                     "`krun resume --operator-confirms \"<the operator's own words>\"`. To give the run up instead: "
                     "`krun close-old --operator-confirms \"<the operator's own words>\"`.")
    elif any(gap.repairable for gap in different):
        steps.append("Run `krun resume`. The last command was interrupted, and it repairs the record.")
    known = record["integration"]
    removal = {item["state"] for item in record["items"] if item["type"] == "worktree" and item["name"] == known["path"]}
    # Only ``close`` takes it away. Without its branch it is one that ``begin`` never made.
    if ("removed" in removal and f"refs/heads/{known['branch']}" in git.refs) or ("removing" in removal and known["path"] in git.folders):
        return [*steps, "Run `krun close`. An earlier one was not finished."]
    if known["path"] not in git.folders and not any(gap.kind == "planned" for gap in different):
        steps.append("The integration worktree does not exist. Nothing can be built in this run. Tell the operator, then run "
                     "`krun close-old --operator-confirms \"<the operator's own words>\"` and begin again. Every branch is kept.")
        return steps
    steps += [f"Show the operator what is wrong: {gap.text}." for gap in different if gap.task is None and not gap.repairable]
    steps += [f"Ask the operator question {question['id']}: {question['text']} Then run `krun answer --id {question['id']} --answer "
              "\"<the operator's own words>\"`." for question in record["questions"] if question["scope"] == "run" and question["answer"] is None]
    if not record["startingCheck"]["done"]:
        steps.append(f"Run `krun start-checks --plan {record['plan']['path'] or '<plan>'}` and repeat it after each answer until it exits 0. "
                     "Give the project's security scan with `--scan \"<command>\"`, the same one each time.")
    elif following := record["nextPlan"]:
        steps.append(
            f"Run `krun start-checks --plan {following['path']}` and repeat it after each answer until it exits 0." if not following["done"] else
            f"Start the next sprint with the freeze commit of {following['path']}: " + (
                f"`krun commit --kind freeze --file {following['path']} --message \"<message>\"`." if record["codexBuilds"] else
                "commit it, then `krun record-commit --kind freeze --commit <commit>`."))
    elif not record["plan"]["commit"]:
        steps.append("Make the freeze commit: `krun commit --kind freeze --from-main <file> --message \"<message>\"`." if record["codexBuilds"] else
                     "Make the freeze commit, then `krun record-commit --kind freeze --commit <commit>`.")
    steps += [f"The {one['role']} has not finished: fingerprint {one['id']} is open. Finish it with "
              + (f"`krun verdict --fingerprint {one['id']} --evaluator PASS|NEEDS_WORK`, as the evaluator said. The full evaluation check comes before it." if one["role"] == "evaluator" else f"`krun fingerprint --compare {one['id']}`.")
              for one in git.fingerprints]
    if any(item["state"] == "removing" and item["name"] in git.folders for item in record["items"]):
        steps.append("Run `krun sweep`. An earlier removal was not finished.")
    tasks = git.plan.tasks if git.plan else ()
    if tasks and not record["nextPlan"] and all(record["tasks"].get(task, {}).get("state") == "merged-and-checked" for task in tasks):
        steps.append(_after_the_last_task(git.judged))
    return steps


def _after_the_last_task(judged: Mapping | None) -> str:
    done, result = "Every task is merged and checked", judged and judged["verdict"]
    if result == "NEEDS_WORK":
        return (f"{done}, but the last evaluation ended with NEEDS_WORK: {'; '.join(judged['reasons'])}. Repair it with "
                "`krun task-start --task <task> --repair \"<reason>\"`, then evaluate again. If the operator has settled it with a choice, only evaluate again.")
    rest = ("the closeout commit, `krun sweep` and `krun close`. In a sprint series the next sprint takes the place of `krun close`: "
            "`krun start-checks --plan <its plan in the integration worktree>`.")
    if result == "UNVERIFIED":
        return (f"{done}. The last evaluation ended UNVERIFIED, which is not a pass, for {', '.join([*judged['unverified'], *judged['notRun']])}. "
                f"Tell the operator. If the operator accepts that, go on with {rest}")
    return f"{done}, and the evaluation passed. Go on with {rest}" if result else f"{done}. Go on with the evaluation, {rest}"


def require_agreement(run: Run) -> None:
    """Refuse a ``task-start`` while something waits for ``resume`` (L9). Changes nothing.

    A disagreement that ``resume`` can only report does not refuse here: a new attempt is the way out of it.
    """
    waiting = [gap for gap in gaps(run.record, snapshot(run)) if gap.repairable]
    if waiting:
        raise Refusal("resume-needed", f"the record and Git disagree, so no task starts. Use resume first: {'; '.join(gap.text for gap in waiting)}",
                      [gap.name or gap.kind for gap in waiting])


# --------------------------------------------------------------------------- #
# Hosts and runs without a record (L6, L9)
# --------------------------------------------------------------------------- #

_HOST_NAMES = {"codex": "Codex", "claude": "Claude Code"}


def require_host(record: Mapping, environ: Mapping[str, str]) -> None:
    """Refuse when the calling session belongs to the other host. A host that gives no session id cannot be told apart."""
    host = record["host"]
    other = next(name for name in krun_record.HOSTS if name != host)
    if krun_record.session_id(host, environ) is None and krun_record.session_id(other, environ) is not None:
        raise Refusal("other-host", f"this run was started on {_HOST_NAMES[host]} and goes on only there. This session is {_HOST_NAMES[other]}", (host,))


def no_record(repo: str | os.PathLike[str], run_id: str, host: str) -> Refusal:
    """What to answer when there is no record of a run. On Codex Kata stops and reports; it guesses nothing from branches."""
    found = [name.removeprefix("refs/heads/") for name in refs(repo) if name.startswith(f"refs/heads/kata/{run_id}/")]
    kept = f" These branches of it exist and were not touched: {', '.join(found)}." if found else ""
    if host == "codex":
        text = f"There is no record of run {run_id}, so it cannot go on.{kept} Stop here and tell the operator. Nothing was changed."
    else:
        text = f"There is no record of run {run_id}.{kept} On Claude Code the board is restored with `kata_restore.py`, given this run id. Nothing was changed."
    return Refusal("no-run", text, (run_id, *found))


# --------------------------------------------------------------------------- #
# status
# --------------------------------------------------------------------------- #


def op_status(run: Run, args: Namespace) -> OpResult:
    """Read-only. Answers for any session and for a closed run.

    ``data``: ``host``, ``open``, ``thisSession`` (whether this session holds the run), ``hooks`` (:func:`hooks_state`),
    ``integration`` (``branch``, ``path``, ``commit``, ``check``), ``next`` (steps for the whole run, in order), ``tasks`` (each with ``state``,
    ``next``, ``agrees``, ``problems``, and ``attempt`` and ``path`` of the newest attempt), ``questions`` (the open ones), ``problems``, ``stages``, ``permission`` (what was chosen, what the
    session has now, and whether that fits; null when it does not hold the run), ``scope`` with what is used of it, and ``attended``.
    """
    lock = krun_record._read_lock(run.common, run.dir.name)
    new_session = lock is not None and _is_new_session(run, lock)
    seen = snapshot(run)
    states = classify(run.record, seen, new_session=new_session)
    known = run.record["integration"]
    notes = []
    if run.session is None:
        notes.append("The host gives no session id, so Kata cannot tell this session from another one.")
    permission = krun_permission.look(run) if lock is not None and not new_session else None  # another session's settings say nothing about this run
    return OpResult({
        "stages": _stages(run, lock is not None, permission), "permission": permission, "scope": krun_permission.facts(run), "attended": run.record["attended"],
        "host": run.record["host"], "open": lock is not None, "thisSession": lock is not None and not new_session, "hooks": hooks_state(run),
        "integration": {name: known[name] for name in ("branch", "path", "commit", "check")},
        "next": [*(krun_permission.step(permission) if permission else ()), *run_steps(run.record, seen, is_open=lock is not None, new_session=new_session)],
        "tasks": {task: _facts(run.record, task, state, is_open=lock is not None) for task, state in states.items()},
        "questions": [dict(question) for question in run.record["questions"] if question["answer"] is None],
        "problems": [gap.text for gap in gaps(run.record, seen)],
        "commit": None, "files": [],
    }, notes=tuple(notes))


def _stages(run: Run, is_open: bool, permission: Mapping | None) -> dict:
    """How far this run came, each said by itself (C2). ``compatible`` is null when this session does not hold the run."""
    judged = krun_record.last_verdict(run) or {}
    return {"installed": True, "repoReady": True, "compatible": permission and permission["fits"], "authorized": True, "started": True,
            "completed": not is_open and judged.get("verdict") == "PASS"}


def _facts(record: Mapping, task: str, state: TaskState, *, is_open: bool = True) -> dict:
    attempts = record["tasks"].get(task, {}).get("attempts")
    last = attempts[-1] if attempts else {"n": None, "path": None}
    return {"state": state.state, "next": state.next if is_open else "Nothing. The run is closed.", "agrees": state.agrees,
            "problems": list(state.problems), "attempt": last["n"], "path": last["path"]}


def _is_new_session(run: Run, lock: Mapping) -> bool:
    """Without a session id nobody can tell, so it counts as a new one (AM-46)."""
    return run.session is None or lock["session"] != run.session


def hooks_state(run: Run) -> str:
    """``active`` only when a hook of Kata left its file for this session, otherwise ``not seen``. Nothing depends on it (L4).

    Only the hooks for Codex leave one. In a run of Claude Code no file means nothing, so the answer is ``not recorded``.
    """
    unknown = "not seen" if run.record["host"] == "codex" else "not recorded"
    if not run.session or not _SESSION_NAME.fullmatch(run.session):
        return unknown
    try:
        seen = json.loads(krun_env.read_in(run.repo, f".kata/hooks-seen/{run.session}.json"))
    except (OSError, ValueError, Refusal):
        return unknown
    return "active" if isinstance(seen, dict) and seen.get("session") == run.session else unknown


# --------------------------------------------------------------------------- #
# resume
# --------------------------------------------------------------------------- #


def op_resume(run: Run, args: Namespace) -> OpResult:
    """``[--operator-confirms ANSWER]``. Repairs the record and takes the run over. Goes on with no task by itself.

    In the session that holds the run it only repairs, and a running task is left alone. Any other session needs the
    operator's words that the old one ended and its programs are gone, and then no program may be found. After that the old
    workers count as gone, and open fingerprints become void. The lock moves last.

    ``data``: ``session`` (``same`` or ``new``), ``processCheck`` (null in the same session), ``repaired`` (texts), ``problems`` (what it can only
    report), ``stopped`` (tasks whose worker is gone), ``voided`` (fingerprints), ``commit`` (one that it took over, or null), and ``next``,
    ``tasks``, ``questions``, ``hooks``, ``permission``, ``scope`` as for ``status``.
    """
    require_host(run.record, run.deps.environ)
    lock = krun_record._read_lock(run.common, run.dir.name)
    new_session = _is_new_session(run, lock)
    how, stopped, voided = None, [], []
    if new_session:
        how = _require_takeover(run, args.operator_confirms)
    repaired, failed, commit = _repair(run)
    if new_session:
        for one in krun_record.open_fingerprints(run):
            krun_fingerprint.void(run, one["id"])
            voided.append(one["id"])
        stopped = krun_sweep.settle_workers(run, how)
        _note_session(run, args.operator_confirms, how)
        krun_record.move_lock(run, run.session)
    else:
        run.save()
    seen = snapshot(run)
    left = gaps(run.record, seen)
    notes = [f"Not repaired: {text}" for text in failed]
    notes += [f"Left as it is: {gap.text}" for gap in left if not gap.repairable]
    if run.session is None:
        notes.append("The host gives no session id, so Kata cannot tell this session from another one.")
    states, permission = classify(run.record, seen), krun_permission.look(run)
    return OpResult({
        "session": "new" if new_session else "same", "processCheck": how, "repaired": repaired, "problems": [gap.text for gap in left],
        "stopped": stopped, "voided": voided, "hooks": hooks_state(run), "permission": permission, "scope": krun_permission.facts(run),
        "next": [*krun_permission.step(permission), *run_steps(run.record, seen)],
        "tasks": {task: _facts(run.record, task, state) for task, state in states.items()},
        "questions": [dict(question) for question in run.record["questions"] if question["answer"] is None],
        "commit": commit, "files": _files_of(run, commit),
    }, notes=tuple(notes))


def _require_takeover(run: Run, answer: str | None) -> str:
    """Ask for the operator's words, then look for programs. Returns how the end of the old session is known."""
    if answer is None:
        raise Question("confirm-resume", "This run belongs to an earlier session, or the host does not say which session this is. Has the old session ended, "
                       "and are its programs gone? If not, end it first.", ("yes, it has ended and its programs are gone", "stop"), (run.dir.name,))
    krun_record._quoted(answer)
    return krun_sweep.require_ended(run)


def _note_session(run: Run, answer: str, how: str) -> None:
    """Record the new session with the operator's words. ``move_lock`` finds it there and adds no second entry."""
    sessions = run.record["sessions"]
    if run.session is None or sessions[-1]["id"] != run.session:
        sessions.append({"id": run.session, "from": run.deps.now().isoformat()})
    sessions[-1].update(confirmed=answer, processCheck=how)


def _files_of(run: Run, commit: str | None) -> list[str]:
    if commit is None:
        return []
    return [name for name in git(run.repo, "diff", "--name-only", "-z", f"{commit}^1", commit).out.split("\0") if name]


def _repair(run: Run) -> tuple[list[str], list[str], str | None]:
    """Close every gap that can be closed, one at a time, and look again after each. A repair that fails is reported."""
    repaired, failed, commit = [], [], None
    tried: set[tuple] = set()
    while True:
        waiting = [gap for gap in gaps(run.record, snapshot(run)) if gap.repairable and (gap.kind, gap.name, gap.commit) not in tried]
        if not waiting:
            return repaired, failed, commit
        gap = waiting[0]
        tried.add((gap.kind, gap.name, gap.commit))
        before = copy.deepcopy(run.record)
        try:
            done = _REPAIRS[gap.kind](run, gap)
        except (Refusal, OSError) as error:
            if gap.commit:  # nothing was saved in between
                run.record = before
            failed.append(f"{gap.text}: {error.message if isinstance(error, Refusal) else error}")
            continue
        run.save()
        repaired.append(f"{gap.text}. {done}")
        commit = gap.commit or commit


def _settle(run: Run, gap: Gap) -> str:
    settled = krun_sweep.settle_planned(run)
    made, dropped = ([f"{item['type']} {item['name']}" for item in settled if (item["state"] == "created") is there] for there in (True, False))
    return " ".join([*([f"It exists, so it is recorded now: {', '.join(made)}."] if made else ()),
                     *([f"It was not made, so it was dropped: {', '.join(dropped)}."] if dropped else ())])


def _remove_leftover(run: Run, gap: Gap) -> str:
    outcome = kw.remove_throwaway(run, kw.leftover_throwaway(run))
    if not outcome.removed:
        raise Refusal("still-in-use", outcome.why, (gap.name,))
    return "It held nobody's work and was removed."


def _abort(run: Run, gap: Gap) -> str:
    kw.abort_merge(run)
    return "It was taken back. The task is still committed and is merged again with `krun integrate`."


def _adopt_merge(run: Run, gap: Gap) -> str:
    kw.record_merge(run, gap.task, gap.commit)
    return "It is recorded now and waits for the integration check."


def _adopt_task_commit(run: Run, gap: Gap) -> str:
    run.record["tasks"][gap.task]["attempts"][-1]["tip"] = gap.commit
    move(run, gap.task, "committed")
    return "It is recorded now."


def follow_freeze(run: Run, tree: str, commit: str) -> None:
    """Let the record follow a ``freeze`` commit with the content of ``tree``, or refuse it. Not saved.

    It may bring only a plan that ``start-checks`` has checked: that of the start, and later that of the next sprint. Otherwise
    the committed plan must be unchanged.
    """
    known, following = run.record["plan"], run.record["nextPlan"]
    if following and following["done"] and plan_hash(run, tree, following["path"]) == following["sha256"]:
        run.record["earlierPlans"].append(dict(known))
        known.update(path=following["path"], sha256=following["sha256"])
        run.record["nextPlan"] = None
    else:
        want = kw._plan(run).sha256 if known["commit"] else known["sha256"]
        if not known["path"] or krun_plan.load_plan(run.repo, tree, known["path"], codex_builds=run.record["codexBuilds"]).sha256 != want:
            why = ("the committed one. Only a contract commit changes that, and the plan of a next sprint needs start-checks first"
                   if known["commit"] else "the one that start-checks checked. Run start-checks again")
            raise Refusal("other-plan", f"the plan in this freeze commit is not {why}", (known["path"] or commit,))
    known["commit"] = commit


def plan_hash(run: Run, tree: str, path: str) -> str | None:
    """The hash of a plan as a commit or tree holds it. None when it holds none that can be read."""
    try:
        return krun_plan.load_plan(run.repo, tree, path, codex_builds=run.record["codexBuilds"]).sha256
    except Refusal:
        return None


def _adopt_kind_commit(run: Run, gap: Gap) -> str:
    """Record a ``freeze``, ``contract`` or ``closeout`` commit as ``commit`` would have."""
    known, trailers = run.record["plan"], _commit(run, gap.commit).trailers
    kind = trailers["Kata-Kind"][0]
    if kind == "freeze":
        follow_freeze(run, gap.commit, gap.commit)
    elif kind == "contract":
        plans = [krun_plan.load_plan(run.repo, commit, known["path"], codex_builds=True) for commit in (known["commit"], gap.commit)]
        for task in trailers.get("Kata-Invalidated", []):
            if krun_record.task_state(run, task) != "not-started":
                move(run, task, "not-started")
        if plans[0].sha256 != plans[1].sha256:
            known["commit"] = gap.commit
    run.record["integration"]["commit"] = gap.commit
    return "It is recorded now."


def _clear_record(run: Run, gap: Gap) -> str:
    """Only this worktree's own record goes. Records of other missing worktrees stay."""
    outcome = kw.remove(run, next(item for item in run.record["items"] if item["id"] == gap.item))
    if not outcome.removed:
        raise Refusal("still-recorded", outcome.why, (gap.name,))
    return "Only that record was cleared."


def _back_to_unverified(run: Run, gap: Gap) -> str:
    move(run, gap.task, "unverified")
    return "Nothing is left to commit, so the task needs a new attempt."


_REPAIRS = {
    "planned": _settle, "throwaway": _remove_leftover, "merging": _abort, "merge-made": _adopt_merge, "kind-commit-made": _adopt_kind_commit,
    "commit-made": _adopt_task_commit, "half-removed": _clear_record, "work-gone": _back_to_unverified,
}
