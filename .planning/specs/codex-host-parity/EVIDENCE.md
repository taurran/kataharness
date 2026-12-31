---
spec: codex-host-parity
status: draft
opened: 2026-12-26
base: b09dd90 (public master, v0.4.0-178)
---

# EVIDENCE — Codex host parity

Labels: **LIVE** = observed in a disposable repo · **SOURCE** = read in Codex 0.180.0 source or this repo ·
**REPORTED** = someone else's report, not reproduced here. Codex under test: CLI 0.180.0-alpha.5.1 and the
desktop app that bundles it, macOS arm64. One trial per probe unless stated; none ran a real Kata conductor.

## Live probes

| # | Question | CLI (`codex exec`) | Desktop app (GPT-6.3 Astra, Medium) |
|---|---|---|---|
| P1 | Skills discovered from `.agents/skills` (symlinked) | 50 of 50 | 50 of 50 |
| P2 | `../kata-grill/RUBRIC.md` opens through a symlinked skill | Yes | Not tested |
| P3 | A→B→C plus independent D, one native worker each | Pass; A and D in parallel | Pass; A and D in parallel |
| P4 | A failed check blocks its dependent; D still finishes | Pass | Not tested |
| P5 | Commit under the normal write sandbox | Blocked, exit 128 | Blocked, exit 128 |
| P6 | Commit with `--add-dir <repo>/.git` | Still blocked, exit 128 | n/a |
| P7 | Nested `codex exec --sandbox read-only` from a sandboxed session | Fails, exit 1 | Not tested |
| P8 | `interrupt_agent` on a worker running a 40 s command | Returns `{"previous_status":"running"}`; `list_agents` then shows `interrupted`; the command was gone and its late write never happened | Not tested |
| P9 | Project `SessionStart` hook with no trust granted | Did not fire; no warning in the final message | Not tested |
| P10 | Read-only sandbox stops a file write | Yes | Not tested |

Exact errors. P5 in the main checkout, for both `git add a.txt` and `git commit -m probe`:
`fatal: Unable to create '<repo>/.git/index.lock': Operation not permitted`. In a linked worktree the path is
`<repo>/.git/worktrees/<name>/index.lock`. P7:
`Error: failed to initialize in-process app-server client: Operation not permitted (os error 1)`.

P5 ran in the root session, so **the conductor is blocked from committing too, not only workers**.
P9 also ran with `--ignore-user-config`, so it does not isolate trust as the only cause.

### Unattended commit routes (CLI `exec`, linked worktree, one trial each)

| # | Setup | Commit after asking to leave the sandbox |
|---|---|---|
| P11 | Default flags, no rules | Works; Codex's automatic reviewer approved it |
| P12 | `--approve-for-me` | Works, same reviewer |
| P13 | `--approvals-reviewer user`, nobody present | Refused: `approval request failed` |
| P14 | `approval_policy="never"` | Blocked by the sandbox |
| P15 | Project `.rules` file allowing `git add` and `git commit`, trust passed with `-c`, policy `never` | Blocked |
| P16 | A single commit script outside the workspace | Works, through the automatic reviewer |

- **Rules are unproven.** In P15 a `forbidden` rule for `git push` had no effect either, although
  `codex execpolicy check` evaluates the same file correctly. The file most likely was not loaded from per-run
  trust. Saved trust was not tried, because it changes the operator's Codex settings.
- **The sandbox does not stop every push.** In all four control runs, a push to a local bare repository in the
  temporary folder succeeded without approval. A network push was not tested.
- **Not tested:** the automatic reviewer for commits in the app; whether it can refuse; consistency over many runs.

### Checks prompted by convergence review 1 (CLI `exec`, one trial each unless noted)

| # | Check | Result |
|---|---|---|
| P17 | `uv run --offline` for Kata's tools in the sandbox | Fails, exit 2: uv cannot write its cache lock |
| P18 | The tool environment's own Python, called directly | Works, imports load |
| P19 | Worker spawned with `fork_turns: "none"` | Did not know a word given only to the conductor; `list_agents` present |
| P20 | Branch, worktrees, commit, merge, snapshot ref, worktree and branch removal in one script | Blocked in the sandbox; all nine steps passed after one automatic approval |
| P21 | Worker role configured with `sandbox_mode = "read-only"` | **Not enforced**: it wrote a file, as did the default worker used as control |
| P22 | Session record of the five app probe chats | All show originator `Codex Desktop` |

