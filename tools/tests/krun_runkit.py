"""A run to test with: a repository, a frozen plan and an open ``Run``.

Import it as a module (``import krun_runkit``); it holds no tests and no pytest fixtures.
"""
from __future__ import annotations

import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import NamedTuple

import yaml
from krun_testkit import USUAL_APPROVAL, make_deps, make_repo, plain_git

import krun_env
import krun_plan
import krun_record

RUN_ID = "20260102-sample-0a1b"
SESSION = "session-1"
PLAN_PATH = ".planning/specs/sample/PLAN.md"

#: Two tasks, the second after the first.
TASKS: Mapping[str, object] = {"T1": ["a.txt"], "T2": {"ownership": ["b.txt"], "depends_on": ["T1"]}}


class Made(NamedTuple):
    repo: Path
    commit: str  # the commit that holds the frozen plan
    run: krun_record.Run


def plan_text(tasks: Mapping[str, object] = TASKS, *, status: str = "FROZEN") -> str:
    """A plan. Each value of ``tasks`` is the list of owned files, or a mapping with the plan's field names.

    A task without ``verify`` gets a command that passes. ``installs`` is true or left out.
    """
    fields: dict = {"status": status, "ownership": {}, "verify": {}}
    for task, given in tasks.items():
        given = dict(given) if isinstance(given, Mapping) else {"ownership": list(given)}
        given.setdefault("verify", [{"command": "true"}])
        if given.pop("installs", False):
            fields.setdefault("installs", []).append(task)
        for name, value in given.items():
            fields.setdefault(name, {})[task] = value
    return f"---\n{yaml.safe_dump(fields, sort_keys=False)}---\n\n# Sample plan\n"


def make_run(
    tmp_path: Path,
    tasks: Mapping[str, object] = TASKS,
    host: str = "codex",
    *,
    deps: krun_env.Deps | None = None,
    session: str | None = SESSION,
    files: Mapping[str, str] | None = None,
    config: Mapping | None = None,
    worktree: bool = False,
    **record: object,
) -> Made:
    """A repository on ``main`` whose last commit holds the frozen plan, and a run ``RUN_ID`` in it.

    The run is past ``start-checks``: the plan's path, commit and hash are recorded, ``<run>/inputs/`` holds
    the plan, ``INTENT.md`` and ``kata.config`` (``config``), and ``startingCheck.done`` is true. The last two
    also lie in ``<main>``, ignored by Git. ``files`` are committed too. ``record`` gives further top-level fields of
    ``record.json``; a mapping is laid over the sample's.

    ``worktree`` also makes the integration branch and its worktree at the plan's commit and records both.

    The returned ``Run`` can be changed and saved, but the mutex is free, so ``open_run`` works beside it. A
    ``Run`` from ``open_run`` has its own copy of the record.
    """
    deps = deps or make_deps()
    text = plan_text(tasks)
    ignore = {".gitignore": ".kata/\n/INTENT.md\n/kata.config\n"}
    repo = make_repo(tmp_path, files={**ignore, **(files or {}), PLAN_PATH: text})
    commit = plain_git(repo, "rev-parse", "HEAD")
    plan = krun_plan.load_plan(repo, commit, PLAN_PATH)
    known: dict = {
        "runId": RUN_ID, "host": host, "attended": True,
        "approval": {**USUAL_APPROVAL, "chosen": "automatic", "status": "operator-stated"},
        "start": {"ref": "main", "commit": commit},
        "refsAtStart": {"refs/heads/main": commit},
        "main": {"branch": "main", "commit": commit},
        "integration": {"commit": commit},
        "plan": {"path": PLAN_PATH, "commit": commit, "sha256": plan.sha256},
        "startingCheck": {"done": True},
    }
    for name, value in record.items():
        old = known.get(name)
        known[name] = {**old, **value} if isinstance(old, dict) and isinstance(value, Mapping) else value
    inputs = {
        krun_record.INTENT_INPUT: "# Intent\n",
        krun_record.CONFIG_INPUT: json.dumps(dict(config or {"mode": "essential"}), sort_keys=True, indent=2) + "\n",
    }
    for name, content in inputs.items():
        (repo / name).write_text(content, encoding="utf-8", newline="\n")
    with krun_record.create_run(repo, known, session, deps=deps) as run:
        for name, content in {**inputs, krun_record.PLAN_INPUT: text}.items():
            krun_env.write_in(run.dir, f"inputs/{name}", content.encode())
        if worktree:
            branch = run.record["integration"]["branch"]
            path = repo / ".kata" / "worktrees" / RUN_ID / "integration"
            plain_git(repo, "worktree", "add", "-q", "-b", branch, os.fspath(path), commit)
            for kind, name in (("branch", branch), ("worktree", os.fspath(path))):
                krun_record.set_item(run, krun_record.plan_item(run, kind, name, "integration"), "created")
            run.record["integration"]["path"] = os.fspath(path)
    return Made(repo, commit, run)


def attempt(run: krun_record.Run, task: str = "T1", **fields: object) -> dict:
    """What ``move(run, task, "running", attempt=...)`` needs. No branch or worktree is made."""
    number = len(run.record["tasks"].get(task, {}).get("attempts", [])) + 1
    name = task if number == 1 else f"{task}-attempt{number}"
    run_id = run.record["runId"]
    return {
        "branch": f"kata/{run_id}/task/{name}", "path": os.fspath(run.repo / ".kata" / "worktrees" / run_id / name),
        "base": run.record["start"]["commit"], "worker": "codex-native", **fields,
    }


def put_in_state(run: krun_record.Run, task: str, state: str) -> None:
    """Bring a task that has not started into ``state`` through allowed moves only. Saves nothing."""
    if state == "not-started":
        return
    if state == "parked":
        krun_record.ask(run, "task", "Which one?", task=task)
        return
    steps = ["unverified", "verified-uncommitted", "committed", "merged-check-pending"]
    krun_record.move(run, task, "running", attempt=attempt(run, task))
    if state == "running":
        return
    last = state if state in ("merged-check-failed", "merged-and-checked") else None
    for step in steps[: None if last else steps.index(state) + 1] + ([last] if last else []):
        krun_record.move(run, task, step)
