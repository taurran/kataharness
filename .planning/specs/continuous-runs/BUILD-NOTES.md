# BUILD NOTES: continuous runs and Full Access on Codex

What was seen, where, and what was not. Dates are 2027-01-01, the surface is macOS with Codex 0.180.0-alpha.5.1.

## The refusal before this change

An installed 0.5.0 copy (`e3ad893`), a disposable repository, and a session record with the settings `never` and `danger-full-access`: `preflight` exits 0 and says nothing about it.
`begin` refuses `automatic` (attended and unattended) and `on-the-spot` with `approval-policy-differs`, also with `--accept sandbox-mode=...`, because the policy is judged first.

## The installed new copy, driven call by call

Builds `7302b95` and `bc24fd8`, each installed with its own `install.sh` into a throwaway home, every call a separate process, limits read from the real Codex. The session record with Full Access was a stand-in.

- Refused and changed nothing: another way than `full-access`, no paths or budget, another sandbox mode, another policy, the answer "No", an answer for another budget, a second `begin`, and the first answer again after the run was closed.
- One question started the run. Three writers worked at the same time. The synthesis was refused until all three studies were merged and checked, and its commit failed while it dropped two open points.
- The chat's settings were changed to automatic review: `task-start` was refused with `permission-changed`, and `status` said what to do. Another session then took the run over, with the scope and the count of the budget.
- `PASS`, `sweep`, `close`. The project's own pre-push hook was the same byte for byte, and the operator's uncommitted edits were still there.

## A live run conducted by Codex

Build `7302b95`, `codex exec` with "Approve for me", `--work documents`, five tasks (three studies, a synthesis, a handoff). Two messages from the operator: the request, and "Yes, start it." One question, no stop after it, about ten minutes,
five task starts, no repeat, verdict `PASS`, closed. The open points of the three studies were still in the handoff. The default branch was not changed.
The document checks were made stricter and more tolerant after it (`bc24fd8`); the five documents pass them too.

## Two independent reviews

The first named 13 points, among them that the answer "no" started a run and that one answer could start two. The second found 4 of them only partly closed, and 7 points in all. All are closed in `bc24fd8`, each with a test.
All test files on that build, macOS: 9284 passed, 32 skipped, coverage 96 percent.

## The way without this version

On an installed 0.5.0 copy a chat with "Approve for me" and the approval `automatic` starts, and a documents task with a plain `command` in `verify` is committed. A project without tests needs nothing more; one with tests has them run at the start.

## Not seen

- A live session that really has Full Access, in the app or the CLI. Only the operator switches that on.
- Windows: none of this ran there. The tests of whole runs with `full-access` use a shell script as Codex and are skipped on Windows. `test_krun_judge.py` (the judging of settings, limits and answers, and the talk with a child process) runs there too.
- An organization that sets limits. The answers were made up in the tests after the schema of this Codex version.
- A sprint series that goes on by itself in a live run.
