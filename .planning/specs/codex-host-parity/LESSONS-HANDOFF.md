# Lessons of the Codex host parity run, for later synthesis

Written at the end of the run of 2026-12-27. The run had no vault (ledger D2). The operator
turns these entries into notes later. Nothing here changes a skill yet; that is work for `kata-improve`.

## What happened, and what follows from it

| # | What happened | What it cost | Rule to keep |
|---|---|---|---|
| 1 | Several builders ran the full test suite at the same time in their own worktrees, and the computer overheated | The build stopped | Limit parallel work by measured load and heat, not by a fixed number of builders. Builders differ: one that edits text costs nothing, one that runs a suite uses every core. The conductor runs the full suite once, after a merge |
| 2 | A test command ended in a pipe, so its exit code was that of `tail`. A failing test was merged | One bad merge | Write the output to a file, read the exit code of the test program, then show the file |
| 3 | `set -e` did not stop a chain of commands in `zsh`, and a pattern without a match ended a whole command line. A commit was made although no test had run | One commit without proof | Before a commit, look for the line that gives the number of tests. No line, no commit |
| 4 | A new test failed because of a typing error in the test, not because of the defect | A fix that proved nothing | Read why a test is red before writing the fix |
| 5 | A stand-in for a module accepted arguments that the real module refused | Two tasks passed alone and did not fit together | A stand-in takes its signature from the real function. After a merge, at least one test uses both real sides |
| 6 | Source files were edited while a test run was reading them | A confusing failure | One worktree for the test run, another for the edits |
| 7 | The script that started the CLI trials put the project's environment on `PATH`. In the app `python` was missing | A defect that passing CLI trials hid (AM-86) | Try each surface the way a user starts it. A test launcher must not help |
| 8 | Hooks were tested with the top folder as the session's folder. A real session was in a subfolder | A hook that denied an existing handoff, for as long as it has existed (AM-88) | Give hooks the folders that sessions really have: top, subfolder, linked worktree, no project |
| 9 | Twelve rounds of design review still found gaps, each in text written for the round before | The operator ended it (D40), and Kata's convergence rule was not met | Proposal: after three rounds, build the disputed part small and try it. Review what was built |
| 10 | Four fresh reviewers found three blockers in the finished build, in ordinary situations. More than 8,000 passing tests had not | Another round of fixes (AM-72 to AM-84) | A green suite written by the builders is not an outside look. Keep the independent review after the last merge |
| 11 | The first real runs found three more defects (AM-85 to AM-87) | Little, because nothing was published yet | Real trials belong before the claim. Until then the documents say "not yet verified" |
| 12 | The gate asks for a proof that tests can fail. The plan had no task that writes it, and the conductor noticed only at the final evaluation | A late, long extra run | The plan names who writes `mutation.json`, and when |

## About Codex, as seen with 0.180.0-alpha.5.1

- In these trials the app ignored `approvals_reviewer` in the project's settings. The operator chooses in the chat, and it counts from the next message.
- Stopping a worker leaves its programs running. Kata has to look for them itself.
- In `codex exec` a read-only setting for a worker was not enforced. An evaluator's edits can only be detected.
- After an interruption a new chat knows nothing. Everything that a run needs has to be in files.

## Left for later

- Kata Notify: https://github.com/taurran/kataharness/issues/80.
- A model ladder for Codex (D13), the mapping of plain JavaScript (D17), runs in the app's own worktree mode (D20).
- Codex workers of Claude Code get the unfiltered `PATH` (`tools/kata_dispatch.py`), see the closeout report.
- The Git guard hook does not resolve shell variables in a path.
- An operation for the final security scan on Codex.
