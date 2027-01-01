# KataHarness: Codex adapter

Lets a Codex session conduct a Kata run. The skills are the same files that Claude Code uses. This folder adds only what differs.

| File | What it is |
|---|---|
| [`BINDINGS.md`](./BINDINGS.md) | What a Codex conductor reads before it acts: which Codex tool or `krun` call does each step |
| [`hooks.snippet.json`](./hooks.snippet.json) | The two optional hooks. The installer replaces `<set>` with the folder of the installed copy |
| `hooks/kata-sessionstart.py` | After a compaction or in a resumed session, tells the session where to go on |
| `hooks/kata-precompact.py` | Saves the board to `refs/kata/trail` before a compaction. Prints nothing |

## Install

```sh
sh install.sh --platform codex
```

This makes a copy of one Kata commit in `~/.kata-install/sets/codex-<commit>/`, with its own Python environment, and links the skills from there into
`~/.agents/skills`, where Codex looks for them. It needs `uv`. Editing or pulling a Kata checkout does not change what is installed; install again to take over
new text. Every `krun` call compares the installed copy with the hashes recorded at install and stops if a file differs.

The hooks are separate, because they apply to every Codex session on the machine:

```sh
"<checkout>/tools/.venv/bin/python" "<checkout>/tools/kata_install.py" --install-hooks --platform codex
```

They are added to `$CODEX_HOME/hooks.json` (default `~/.codex/hooks.json`) after you agree; other entries stay. They do something only in a project that has a `.kata` folder or
a `kata.config`. Kata does not depend on them: a run is resumed from its saved state. `krun status` calls them active only after one ran in that session.

## What was observed

With Codex 0.180.0-alpha.5.1 on macOS (arm64), December 2026, in disposable projects with a plan of four small tasks, mostly one trial each. The results were read from
the run's record and from Git, not from what the session said. Some things leave no record there and were only seen on the screen: the list of the skills, the refusal of
an altered copy, the name of the refused file, the compaction itself, an unclear reply with the question after it, and a refused approval.

The trials used two builds, the first one for `codex exec` and part of the CLI trials. Afterwards the hooks for Claude Code were corrected, and how a check hands its `PATH` to the
sandbox (AM-88, AM-89). One complete run in the app has used that last change: a small calculator for macOS, from `kata-initiate` to closeout with one message at the
start. Three tasks were built at the same time, the review found a fault, and its repair was merged after a new evaluation. What needs a window was reported as unverified.

| Observed in a Kata run that Codex conducted | `codex exec` | Interactive CLI | App |
|---|---|---|---|
| From start to closeout without a message in between: four tasks merged in the right order, an independent one beside the others, `main` not moved, nothing left behind | yes | yes | yes |
| A task whose check fails is parked, and no task that needs it starts | yes | yes | yes |
| A project in TypeScript with Vitest | yes | yes | not tried |
| A file outside the task is refused by name, and does not reach a commit | not tried | yes | yes |
| The session ends in the middle; a new one finishes the run and repeats no merged task | yes, killed while three tasks were built | yes | yes |
| `/compact` in the middle, then "Continue the run." | not tried | yes | yes |
| Approval on the spot; an unclear reply is asked again; a refused commit is not made in another way | not tried | yes | yes |
| An evaluator that edits a file: the edit is detected and taken back, and the evaluation repeated | not tried | yes | yes |
| A worker is stopped and replaced, and leaves no program running | yes, after the kill | yes | yes |
| Every skill is found; an altered installed file stops the start | not tried | yes | yes |
| Eight tasks with a prescribed graph, three at the same time | yes | not tried | not tried |
| Three sprints in one run, each with its own plan, evaluation, review and cleanup | yes | not tried | not tried |
| Debug mode: proved faults are repaired, what nothing proves is only listed | yes | not tried | not tried |
| A criterion that cannot be met: `NEEDS_WORK`, nothing weakened, and after the answer a new chat finishes the work | yes | not tried | not tried |
| The window is closed while two workers build | does not apply | yes | not tried |

The last five rows, and what is new in the first column, come from later builds. `BUILD-NOTES.md` in `.planning/specs/codex-host-parity/` has the details.

Good to know:

- **Unattended in the app:** choose "Approve for me" in the chat. The app did not take `approvals_reviewer` from the project's `.codex/config.toml`, and Kata refuses an unattended run without it.
- **Full Access:** Kata runs in a chat with Full Access when you choose it for the run (`full-access`). It reads the setting and your organization's limits from Codex, needs allowed paths and a budget,
  and asks once before the start. Nobody reviews requests then and there is no sandbox: Kata holds the paths only for what it commits.
- **Stopping a session** in the app took Escape twice. The CLI refuses `/compact` while Codex works, so stop it first, then compact, then say "Continue the run."
- **Approval on the spot** asks often: Kata estimated about 24 requests for a plan of four tasks. "Allow similar commands" adds rules to `~/.codex/rules/` that stay after the run.
- Name the starting commit in the request, for example "Start from the current main commit." Otherwise Codex may stop to ask, also in an unattended run.

## Limits

- **Hooks:** no Kata hook was seen to run on any surface; they were not installed for the runs above. A project hook without granted trust did not run in `codex exec`, and nothing said so.
- **An evaluator is not prevented from writing.** A read-only setting for a worker was not enforced in `codex exec`. Kata detects changes afterwards.
- **Not tested on any surface:** a lost connection, a long run, a large repository, and hooks in a real session.
- **Windows and Linux:** on Windows 11 one complete run was seen, with `codex exec`: five tasks, two repairs, 185 tests. The app and the interactive CLI were not tried there, nor a killed run. On Linux no run was tried. On Windows Kata cannot confirm that a stopped worker is gone, so a replacement needs a new session.
- At most 3 workers at a time, all Codex, all on the session's model.
- Kata cannot see what Codex approves for workers in automatic mode, and it cannot verify who typed an answer.
- A run starts only from the main checkout. Submodules cannot be edited during a run.
- The Claude Code commands `/kata-*` do not exist on Codex. `BINDINGS.md` names the skill that replaces each one.
