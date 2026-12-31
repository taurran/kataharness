---
name: kata-gitops
description: >-
  Git operations procedure for every kata run and every agent: how code gets from a working tree onto
  the default branch. GitHub Flow — branch, commit small, push the branch, open a pull request, CI
  green, independent review, the human's explicit go-ahead, merge, delete the branch. Agents may open
  pull requests but never commit, merge or push to the default branch. Use whenever you are about to
  branch, commit, push, open or merge a pull request, tag a release, set up a new repository, or undo
  a change that already landed — even if the user only says "ship it", "merge it" or "push this".
license: Apache-2.0
version: 0.2.1
category: coordinate
status: beta
agnostic: true
cost-weight: 1
allowed-tools: [Bash, Read]
source: owner ruling 2026-12-03 (no direct writes to master; align with industry practice); GitHub Flow; Conventional Commits 1.0; SemVer 2.0
tags:
  - kata/coordinate
  - kata/spine
  - git
  - pull-request
  - branch-protection
---

# kata-gitops — the only road to the default branch is a pull request

The default branch (`master` or `main`) is always releasable. Nothing reaches it except through a
pull request that passed CI, got an independent review, and got the human's explicit "yes, merge it".
This holds for agents, conductors and workers alike — and for "tiny" changes like a README, which is
exactly when the shortcut gets taken.

Why it matters: a direct commit skips CI, skips review, leaves no discussion record, and can only be
undone on a pushed branch by a history rewrite or a revert commit. A PR costs a minute and keeps every
change reviewable and reversible.

## The rule, in one table

| Action | Agent may do it? |
|---|---|
| Create a branch, commit on it, push it | Yes |
| Open a pull request (draft or ready) | Yes |
| Commit, merge, cherry-pick or revert while the default branch is checked out | **No** |
| Push to the default branch | **No** |
| Merge a pull request into the default branch | **Only after the human says so, for that PR** |
| Force-push | Only `--force-with-lease`, only on your own unshared branch |
| Rewrite history of the default branch or any shared branch | **No** — revert instead |
| Delete the default branch, change rulesets, bypass required checks | **No** — human only |

A human's earlier "yes" covers the PR it was given for, not the next one.

## 1. Branch

- Start from the up-to-date default branch: `git fetch origin` then branch from `origin/<default>`.
  Do not check out the default branch in a tree someone else is using — create a worktree
  ([[kata-worktree]]).
- Name: `<type>/<short-topic>` in lowercase with hyphens — `feat/delta-gate`, `fix/knock-threshold`,
  `chore/deps`, `docs/readme`. Phase work may use `phase-2/<topic>`. The branches of a
  Kata run carry its run id: `kata/<run-id>/integration` and `kata/<run-id>/task/<task>`. `krun` makes and names them; do not rename them.
- One branch, one purpose. Unrelated fixes found on the way get their own branch.

```bash
git fetch origin
git worktree add ../<repo>-<topic> -b feat/<topic> origin/master
```

That is for work outside a Kata run; in a run `krun` makes every worktree. Remove it when its branch is merged: `git worktree remove ../<repo>-<topic>`, never with `--force`, and only
when `git status --porcelain` is empty there and no commit of it is missing on the remote.

## 2. Commit

- Commit as you go: each commit one logical change that builds and passes its tests.
- Message: Conventional Commits — `feat:`, `fix:`, `refactor:`, `docs:`, `test:`, `chore:`, `ci:`,
  optional scope (`feat(gate): …`), imperative subject under ~72 characters, body says *why*.
  A breaking change gets `!` (`feat!:`) or a `BREAKING CHANGE:` footer.
- Stage named files only (`git add path/a path/b`). Never `git add -A` / `git add .` blindly.
- Before every commit look at `git diff --cached`: no secrets, keys, tokens, `.env`, credential
  files, large binaries or generated output.
- Never `--no-verify` to get past a hook; fix what the hook found.

## 3. Push the branch

- First push: `git push -u origin <branch>`. While a Kata run is open, its push block may refuse this (section 10).
- **Secret scan before the first push of a branch** — the run's scanner if configured, else at least a
  pattern search of the diff against `origin/<default>` for keys, tokens and private keys. Pushed
  secrets must be rotated, not just deleted.
- Rebasing your own unshared branch onto a newer default branch is fine; then push with
  `--force-with-lease`. Once anyone else builds on the branch, stop rewriting it — merge the default
  branch in instead.

## 4. Open the pull request

