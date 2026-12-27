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

With Codex 0.180.0-alpha.5.1 on macOS (arm64), in small disposable projects, mostly one trial each. **No complete Kata run has been conducted by Codex yet.**

| Observed | `codex exec` | Interactive CLI | App |
|---|---|---|---|
| Skills in `.agents/skills` are found | yes | not tested | yes |
| Workers start; a dependent one waits, an independent one overlaps | yes | yes | yes |
| A commit from inside the sandbox is blocked | yes | not tested | yes |
| A command is approved to run outside the sandbox | yes, by Codex's automatic reviewer | yes, automatically, with no prompt shown | yes, with a prompt that names the command |
| Interrupting a worker leaves its programs running; asking the worker ends them | yes | yes | yes |
| A plain-text question; an unclear reply is asked again | not tested | yes | yes |
| Going on from saved files in a new chat | yes | yes | yes |

## Limits

- **Hooks:** no Kata hook was seen to run on any surface. A project hook without granted trust did not run in `codex exec`, and nothing said so.
- **An evaluator is not prevented from writing.** A read-only setting for a worker was not enforced in `codex exec`. Kata detects changes afterwards.
- **Not tested on any surface:** approval stops, resuming, compaction and a lost connection in a real Kata run.
- **Not tested at all:** Windows and Linux. On Windows Kata cannot confirm that a stopped worker is gone, so a replacement needs a new session.
- At most 3 workers at a time, all Codex, all on the session's model.
- Kata cannot see what Codex approves for workers in automatic mode, and it cannot verify who typed an answer.
- A run starts only from the main checkout. Submodules cannot be edited during a run.
- The Claude Code commands `/kata-*` do not exist on Codex. `BINDINGS.md` names the skill that replaces each one.
