# Closeout: Codex host parity

Run of 2026-12-27, kind `version-up`, advanced mode, one shot. Claude Code conducted it by hand, without a run record, because the command that keeps such records was
built in this run.

## The goal

You wanted Kata Harness to work on the Codex CLI and in the Codex app the way it works on Claude Code, with each surface verified separately.

## What changed

**To let Codex conduct a run,** Kata now has one command, `krun`, for every step that must not depend on what a chat remembers: starting, checking, committing, merging,
evaluating, going on after an interruption, cleaning up and closing. A run keeps a record next to the Git data, so another chat can take over.

**To keep work safe,** work of a task is accepted only when it stays in the files of that task and its check passed. The merged state is checked again in a separate copy. An evaluator's edits are found and taken back.
A stopped worker is replaced only when Kata finds none of its programs. An installed copy that was altered is refused.

**To stop the repository from growing,** a finished run removes its worktrees and temporary copies, and names each thing that it kept and why. It never deletes unfinished work, and no branch that holds work.

**To support TypeScript,** Kata reads Vitest and Jest results, maps TypeScript code, and checks contracts and file ownership in it. A real run with it was made on the Codex CLI only; for Claude Code and
for projects that mix languages there are automatic tests. Kata itself stays Python.

**On Claude Code** some things changed on purpose: every task gets its own worktree, `krun` makes the worktrees and merges, stopped attempts are kept until they are replaced, a hard reset is no longer offered, and the
closeout files are in another place. After a compaction Kata stays silent in projects that do not use it, and it finds the handoff and the board from a subfolder. The Git guard still acts in every repository.

## Did it reach the goal?

The independent evaluator's verdict, word for word:

> UNVERIFIED: at 5bbedaa I found no failing criterion and no open defect that blocks on macOS, the full-suite log shows 8,794 passed, 0 failed and 3 skipped, and 51 mutation records are clean, but several acceptance
> criteria were not observed on every surface, so this is not a PASS and those points go to the operator (D4).

That is not a pass and not a failure. The verdict is about that commit. Later came documents, and the fixes that
the automatic checks of the pull request asked for. The evaluator did not see those.

| Criterion | Codex CLI | Codex app | `codex exec` |
|---|---|---|---|
| 1. A chain of three tasks and an independent one finish without help | seen; no sign of help in the records | seen; no sign of help in the records | seen |
| 2. A failed check blocks dependent tasks | seen | seen | not tried |
| 3. Workers stay in their own files | seen | seen; the name of the refused file on screen only | not tried |
| 4. Going on after an interruption or a compaction | seen | seen; the compaction itself on screen only | not tried |
| 4. Going on after a lost connection or a closed window | not tried | not tried | not tried |
| 5. Approval stops hold, questions reach the operator | seen, partly on screen only | seen, partly on screen only | not tried |
| 6. An evaluator's change is found | seen | seen | not tried |
| 7. A stopped worker is confirmed stopped | seen | seen | not tried |
| 8. The installation is complete, altered copies are refused | refusal: screen capture; list of skills: seen by the conductor, no record | both seen by the conductor, no record | not tried |
| 10. Works without `/goal` | seen | seen | seen |
| 11. TypeScript | seen, with Vitest | not tried | not tried |
| 12. Nothing unexplained is left behind | seen | seen | seen |

Criterion 9, Claude Code still works, is **unverified as planned**. The tests pass. The planned session in a test project was not possible, because the `claude` command on that computer is not signed in.
In a session of the desktop app the hook named the handoff from the top folder and wrongly denied it from a subfolder (AM-88). The corrected hook was only run by hand. `/kata-status` started, but there was no
board that it could show.

"Seen" means one trial, rarely two, in a small disposable project on macOS.

## Risks and open points

- **Not tried at all:** Windows, Linux, Jest in a real project, package installs with a real download, a long run, a large repository, and Kata's hooks in a real Codex session.
- **Two builds were tried.** `codex exec` and part of the CLI trials used `48574b6`, the later ones `52a71c3`.
- **The last change to the sandbox call (AM-89) was used in one complete run,** in the app, after the evaluation (`BUILD-NOTES.md`, last section).
- **The design review was ended by the operator (D40).** Kata's rule, two clean rounds in a row, was not met. Independent reviews of the plan and of the finished build followed.
- **No security scanner was available,** so no scan was made. `ruff` was not run before the pull request; its first run there found nine points of style, all settled.
- **The Git guard hook of Claude Code** does not resolve shell variables in a path, so it misses a commit to `main` that is written that way.
- **Older than this run:** Codex workers that Claude Code starts get the unfiltered `PATH` (`tools/kata_dispatch.py`). If the operator's shell has a project folder on it, a program there could be started outside the
  sandbox. Found by reading, not reproduced; `master` does the same. Left for later.
- **Settled after the closeout (D41, AM-104):** Kata no longer has a sandbox rule of its own. Tests and hooks run with the sandbox setting of the operator's Codex session. With the usual setting a test that connects to
  this machine now fails; the operator can allow network access in Codex. The runs in this report were made with the old rule.
- **In the app** the operator has to choose "Approve for me" in the chat before an unattended run.
- More limits are in `docs/platforms/codex-cli.md` and `BUILD-NOTES.md`.

## Evidence

- Suite: 8,794 passed, 3 skipped, 0 failed at `5bbedaa`. The skipped ones: two that apply only to Windows, and one combination that cannot occur. Validator: 50 skills, 0 errors.
- Proof that the tests notice a defect: `evidence/mutation.json`. One line at a time was removed, in 26 modules, and a test failed for
  51 of 52 chosen lines. The other one, `krun_checks.py:907`, repeats a refusal that follows a few lines later, so its removal changes nothing that a user sees. The lines are a sample chosen by the conductor. Some records
  only show that a function is used, not that a rule is guarded.
- Base `b09dd90`, still the public `master`. About 200 files.
- Trials: table and notes in `adapters/codex/README.md`; differences from the plan in `BUILD-NOTES.md`, last section. The projects are on the operator's computer, not in the repository.
- Decisions: `GRILL-LEDGER.md` (D1 to D40, EV-1). Changes to the frozen design: `DESIGN.md`, section 13 (AM-1 to AM-103; those from AM-90 on came after the evaluation, from the first run of CI on Windows and from preparing a run there).
- Lessons for later: `LESSONS-HANDOFF.md`.

## Undo

Leave the branch `feat/codex-host-parity` unmerged. After a merge: revert the pull request, then run the installer again.

## Next

1. The operator decides whether the points that were not tried are acceptable for the pull request.
2. Pushing and opening the pull request each need the operator's agreement.
3. Kata Notify stays in https://github.com/taurran/kataharness/issues/80.