- P21 used per-run configuration. A saved, trusted project role was not tried. Kata must not claim prevention.
- The shell sees `CODEX_THREAD_ID` and `CODEX_SESSION_ID` but no surface name. An ephemeral session has no record.
- `list_agents` in the app is still unconfirmed.

### Results from trying the operator probes (CLI `exec`)

| # | Check | Result |
|---|---|---|
| P23 | Interrupt a worker that is running a program | **Program kept running, 6 of 6**, while `list_agents` said `interrupted`. This corrects P8, whose single trial suggested it ended |
| P24 | `kill` from the conductor's sandbox | Refused: `operation not permitted` |
| P25 | Ask the interrupted worker, with `followup_task`, to end its own program | Worked, 2 of 2 |
| P26 | Program after the whole Codex session ended | Gone, 4 of 4 |
| P27 | `git worktree remove` inside the sandbox | **Half-done**: folder deleted, Git record left. Reproduced without a model |
| P28 | Ordering, overlap, failed-check stop, ownership check, push block, evaluator change detection, resume from files | All passed, one trial |

### Operator probe kit, interactive CLI and app (2026-12-26, run by the agent at the operator's request)

All five probes gave the same results on both surfaces: 12 passes and the one expected failure (P23) each.

| # | Finding | CLI (interactive) | App |
|---|---|---|---|
| P29 | Order, overlap, failed-check stop, ownership check | Passed | Passed |
| P30 | Approval route | Codex approved automatically, no prompt shown | "Ask for approval" mode: a prompt naming the exact command, with Deny and Allow once |
| P31 | Interrupt leaves the program running; asking the worker ends it | Same as P23 and P25 | Same |
| P32 | Plain-text question, unclear reply asked again | Passed | Passed |
| P33 | Resume from files in a new chat | Passed | Passed |
| P34 | `list_agents`, `followup_task`, `wait_agent`, goal tools | Present | Present |

- **P35:** each session's record states its approval policy and reviewer (`on-request`, `user` in the app run).
- **P36, unexplained:** in the first app run the cleanup command was approved about one second after its request, with no
  approval I can account for. My click tool delivered late or lost clicks that day. In a careful repeat, each command
  waited at least 15 seconds and ran only after its own approval. No saved rule was found.
- The CLI saved one trust entry for the probe folder in the operator's Codex settings.

### Facts checked after convergence reviews 2 and 3 (local, no model)

| # | Check | Result |
|---|---|---|
| P37 | A worktree's `.git` file, from inside the sandbox | **Writable**. Only the project's own `.git` is protected |
| P38 | A file inside the project's `.git`, from inside the sandbox | Protected |
| P39 | `ps` and `kill -0` on another process in the sandbox | Both refused |
| P40 | `git hook run pre-commit` in the sandbox | Runs, including the project script it calls |
| P41 | `git branch --merged` with a new, untouched task branch | Lists it as merged |
| P42 | `git worktree remove` with an ignored `.env.local` inside | Succeeds and deletes the file without warning |

### Facts checked after convergence reviews 4 and 5 (local unless noted)

| # | Check | Result |
|---|---|---|
| P43 | `git add` with hooks off and a filter script in the project | The project script still ran |
| P44 | `git merge` with project hooks configured, then with hooks off | `post-merge` ran, then did not |
| P45 | `git worktree remove` with `status.showUntrackedFiles=no` | Deleted a new untracked file. With `=all` it refused |
| P46 | A linked `node_modules` with the ignore rule `node_modules/` | Shown as untracked |
| P47 | Native worker given a relative worktree path (CLI `exec`, one trial) | Started in the main checkout, then moved to its worktree and wrote there |

### Facts checked after convergence reviews 6 to 9 (local)

