---
name: kata-worktree
description: >-
  Per-owner git worktree isolation for concurrent, plan-faithful execution. Use when an orchestrator must
  run multiple task-owners in parallel without collision, or build on a branch without disturbing a
  human's active checkout. Covers creating/removing worktrees, per-task branches, clean disjoint merges,
  and the cross-repo rule (isolate the TARGET repo, not the harness repo).
license: Apache-2.0
version: 0.3.1
category: coordinate
status: beta
agnostic: true
cost-weight: 1
allowed-tools: [Bash, Read]
source: adapted-from CryptoPortfolioPlanner worktree proof (LESSONS-LEARNED L2/L3)
tags:
  - kata/coordinate
  - kata/spine
  - worktree
  - isolation
  - git
---

# kata-worktree — isolate every concurrent owner

Concurrent code agents corrupt shared state ([[LESSONS-LEARNED]] L3) and clobber each other's files. Git
worktrees give each owner a private working tree on its own branch while sharing one object store — the
right isolation primitive ([[LESSONS-LEARNED]] L2).

## Rules
- **Every task gets its own worktree,** also a task that runs alone. Every new attempt gets a new one. Nobody builds in the integration worktree.
- **Only `krun` makes, merges and removes worktrees.** Never do it by hand, and never use another tool for it. [[kata-orchestrate]] § The run command: krun says how to call it, what each exit code means, and what to do if it is missing.
- **Branch from the remote default branch, land through a pull request.** Fork points come from
  `origin/<default>`: give its commit to `krun begin` as the starting commit. Integration and task branches never merge into the default branch locally. The
  route to the default branch is [[kata-gitops]] (PR, CI, review, the human's go-ahead).
- **Never disturb the human's checkout.** Do not `git checkout` in a working tree someone else is using.
  Create *new* worktrees instead; the human's active branch stays untouched.
- **Isolate the TARGET repo, not the harness repo.** When the orchestrator's session repo differs from the
  repo being built, give the *target* repo to `krun` with `--repo`, by absolute path. (Generic "worktree the
  current repo" helpers will isolate the wrong repo.)
- **Disjoint file ownership = conflict-free merge.** If the plan's partition is truly disjoint, task
  branches merge into the integration branch with no conflicts. A conflict means ownership was violated —
  stop and escalate, don't hand-resolve.
- **Pin line endings** (`.gitattributes eol=lf`) so build/handoff sizes stay deterministic
  ([[LESSONS-LEARNED]] L1).

## Recipe

These are the calls that concern worktrees, in the order of a run. [[kata-orchestrate]] says when each one is due and what comes between them: checks, commits and questions.

1. `krun begin` makes the integration branch at the starting commit and its worktree. The operator's
   checkout stays as it is. [[kata-orchestrate]] § Run start has the whole call for each host.
2. `krun task-start --task <task>` makes the branch and the worktree of one task, from the present integration commit. It returns the absolute path.
   Installed npm packages are linked into it. A Python `.venv` is not: on Claude Code start the tests in the worktree with `<main>/.venv/bin/python -m pytest`
   (on Windows `<main>\.venv\Scripts\python.exe`), and put that into the worker's brief. If the project is installed there in editable form, make sure that the worktree's code is imported.
3. `krun integrate --task <task>` merges the committed task into the integration branch. With disjoint files there is no conflict. If there is one, the merge is taken back and the call is refused.
4. `krun task-start --task <task> --retry` makes a new worktree on a new branch for a replacement, once the stop of the old worker is settled. The old attempt stays where it is.
5. `krun sweep` removes what is finished. `krun close` ends the run and removes the integration worktree last.

If the integration worktree was changed by something else, `krun restore-integration` brings it back to its recorded commit.

## Removing worktrees

`krun` removes a task worktree only when its work is merged, the integration check passed after that merge, nothing in it is uncommitted or untracked, and no program still uses it.
It does so right after the integration check that finishes the task, and again with `krun task-start`, `krun integrate`, `krun sweep` and `krun close`.

- A removal is never forced. What does not meet the rule is kept and listed with its size and the reason. A dirty worktree is not touched at all; a clean one that stays loses only its build output.
- `krun reclaim` lists what older runs and other tools left in this repository. It removes only what is clean, on a remote and in no active session, and only with the operator's answer.
- Before you remove a worktree or clone that `krun` did not make: `git status --porcelain`, then `git rev-list --max-count=1 HEAD --not --remotes`. If either prints something, or a session may still use it, skip it and tell the operator. Git refuses to remove a worktree with work in it; never override that.
- `krun` deletes no branch. A stopped or parked attempt keeps its worktree and branch until the operator deals with it.
- Never delete a worktree or `.kata/` yourself. Unfinished work can exist there and nowhere else.
- To undo a run, leave the integration branch unmerged. The operator's checkout never moved.

## Hand back to the orchestrator
Report each worktree path + branch on the board ([[kata-board]]) so the orchestrator can route subagents to
exact paths and track ownership.