- `gh pr create --base <default> --head <branch>` — use `--draft` while work is still moving.
- Body (the repository's `.github/pull_request_template.md` when present):
  **What** changed · **Why** · **Test evidence** (commands run and their result) ·
  **Risk and rollback** · linked issue or decision record.
- Keep PRs small enough to review in one sitting; split stacked work into stacked PRs.

## 5. CI and review

- Required checks must be green. A red check is fixed on the branch, never bypassed or re-run until it
  happens to pass.
- Review by someone other than the author: a person, or a fresh-context reviewer
  ([[kata-review]] / [[kata-evaluate]]) that did not write the change. Resolve every review thread.
- Address findings with new commits on the branch.

## 6. Merge — the human's call

1. Report to the human: PR link, CI state, review verdict, anything still open.
2. Wait for an explicit go-ahead for **this** PR.
3. Merge on the platform (`gh pr merge <n> --merge` or `--squash`), never by a local merge into the
   default branch followed by a push.
   - `--squash` for a noisy branch whose commits do not matter one by one (allowed, never forced).
   - `--merge` (merge commit) for integration branches and multi-commit work whose history matters.
   - Rebase-merge only if the repository already uses it.
4. Delete the branch after merge (`--delete-branch`, or the platform's auto-delete), then remove its
   worktree and `git fetch --prune`.

## 7. Undo something that already landed

- On the default branch or any shared branch: `git revert <sha>` on a new branch, then a PR. Never
  `reset --hard` plus force-push.
- Local, unpushed mistakes on your own branch may be reset or amended freely.
- If a direct write to the default branch already happened and was pushed: do not rewrite it. Record
  it as an exception in the project's decision log, and fix anything wrong with a follow-up PR.

## 8. Releases

- Tag only commits on the default branch, after their PR merged: annotated SemVer tags
  (`git tag -a v1.4.0 -m "…"`). Major = breaking or new phase, minor = feature, patch = fix.
- Update `CHANGELOG.md` in the PR that prepares the release.
- Pushing the tag (`git push origin v1.4.0`) or publishing a release is the human's call, like a
  merge: propose the tag and its message, and push it only on their explicit yes.

## 9. Protect the default branch (once per repository)

On the hosting platform turn on a ruleset for the default branch:
- require a pull request before merging (0 approvals is fine for a solo repository; dismiss stale
  approvals; require conversation resolution);
- require status checks once CI exists, named exactly as the CI jobs report them;
- block force-pushes and deletion;
- allow the merge methods the project uses.

```bash
gh api repos/<owner>/<repo>/rulesets -X POST --input ruleset.json
```

Changing rulesets is a security setting: an agent proposes it and the human approves it. Where the
platform plan cannot protect the branch (for example private organization repositories on a free
plan), say so plainly and rely on the local guard below until it can.

## 10. Local guard (agents)

`tools/git_guard.py` refuses the forbidden writes before they happen:

- **Claude adapter:** the `PreToolUse` hook `adapters/claude/hooks/kata-git-guard.py` (registered in
  `adapters/claude/settings.snippet.json`) denies a Bash/PowerShell command that would commit, merge,
  cherry-pick, revert or am on the default branch, push to it (any refspec form, including wildcards),
  delete it, move its ref (`branch -f`/`--move`, `update-ref`), or plain force-push. It follows command
  chains, subshells, `cd`/`Set-Location`, `git -C`, redirections, wrappers such as `sudo`/`env`/
  `xargs`/`&`, and nested `bash -c` / `pwsh -Command` strings; quoted commit messages and heredoc
  bodies are never read as commands.
- **Conservative on switches:** a command line that switches onto the default branch anywhere, or
  starts on it, refuses every later commit in that line — even `git switch -c feat/x && git commit`
  run from master. Run the switch as its own command, then commit.
- **Not detected — your discipline, backstopped by the ruleset:** `gh pr merge` without the human's
  go-ahead; `git pull` creating a merge commit on the default branch; local `reset`/`rebase`/amend
  on it (harmless until pushed, and that push is refused); `git -c` config injection; anything hidden
  in aliases, scripts or variables.
- **Any tool, git-native:** call `python <harness>/tools/git_guard.py pre-commit` from
  `.git/hooks/pre-commit` and `… pre-push` from `.git/hooks/pre-push`. Installing a git hook changes a
  repository's configuration, so the human approves it.

### The push block of an open run

With the operator's agreement, `krun begin` sets a `pre-push` hook for the length of the run. It refuses **every** push from this
repository, also of branches that have nothing to do with the run, because a worker could otherwise publish unchecked work.

- **A push is refused by it:** wait. `krun close` removes the block; in a sprint series that comes with the final sprint. If the operator needs
  to push earlier, tell them what the block is and let them decide about the run.
- **Never** use `--no-verify`, remove the hook or change `core.hooksPath` to get past it. Git would allow that: the block guards
  against mistakes, it is not a lock.
- **It is not always there.** Kata never replaces a `pre-push` hook that the project has, and sets none when `core.hooksPath` is
  set or the operator said no. It then says that no block is active. Push nothing of the run before it is closed, with or without a block.
- After `krun close`, push the branch and open the pull request as sections 3 and 4 say, each with the approval it needs.

The guard is best-effort command parsing and fails open on its own errors; the platform ruleset is the
hard layer. There is no agent override: when the default branch truly must be written directly, the
human does it, and it is recorded as an exception.

## Repositories with no remote

The same discipline locally: work on branches, keep the default branch clean, merge only on the
human's word (`git merge --no-ff <branch>` run by or for the human), and record the decision.

## Checklist before saying "done"

- [ ] Work is on a non-default branch, committed in logical Conventional Commits.
- [ ] Diff and secrets checked; branch pushed.
- [ ] PR open with what / why / test evidence / risk and rollback.
- [ ] CI green; independent review done; threads resolved.
- [ ] Human asked to merge — not merged without their yes.