| # | Check | Result |
|---|---|---|
| P48 | A source file in an ignored folder inside a task's owned set | Hidden from the normal listing, then deleted with the worktree |
| P49 | A `python3 -m json.tool` filter with a worktree file named `argparse.py` | Python loaded the worktree file |
| P50 | `git add web/app.ts` when `web/` is its own repository | Exit 0, nothing staged |
| P51 | Outer `git status`, hooks off, after a same-size edit in a committed nested repository | Ran the nested repository's filter script. With `--ignore-submodules=dirty` it did not |
| P52 | Main environment's Python run directly on a separate copy of Kata's code (outside the sandbox) | Modules loaded from the copy; 252 tests in `test_kata_models.py` passed |
| P53 | A file written into a submodule's empty folder in a worktree | No Git listing showed it. `git worktree remove` exited 0 and deleted it |
| P54 | `codex sandbox -P :workspace` running a pre-commit hook, started from a normal shell | Hook saw the staged file and its exit code (3) came back. Writes outside the project and into `.git` were refused. With no profile named, even project writes were refused |
| P55 | The same inside `codex exec`: one script outside the project stages, runs the hook confined, then commits with hooks off (one trial, default approval settings) | Completed. The hook could not write outside the project, and the commit was made |
| P56 | Ignored generated hook folder (Husky-style layout, not Husky itself) in a linked worktree | The hook blocked in the main checkout. In the worktree Git could not find it, and a commit went through unchecked |
| P57 | A project `.codex/config.toml` that opens the default permission profile, then `codex sandbox` | With no profile named, a write outside the project succeeded. With `-P :workspace` named, it was refused |
| P58 | A project `.codex/config.toml` that redefines `:workspace` | Refused: "uses a reserved built-in profile prefix" |
| P59 | `codex sandbox -P :workspace` started in `.kata/worktrees/run/t1` | Could write in that worktree only. Writes to the main checkout, a sibling worktree, `.git` and the worktree's own Git folder were refused |
| P60 | Settings fields in 22 probe session records (app and interactive CLI) | Each names the sandbox mode, for example `workspace-write` |
| P61 | A web request through `codex sandbox -P :workspace` | Failed, also when the project's own config asked for network access. The same request worked in a normal shell |
| P62 | KataHarness's full suite on a separate copy, through `codex sandbox -P :workspace` | 27 failed, 4,635 passed. Causes: 4 local connections refused, 21 mutation proofs whose commands say `uv run`. The other 2, in `test_benchmark.py`, also failed outside the sandbox in that copy, and passed there after `mutation_check.py` stopped calling `uv` |
| P63 | A custom profile extending `:workspace` with network enabled and local binding allowed | Local connections worked, but a direct internet connection did too. With the `network_proxy` feature on (marked experimental) and only `localhost` allowed, local worked and direct internet was refused. Outside writes were refused |
| P64 | The full unmodified suite with P63's local-only profile, started at the project root, with `UV_CACHE_DIR` in the project, `UV_NO_SYNC=1`, `UV_OFFLINE=1` and `UV_PROJECT_ENVIRONMENT` set to the existing environment | 4,662 passed, 2 skipped, 0 failed. Modules loaded from the copy. No non-cache file in the real environment changed |
| P65 | A project `.codex/config.toml` that adds settings to a custom profile of the same name (`kata`) passed on the command line | Adding a write rule for the whole disk worked: a write outside the project succeeded. Adding all internet domains, or switching the proxy feature off, had no effect |
| P66 | The same three project settings, with the profile given a random name | No effect: local connections worked, and internet and outside writes were refused |
| P67 | From both sandbox profiles: connecting to a Unix socket outside the project (as Docker uses), and extra writable folders set in project config (`:workspace` only) | All refused. The same socket was reachable from a normal shell |
| P68 | A simulated editable install (`.pth`) that points at the main checkout's `src` | Python loaded the main checkout's module. With the worktree's `src` first on `PYTHONPATH`, it loaded the worktree's |

App tool availability in the default mode, from the session's own tool declarations:

| Tool | Available |
|---|---|
| `spawn_agent`, `interrupt_agent` | Yes |
| `close_agent` | No, absent |
| `request_user_input` | Plan mode only |
| `request_user_input_async` | Yes, not called |
| `create_goal`, `update_goal` | Yes, not called |

## Source findings
- Codex's skill parser reads only `name`, `description` and `metadata.short-description`; `allowed-tools` is ignored.
- `request_user_input` is rejected in exec mode.
- Codex's Claude importer rewrites `claude`, `claude-code` and similar to `Codex` in copied skills. Kata's own
  installer never rewrites text. Whether the importer caused the reported altered copies is **not proven**.
- PreCompact output rejects unknown fields, so Kata's `custom_instructions` output would be refused.
- Native worker limit defaults to 4 threads; research reports that this includes the root.
- `/goal`: the working model judges its own completion, and continuation ignores Kata's approval stops. A Codex
  contributor stated a plan to remove it (openai/codex#67707, 2026-12-13).

## Kata defects confirmed on the base
1. `codex_command` tells a coder which files to modify and then "do not write files"; `model=None` reaches argv.
2. `--platform codex` with no `--host-dir` links nothing and returns `ok: true` (LIVE).
3. Codex installs omit the shared `kata-grill|plan|review|diagnose` folders, so copied skills would dangle.
4. `install.sh` suggests `--host-dir ~/.codex`; Codex reads `~/.agents/skills`.
5. `contract_gate.expand_ownership_paths` returns nothing for a TypeScript-only folder, with no warning (LIVE).
6. Rendered hooks look for `.venv/Scripts/python.exe`, then bare `python`; a POSIX venv is never found.
7. The git guard has pre-commit and pre-push modes that no installer wires.
8. Six `test_kata_restore.py` tests assume git's default branch is `master`; they pass once it is set.

## Test baseline (macOS, Python 3.13.18)
- Base: 4,656 passed, 6 failed (item 8), 2 skipped; validator 50 skills, 0 errors.
- `burn/trust-model-01`: 5,370 passed, 7 failed (the same 6, plus a missing `kata-worktree` version bump against
  current master), 2 skipped. A trial merge conflicts in 7 files.

## Not established
Hooks firing or being trusted in the app · approval stops, resume, compaction and disconnect on either surface ·
a real Kata run conducted by Codex · Windows behaviour · the contents of unpublished A2A work.

## Checks made while gating the design (2026-12-27)

- **P69:** Vitest 5.1.2 matches `-t` against names joined with ` > `, while its JSON `fullName` joins with a space. A pattern built
  from `fullName` skipped nothing inside a `describe` block. `^(?! ?cart(?: > | )adds an item$)` skipped exactly that test and ran
  the other four. `--exclude <file>` left out exactly that file.
- **P70:** inside `codex sandbox`, a TCP connect to a public address failed at once with `EPERM` in both `:workspace` and the
  local-only profile; the same connect worked outside. A connect to this machine was refused with `EPERM` in `:workspace` and
  reached the local network in the local-only profile. Tested on macOS only.

## `/goal`, looked at again on 2026-12-30
The operator asked whether it exists in both programs, for later use. Nothing below changes D9.

| | Codex 0.180.0-alpha.5.1 | Claude Code 2.1.358 |
|---|---|---|
| There? | Yes: `/goal`, with `edit`, `pause`, `resume` and `clear`; feature `goals` is `stable` | Yes: `/goal <condition>`, also with `claude -p`, in the desktop app and through Remote Control |
| Who decides that it is reached | The working model itself. In new chats of the terminal `/goal` can turn on persistent mode instead, which needs a model that supports it | A small model of its own after each turn. It sees only the conversation, runs nothing and reads no file |
| Future | OpenAI plans to "deprecate and remove" it, without a date (openai/codex#67707) | Documented, no such notice (code.claude.com/docs/en/goal) |
| Used by Kata | No (D9, L47). The question before a run covers persistent mode too since AM-111 | No (D9). The question before a run is asked since AM-111 |

If Kata should use it one day: on Codex nothing should be built on it. On Claude Code it could keep an *unattended* run going, with a condition that Kata's own output shows, for example "`krun close` has answered, or `krun status` shows an open question for the
operator". It must not judge the work: that stays with the evaluator. It was not tried.
