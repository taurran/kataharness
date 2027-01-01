---
spec: codex-host-parity
status: FROZEN (2026-12-27; compiled from the frozen GRILL-LEDGER and gated by the conductor; re-frozen with the amendments of section 13)
opened: 2026-12-27
tier: advanced
base: b09dd90
ledger: GRILL-LEDGER.md
---

# DESIGN: Codex host parity

This document compiles [`GRILL-LEDGER.md`](./GRILL-LEDGER.md) (D1 to D40 and EV-1) into one build contract. Evidence
labels (P1 to P70) refer to [`EVIDENCE.md`](./EVIDENCE.md). Terms are defined in `CONTEXT.md:823`. If this file and the
ledger disagree, the ledger wins and the difference is a defect here.

How the design was reviewed: twelve review pairs ran and the last pair did not both pass. The operator closed the review
(D40). Kata's normal convergence rule was **not** met, and no report may say it was. The build plan's review must check
D5, D6, D27, D34, D35, D38 and D39 by name.

After the freeze, the plan review found defects. The conductor corrected the locks in place. Section 13 lists every change.

Conventions used here:

- `file:line` citations were opened in this worktree. **NEW** marks something that does not exist yet.
- `<main>` is the operator's main checkout. `<common>` is the repository's common Git folder. `<run>` is
  `<common>/kata/runs/<run-id>/`. `<set>` is the installed versioned copy of Kata (L30).
- "Codex builds" means a Codex worker edits files, whichever host conducts. "Codex conducts" means the conductor's session
  is a Codex session.
- "The command" is the Kata command, `krun`.
- "Park", "waive", "skip" and "expected to fix" have the meanings in `CONTEXT.md`.

## 1. Requirements

The goals file defines twelve acceptance criteria. "Both surfaces" means the Codex CLI (interactive and `exec`) and the
Codex app, each verified separately (D1, D5).

| AC | Requirement | Decisions |
|---|---|---|
| AC-1 | With Kata conducting, a dependent A→B→C chain plus an independent D finishes on both surfaces without nudging | D4, D5, D12, D13, D20, D22 |
| AC-2 | A failed check blocks dependent tasks on both surfaces | D4, D27, D39, EV-1 |
| AC-3 | Workers stay within their own files and their work is committed safely, on both surfaces | D5, D20, D23, D24, D31, D38 |
| AC-4 | Work resumes correctly after an interruption, context reset or disconnect, on both surfaces | D10, D27, D35 |
| AC-5 | Approval stops hold, and questions reach the operator in normal mode, on both surfaces | D5, D7, D26, D29 |
| AC-6 | Completion needs an independent evaluator, and a change it makes to the work is prevented or detected, on both surfaces | D4, D6, D39 |
| AC-7 | A stopped worker is confirmed stopped before it is replaced, on both surfaces | D8, D23, D27 |
| AC-8 | Installation is complete, and stale or altered skill copies are detected, on both surfaces | D11, D12, D24, D30 |
| AC-9 | Claude Code still works, including its hooks on macOS | D11, D12, D30, D38 |
| AC-10 | Kata works without `/goal`, and an optional use of it cannot bypass approvals or evaluation | D9 |
| AC-11 | TypeScript mapping, file ownership, contract checks and test results work on both Claude Code and Codex | D14, D17, D18, D19, D33, D34 |
| AC-12 | A finished run leaves no unexplained worktree or temporary copy, and never deletes unfinished work | D20, D21, D34, D36, D37 |

The criteria judge this run, not a user's run. A criterion that was not observed on a surface is reported as
**unverified**, never as passed. It goes to the operator, never into the fix loop (D4).

## 2. Where it lives

### 2.1 New Python modules

All new tooling is Python (D14), flat in `tools/`, matching the existing layout. Flat placement also matters for safety:
the shell-use guard scans only top-level `tools/*.py` (`tools/tests/test_exec_safety.py:39`), so a sub-package would escape
it. The one exception is the pytest plugin. It needs a folder of its own, so that putting it on a project's import path exposes
no other Kata module. The guard is extended to that folder.

| NEW file | Owns | Section |
|---|---|---|
| `tools/krun.py` | Entry point: verify `<set>`, set its own environment, parse arguments, run the guard (L12), dispatch, log, print one JSON result | L12, L30 to L32 |
| `tools/krun_env.py` | Program search path, own and child environments, process-group runner with timeouts, path containment, file access that follows no link | L12, L31, L33 |
| `tools/krun_git.py` | Pinned Git calls, Git settings vetting, worktree list, nested `.git` and submodule scans, refs | L12, L25 |
| `tools/krun_record.py` | Run record, run lock, command mutex, task states, action log, questions, operator choices | L5, L6, L7 |
| `tools/krun_plan.py` | Reads the frozen plan's ownership, checks, build outputs and fixing tasks from its commit | L8 |
| `tools/krun_fingerprint.py` | Fingerprints, evidence copy, safety copy, main-checkout comparison | L15, L18 |
| `tools/krun_worktree.py` | Create, merge, abort, restore, snapshot, and remove one worktree | L10 to L14 |
| `tools/krun_commit.py` | Completeness, commit kinds, content hashes, commit creation | L16, L17 |
| `tools/krun_hooks.py` | Finds, tests and runs project commit hooks; applies hook waivers | L26, L27 |
| `tools/krun_sandbox.py` | Checks and hooks with the sandbox setting of the session, and the test of it | L22 |
| `tools/krun_checks.py` | Runs every check level; skip and expected-to-fix rules; verdicts | L21, L23, L24 |
| `tools/krun_start.py` | `start-checks`: starting check, leftover files, scan, signing, hook test | L24, L25, L27, L29 |
| `tools/krun_packages.py` | Approved package install, Python environment settings, import-origin check | L28, L29 |
| `tools/krun_sweep.py` | Cleanup, rebuildable list, leftover report, reference comparison, close and close-old | L19, L20 |
| `tools/krun_process.py` | Stopped-worker check | L36 |
| `tools/krun_launch.py` | Launcher that workers use for long-running programs | L36 |
| `tools/krun_pushblock.py` | Push block install, verify and removal | L34 |
| `tools/krun_resume.py` | Compares the run record with Git and classifies every task | L9 |
| `tools/codex_session.py` | Reads four fields of the current Codex session's record | L35 |
| `tools/install_set.py` | Builds and verifies `<set>`; records and checks installed host files | L30, L37 |
| `tools/lockfiles.py` | Names what is refused in a lockfile, an `.npmrc` or an exported requirements list | L28, L29 |
| `tools/package_links.py` | Builds a `node_modules` folder of links; shared by worktrees and mutation copies | L28 |
| `tools/report_readers.py` | Reads Vitest, Jest and Kata pytest JSON reports into one shape | L43 |
| `tools/pytest_plugin/kata_pytest_report.py` | A small pytest plugin that writes exact test ids and results as JSON | L43 |
| `tools/ts_parse.py` | Loads the TypeScript and TSX grammars; reports a missing parser | L40 |
| `tools/ts_graph.py` | TypeScript symbols, imports and references for the code map | L41 |
| `tools/ts_surface.py` | TypeScript contract surface, contract imports, test-file recognition | L42 |

NEW adapter files: `adapters/codex/BINDINGS.md`, `adapters/codex/README.md`, `adapters/codex/hooks/kata-sessionstart.py`,
`adapters/codex/hooks/kata-precompact.py`, `adapters/codex/hooks.snippet.json`. `adapters/` holds only the Claude adapter
and one contract document today.

### 2.2 Existing Python files that change

| File and insertion point | Change | Lock |
|---|---|---|
| `tools/kata_dispatch.py:141` | Leave `--model` out when there is no model; add the approval policy | L38 |
| `tools/kata_dispatch.py:102-123` | Two result instructions, by sandbox: a write worker is not told "do not write files" | L38 |
| `tools/kata_dispatch.py:211-216` | Start a new process group; stop the whole group on timeout or failure | L38 |
| `tools/kata_dispatch.py:127` | Model-name rule for Codex | L39 |
| `tools/kata_roles.py:40-46`, `:115-120`, `:126-139` | Host-only comment and message; relative tokens and Claude names on Codex | L1, L39 |
| `tools/kata_install.py:415-432`, `:459-480` | Codex gets its own install function, default folder and failure rule. Kiro keeps the best-effort path | L37 |
| `tools/kata_install.py:1127-1163` | The hooks verb accepts `codex` | L4 |
| `tools/kata_install.py:1289` | Codex banner names the replacement for each `/kata-*` command | L3 |
| `tools/kata_install.py:645`, `:1363-1934` | New options, uninstall of `<set>` and Codex links, stamp and materialize for Codex | L37 |
| `tools/kata_host_settings.py:69-73`, `:135-176` | Environment Python path by operating system; no bare-`python` fallback for hooks | L44 |
| `adapters/claude/hooks/kata-sessionstart.py:44`, `tools/kata_handoff_break.py:149` | Find the handoff through the run record, with today's path as the fallback | L17 |
| `tools/kata_restore.py:781-869`, `:877-1040` | Run-id branch names; no repository-wide prune | L9 |
| `tools/graph_gen.py:42`, `:539-545`, `:641-645`, `:658`, `:688-698`, `:712-725`, `:744-753` | TypeScript files join the graph | L41 |
| `tools/contract_edges.py:233`, `:256-287`, `:294-353`, `:383-391` | TypeScript surface, second stub marker, TypeScript imports, skip a top-level `.kata` | L42 |
| `tools/contract_gate.py:272-355`, `:363-399`, `:462` | TypeScript contract imports; ownership in any language; empty folder is an error | L42 |
| `tools/gate_emit.py:39-167`, `:188-228` | Declared test runners and their reports | L43 |
| `tools/drift_gate.py:135` | NEW sibling `outcomes_from_report`; the existing parser is unchanged | L43 |
| `tools/mutation_run.py:159-169`, `:215-250` | Recorded copy location, package links and re-rooted import path when the caller asks | L23, L28 |
| `tools/mutation_check.py:112` | Under a check started by the command, use the named interpreter instead of `uv` | L29 |
| `tools/kata_config.py:66` | Validate the two new optional `kata.config` fields | L43 |
| `tools/pyproject.toml:6-11`, `tools/uv.lock` | Add the approved parser pin | L40 |
| `tools/tests/test_exec_safety.py` | Cover the new subprocess sites | L33 |

`tools/kata_trail.py:91` (`snapshot_board`), `tools/kata_board.py`, `tools/footprint.py`, `tools/run_result.py`,
`tools/fs_atomic.py:46` and `tools/kata_models.py` are used as they are.

### 2.3 Shell bootstraps

`install.sh:92-103` and its counterpart in `install.ps1` must supply the commit and that commit's files (L30). The example
at `install.sh:7` that suggests `--host-dir ~/.codex` is removed. `update.sh:291-297`, `:415-423` and `update.ps1:326`, `:407`
already pass `--git-sha`; they also pass the exported files. Git stays in the shell: the engine never runs it
(`tools/kata_install.py:26`).

### 2.4 Skills, protocol and docs whose text changes

Every changed `SKILL.md` needs a higher version (`tools/validate_skills.py:213`). Every changed protocol file except
`config.md` and `exec-safety.md` needs its fingerprint re-approved (`tools/validate_skills.py:916`). No new
`protocol/*.md` file is added.

| File:line | Change |
|---|---|
| `skills/coordinate/kata-orchestrate/SKILL.md:14`, `:339-343` | Name the Codex bindings file beside the Claude binding |
| same, `:63-74` | Host identity is `claude` or `codex`; the deferral of a non-Claude conductor is withdrawn |
| same, `:163-174` | Freeze and contract commits through the command on Codex |
| same, `:184-190` | Dependent-test files come from `contract_gate.find_test_files`, both languages |
| same, `:228`, `:267` | Debug-fix worktree and merge go through the command |
| same, `:304` | Benchmark copies are recorded |
| same, `:326-335` | Run start: `preflight`, `begin`, `start-checks` before the first dispatch |
| same, `:337-338` | Every task gets its own worktree; the "lone sequential task" exception is removed |
| same, `:409-432` | Checkpoint commits are off for Codex workers, and Kata says so |
| same, `:467-484` | At most 3 workers on Codex; replacement only after the stopped-worker check |
| same, `:485-506` | On Codex the task check, hooks and commit are one command call |
| same, `:624-628`, `:706-728` | Merge, `Kata-Task` trailer and snapshot in one command call; integration check next |
| same, `:837-843`, `:1355` | A stopped attempt is kept unless it is merged. Its replacement uses a new path. "remove+prune" is deleted from both passages |
| same, `:907-917` | Codex stop binding: interrupt, ask, then check from outside |
| same, `:1245-1267` | Correct the stale line references (`:42` and `:177` are now `tools/kata_dispatch.py:43` and `:219`); evaluator and orchestrator rows; a fallback worker gets a new worktree |
| same, `:1369-1455` | Final gate order with fingerprints, evaluation check and three results |
| same, `:1455-1538` | Repairs are new attempts; unverified never enters the fix loop |
| same, `:1540-1566` | Red-team review runs under a fingerprint and also runs on `UNVERIFIED` |
| same, `:1602`, `:1634-1650` | Closeout commit contents; the telemetry row goes to the run record first |
| `skills/coordinate/kata-worktree/SKILL.md:30-63` | The recipe becomes command calls; no shared worktree; removal rules |
| `skills/evaluate/kata-evaluate/SKILL.md:27-35`, `:55-77`, `:154-197`, `:237-242` | "Detected, not prevented" on Codex; tests through the conductor's command call; evidence from the run record; `UNVERIFIED` |
| `skills/evaluate/kata-report/SKILL.md:51-52`, `:94-111`, `:202-213`, `:341` | No `git reset --hard`; new report locations; runs, waivers and skips listed |
| `modules/closeout/kata-closeout/SKILL.md:70-123`, `:168-184`, `:201`, `:236-302`, `:320-326` | Report path, end order, backout wording, publication after the push block is removed |
| `modules/closeout/resources/closeout-report.template.html:9`, `:27`, `:219` | Backout tile says "leave the branch unmerged" and names it |
| `modules/closeout/kata-understand/SKILL.md:154-157`, `:189` | The map is saved to the run record |
| `skills/coordinate/kata-loop/SKILL.md:117-120` | The four loop-back inputs are looked up in the last run record first |
| `modules/initiation/kata-initiate/SKILL.md:95-104`, `:129`, `:189`, `:317-322` | Same lookup; Codex may conduct |
| `skills/coordinate/kata-readiness/SKILL.md:31`, `:56-66`, `:74-96` | `.kata/` is not disposable; progress from the integration branch; unmapped files warn; run-id branches |
| `skills/handoff/kata-orient/SKILL.md:75-136` | Resume through the command; "Force-deletes" at `:108` and "discarded" at `:109` are wrong and are corrected to rename and keep |
| `skills/coordinate/kata-sprint/SKILL.md:41-57` | One run per series; no automatic continue past `UNVERIFIED` |
| `skills/coordinate/kata-bootstrap/SKILL.md:27` | Question form on Codex; `testRunners` offered |
| `skills/handoff/kata-defer/SKILL.md:32-57` | Workers return entries; the conductor writes them |
| `skills/handoff/kata-handoff/SKILL.md:41`, `:81` | The handoff lives in the integration worktree and is found through the run record |
| `skills/execute/kata-tdd/SKILL.md:82-113`, `:143-168` | Named interpreter in proofs; no worker commits on Codex; launcher |
| `skills/plan/kata-plan/RUBRIC.md:32` | New optional plan fields (L8) |
| `skills/plan/kata-graph/SKILL.md:75-82` | TypeScript; the environment's own Python |
| `skills/execute/kata-lang-profile/resources/typescript-javascript.md` | Runner declaration and package-link note |
| `skills/coordinate/kata-gitops/SKILL.md:58-59`, `:149-173` | Run-id branch names; the push block |
| 15 skill files naming `AskUserQuestion`, for example `modules/initiation/kata-initiate/SKILL.md:212` | No per-skill Codex copy. Each keeps its Claude binding; `BINDINGS.md` gives the Codex one (D12) |
| `protocol/state.md:37`, `:45` | `.kata/` can hold unfinished work; the run record is named. The clause pinned at `tools/validate_skills.py:764` is reworded and re-pinned in the same change |
| `protocol/handoff.md:7`, `protocol/observability.md:17` | Where to find the handoff and the run record |
| `protocol/graph.md:16-29`, meta section | `enum` symbol kind, `declaration`, and three optional meta fields |
| `protocol/config.md:23-32` | `testRunners`, `rebuildable`, and the `roles` row's LD11 text |
| `protocol/exec-safety.md:51-78` | One row per new subprocess site (L33) |
| `docs/SETUP.md:72`, `README.md:281-283`, `:479`, `AGENTS.md:66`, `docs/platforms/codex-cli.md:4`, `docs/DESIGN.md:123`, `adapters/claude/README.md:16` | Codex location, status and limits, stated only as far as observed |

### 2.5 What code enforces and what is only instruction

| Enforced by code | Instruction only (prose in the bindings file or a skill) |
|---|---|
| Every commit, merge, worktree and removal rule in L10 to L20 | Which native tool starts, interrupts, lists or waits for a worker |
| The session that may change a run (L6) | Asking the numbered question and ending the turn |
| Task ordering: a task cannot start until its dependencies are merged and checked (L10) | Starting a ready task promptly |
| At most 3 running Codex attempts (L10) | Asking the worker to end its programs, and the 60-second wait |
| Check results, hook results and content hashes (L16, L21, L26) | Telling a worker its files and worktree path. A breach is caught by code |
| Fingerprints before and after a no-write role (L18) | Starting an evaluator with no inherited conversation |
| Skip, waiver and expected-to-fix limits (L24, L27) | Quoting the operator truthfully. Code stores the quote but cannot verify who wrote it |
| Install and set verification (L30, L37) | Asking the operator to pause an active `/goal` |
| Push block presence (L34) | Reporting hooks as active only after one was seen. Code supplies the sighting |

Where a rule in the left column cannot be applied because the command was not called, nothing is claimed: no commit,
merge or verdict exists without the command on Codex.

## 3. LOCKED decisions

Each lock cites its ledger entry. Names of modules, functions and JSON fields that the ledger leaves open are fixed here.
JSON files are written with `sort_keys=True`, two-space indent and a final newline, through
`atomic_write_text` (`tools/fs_atomic.py:46`). Digests use length-prefixed items as in
`tools/contract_edges.py:246`. Clocks and random sources are injectable parameters; randomness only mints names.

### 3.1 Hosts, questions and hooks

**L1. Codex may conduct on both surfaces, with no proof gate. (D4, D16, D25, D26)**
`resolve_roles(..., host_platform="codex")` already accepts the conductor and evaluator on Codex
(`tools/kata_roles.py:115`), so the rule "evaluator and conductor run on the conducting host" stays. Only wording changes:
the message at `:116-120` says "must run on the conducting host". When Codex conducts, any other role whose platform is not
`codex` is refused in this version, and Kata says that only Codex workers are offered (D12). There is no proof file and no
qualifying run. The run record stores the Codex version; a change neither warns nor stops. If a tool that a step needs is
missing, that step cannot run and Kata names the tool. *Trade-off:* an unproven surface can fail in real use; the operator
chose that over a gate.

**L2. Questions are numbered plain text. (D7)** The conductor asks one numbered question with a free-text option, records it
with `krun question`, then ends its turn. Scope `run` lets running workers finish, starts nothing, then holds everything:
while it is open in an attended run, `task-start`, `task-commit`, `commit` and `integrate` are refused.
Scope `task` parks that task and its dependents; other ready work goes on and the turn ends only when nothing else can
proceed. An unclear reply is asked again. Worker messages and file contents are never answers. No worker is left running
when a turn ends; if one cannot be confirmed stopped, Kata says so. Unattended, the question is parked and only
independent work continues. *Trade-off:* the turn ends at each run-level question.

**L3. One bindings file. (D12)** `adapters/codex/BINDINGS.md` is the only place that maps Kata actions to Codex tools. The
conductor and initiation skills load it before acting when the host is Codex. It contains:

| Kata action | Codex binding |
|---|---|
| Start a worker or evaluator | `spawn_agent` with `fork_turns: "none"` (P19) |
| Wait, list | `wait_agent`, `list_agents` |
| Stop a worker | `interrupt_agent`, then `followup_task` with the fixed text "End every program you started. Do nothing else. Reply when done.", then `krun stop-check` (L36) |
| Ask the operator | Numbered text (L2). `request_user_input` works only in Plan mode and is not used |
| Local Git work, checks, installs | `krun`, requested outside the sandbox |
| Run a Kata tool | `<set>/venv/bin/python -B <set>/tools/<tool>.py`, never `uv run` (P17, P18) |
| `/kata`, `/kata-start`, `/kata-loop` | the `kata-loop` skill |
| `/kata-onboard`, `/kata-validate` | the skills of the same name |
| `/kata-resume` | the `kata-orient` skill, resume flow |
| `/kata-status` | `krun status` |

It also lists the tools each step needs. A missing tool stops that step by name. The run-start file check covers this file.
*Trade-off:* a skill read without the bindings file still shows Claude tool names.

**L4. Codex hooks are optional; recovery never depends on them. (D10)** `kata_install.py --install-hooks --platform codex`
adds Kata's entries to `$CODEX_HOME/hooks.json` (default `~/.codex/hooks.json`) after the operator agrees, keeps every
foreign entry, and points at scripts inside `<set>`. The session-start hook prints
`{"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "..."}}`, as the Claude one does
(`adapters/claude/hooks/kata-sessionstart.py:94-103`). The compaction hook takes the board snapshot and prints nothing,
because Codex rejects unknown output fields. Each hook acts only in a project that Kata uses (`kata_scope`: `.kata/` or `kata.config` in `<main>`) and writes `<main>/.kata/hooks-seen/<session-id>.json` there. `krun status`
reports hooks as active only if that file exists for this session, otherwise "not seen". *Trade-off:* hooks may never fire;
the resume flow (L9) runs at every session start and after compaction regardless.

**L47. No dependency on `/goal`. (D9)** Kata never creates, completes or reads a goal; its plan and evaluator are the only
authority. No confirmed tool can read an active goal, so Kata asks at run start whether one is active and asks the operator to pause
it, because it could restart work past an approval stop. `begin` needs that answer (`--goal-paused`) on Codex, attended or not.
*Trade-off:* one more run-start question.

### 3.2 Run record, lock and task states

**L5. The run record. (D21, D27, D37)** It lives at `<common>/kata/runs/<run-id>/`. Run ids match
`[a-z0-9][a-z0-9-]{2,60}` and are minted as `<yyyymmdd>-<slug>-<4 hex>`.

| Path under `<run>` | Content |
|---|---|
| `record.json` | The state below |
| `actions.jsonl` | One line per command run: `{at, op, args, files, approvalMode, commit, exit, session}` |
| `inputs/` | Copies of `INTENT.md` and `kata.config` taken by `begin`, and of the plan taken by `start-checks`. Evaluators read these, and every operation reads its settings only from here |
| `hooks/` | The project's hook folder as it was at `begin` (L26) |
| `messages/<n>` | Commit messages (L26) |
| `evidence/<n>/` | Copy of gate evidence taken with "before" fingerprint `<n>` |
| `fingerprints/<n>.json` | Fingerprints (L18) |
| `fingerprints/<n>.md` | What the evaluator wrote (`verdict --report`) |
| `safety/` | `manifest.json` and `files/` (L15) |
| `diffs/<name>.patch`, `diffs/<name>/` | Saved differences and untracked files |
| `results/<n>.json`, `results/<n>.log` | Check and hook results |
| `sweep.json` | Sweep results, one entry per sweep |
| `RESULT.json`, `understand.md`, `closeout.html`, `concurrency.json`, `telemetry-row.json` | Files the next run or the operator reads |

`record.json`:

```json
{
  "schema": 1,
  "runId": "20261227-example-1a2b",
  "host": "codex",
  "surface": "app|cli|exec|unknown",
  "codexVersion": "string or null",
  "codexBuilds": true,
  "sessions": [{"id": "string", "from": "ISO-8601"}],
  "attended": true,
  "approval": {"chosen": "automatic|on-the-spot", "policy": "string|unknown", "reviewer": "string|unknown",
               "sandboxMode": "string|unknown", "network": "allowed|blocked|unknown",
               "files": [["special|path|pattern", "place", "write|read|deny"]], "otherRules": false, "ownProfile": false, "status": "matches|operator-stated"},
  "start": {"ref": "origin/main", "commit": "sha", "lastFetched": "ISO-8601 or null"},
  "refsAtStart": {"refs/heads/main": "sha"},
  "main": {"path": "abs", "branch": "name", "commit": "sha", "files": {"rel": "entry"}, "uncovered": ["rel"]},
  "integration": {"branch": "kata/<run-id>/integration", "path": "abs", "commit": "sha",
                  "check": "none|pending|passed|failed", "checkResult": 7},
  "plan": {"path": "rel", "commit": "sha or null before freeze", "sha256": "hex"},
  "programDirs": ["abs"],
  "basePythons": {"rel folder of a pyproject.toml": "abs"},
  "beginAnswers": {"goal-paused": "quoted text", "copy-size": "quoted text"},
  "pushBlock": {"state": "active|declined|unavailable|no longer active|removed", "path": "abs", "sha256": "hex"},
  "hooksAtStart": {"setting": "core.hooksPath value or null", "folder": "rel to <main>, abs when outside it, null for <common>/hooks", "hooksDir": "rel in <run>/hooks",
                   "files": {"rel": "sha256"}, "states": {"pre-commit": "passed|failed|not tested|waived"}},
  "sandbox": {"profile": "workspace-write[+network]|read-only|danger-full-access", "files": [["place", "access"]], "gaps": ["what cannot be passed on"], "windowsSandbox": "", "temporary": false, "holds": true, "reasons": [],
              "codexVersion": "string", "codexFilesDigest": "hex"},
  "startingCheck": {"result": 1, "failed": ["test id"], "noTests": false, "leftovers": ["rel"],
                    "scan": "passed|failed|not done|not configured", "signing": "off|works|unsigned", "done": true},
  "choices": [{"kind": "skip-test", "name": "test id", "scope": "run", "reason": "start|fix-limit|sandbox-refused",
               "shown": "sha256 of the shown difference, or null", "answer": "quoted text", "at": "ISO-8601"}],
  "questions": [{"id": 1, "scope": "run|task", "task": "T2", "text": "...", "options": ["..."], "answer": null}],
  "tasks": {"T1": {"state": "committed", "attempts": [{"n": 1, "branch": "...", "path": "abs", "base": "sha",
            "session": "id", "worker": "codex-native|codex-exec|claude-native", "repair": null, "tip": "sha", "tree": "sha",
            "result": 3, "mergedAs": null, "stop": "none|reported|confirmed|unconfirmed|host-confirmed|operator-stated"}]}},
  "items": [{"id": 1, "type": "branch|worktree|copy|packages|links|hook", "name": "...", "state": "planned|created|removing|removed|kept", "why": "..."}],
  "packages": {"set": "abs or null", "python": "abs or null", "links": {"worktree abs": {"rel link": "abs target"}}}
}
```

`repair` is `null` or `{"reason": "text", "whileFailed": true}`; `whileFailed` says that the integration check was `failed` when the
repair started. Every change goes: write the item as `planned`, act, write `created`. Before removal it becomes `removing`. Only
`created` or `removing` items of this run may be removed. Codex
workers cannot write here from the sandbox (P38). On Claude Code nothing prevents it, and Kata does not claim otherwise.
The next run looks for the four loop-back inputs in the newest run record first. While that run's branch is unmerged, it reads
`LESSONS-LEARNED.md` from the branch with `git show`. *Trade-off:* the record adds a second source beside Git; Git wins when they disagree.

**L6. The run lock. (D27, D35)** A lock is `<common>/kata/locks/<run-id>.json` with `{schema, runId, host, session, openedAt}`,
created exclusively. `begin` writes the run folder and the record first, then creates the lock, then writes `sessions[0]`. If the lock
already exists, it removes only its own new folder. A crash in between leaves a folder with no session, no item and no lock. It is not a run, and
the next `begin` removes it. If the lock was already made, `resume` or `close-old` reads the session from it. Every state-changing call also holds an operating-system file lock on `<common>/kata/mutex` for its
duration, so two calls cannot interleave and a crash releases it.

- A Codex run starts only if no other lock exists. A Claude Code run is refused only if a Codex lock exists. Two Claude Code
  runs may coexist, with a warning that they share recovery snapshots.
- If a run is open, Kata shows it and asks: resume, close it, or stop. Unattended, it stops. Age alone never releases a lock.
- A run resumes only on the host that started it. The other host names that host and refuses.
- The session id is `CODEX_THREAD_ID`, else `CODEX_SESSION_ID`, on Codex, and `CLAUDE_CODE_SESSION_ID` on Claude Code. With
  none, Kata asks before resuming. `krun resume` moves the lock to the new session. A state-changing call from any other
  session is refused, except `resume` and `close-old`, which exist for that case. `status` is read-only and always answers.
- `krun close-old --operator-confirms "<quoted answer>"` checks that nothing is running, sweeps under L19 and L20, keeps
  unmerged work, removes the push block and releases the lock. If something may be running it keeps the lock and says so. On a
  platform where the process check is not possible (L36), the operator's confirmation that the old session ended and its programs are
  gone is enough, recorded as "operator-stated, not verified".
- Normal closeout always releases the lock, even when leftovers make it unclean. An incomplete unattended run keeps it.
  Read-only operations ignore it.
- A sprint series is one run on every host. Its lock, integration branch and integration worktree last until the final sprint. Each
  sprint starts from the last passing one, and readiness reads progress from the integration branch.

*Trade-off:* a crashed run needs an explicit operator answer before another Codex run can start.

**L7. Task states. (D27)** The states, spelled exactly, are `not-started`, `running`, `parked`, `unverified`,
`verified-uncommitted`, `committed`, `merged-check-pending`, `merged-check-failed`, `merged-and-checked`. A parked task keeps
`parkedFrom` and its question id. Allowed moves:

| From | To | By |
|---|---|---|
| `not-started` | `running` | `task-start` |
| `running` | `unverified` | `task-stopped`, a `confirmed` `stop-check`, or `resume` in a new session (L9) |
| `unverified` | `running`, same attempt | `task-start --continue`: the same worker goes on in its own worktree, in the same session, after a failed check or a refused commit |
| `unverified` | `running`, new attempt | `task-start --retry`, when the earlier worker's stop is settled (L36) |
| `unverified` | `verified-uncommitted`, `committed` | `task-commit`; `record-check` and `record-commit` when Claude Code conducts Claude workers |
| `verified-uncommitted` | `committed` | `task-commit`, which always checks again first; `record-commit` as above |
| `verified-uncommitted` | `unverified` | `task-commit`, when the repeated check fails or the commit is refused, for example by a hook (AM-45) |
| `committed` | `merged-check-pending` | `integrate` |
| `merged-check-pending`, `merged-check-failed` | `merged-and-checked` or `merged-check-failed` | `integration-check`, or `record-check --level integration` when Claude Code conducts. One result moves every task that is in these two states |
| `merged-check-failed`, `merged-and-checked` | `running`, new attempt | `task-start --repair "<reason>"` |
| any state before `merged-check-pending` | `parked`, and back to `parkedFrom` | `question --scope task`, or an operation that parks the task itself; `answer` |
| any state after `not-started` | `not-started` | only a contract commit that names it in `Kata-Invalidated`. A running worker is stopped first (L36) |

**Repairs.** A repair starts from the integration branch, with the same owned files and a `task` commit. The earlier merged attempt
stays recorded as merged, and its worktree still follows L19. A retry of a repair is also a repair. While the repair of a merged task
is open, dependents that are already running go on, and new dependents wait, because that task is not `merged-and-checked`. While the
integration check is `failed`, all running tasks go on, with their checks and commits. New starts and retries that are not repairs wait,
because they would fork from a failing base.

Any other move is refused. *Trade-off:* nine states are more than the board shows, but each has a different safe next step.

**L8. The plan is read from its commit. (D5, D19, D34, D36, D39, EV-1)** `krun_plan.load_plan(repo, commit, path) -> Plan`
reads the front matter of the frozen plan with `git show`, never from a worktree file. It uses the existing `ownership`,
`waves`, `depends_on` and `builds_against` fields and four NEW optional fields:

```yaml
verify:        { T1: [ {runner: "web", args: ["web/a.test.ts"]}, {command: "uv run pytest -q tests/test_a.py"} ] }
build_outputs: { T1: ["web/dist/"] }
fixes_tests:   { T3: ["web/a.test.ts::cart > adds an item"] }
installs:      [T5]
```

`verify` is required for every task when Codex builds. `runner` names a declared runner (L43). A task listed in `installs`, or
owning a `package.json` or lockfile, runs alone. When a plan edits a project hook, `start-checks` says so and the starting
version of that hook is used for the whole run. A later `contract` commit that changes the plan updates `plan.commit`.
*Trade-off:* plans carry a little more structure; in exchange a worker cannot change its own check.

**L9. Recovery. (D27, D21)** `krun resume` and `krun status` call `krun_resume.classify(record, git) -> dict[str, TaskState]` at
session start, after compaction and before every dispatch. `status` changes nothing. `task-start` runs `classify` itself first and is
refused, naming `resume`, when the record and Git disagree.

- `running` is left alone in the same session. It restarts only after its stop is settled (L36). In a new session `resume` needs the
  operator's confirmation that the old session ended and its programs are gone, and the process check must find nothing. On a
  platform where that check is not possible (L36), the confirmation is enough and is recorded as "operator-stated, not
  verified". The task then becomes `unverified`.
- `parked` waits for its answer. When `resume` runs in a new session, a task parked from `running` gets `parkedFrom: unverified`, because
  its worker is gone. In a new session `unverified` work is kept and listed, and the task restarts in a new worktree.
- `verified-uncommitted` is checked again, then committed. `committed` is verified against its recorded tip and result, then
  merged.
- `merged-check-pending` and `merged-check-failed`: the integration check runs again and no other task is merged until it
  passes, except a repair started for that failure (L14). Building and task checks go on.
- `merged-and-checked` is never redone unless a contract change invalidated it. A repair adds to merged work and does not redo it.
- A task with an open repair is classified by its newest attempt. The earlier merged attempt stays merged.
- A fingerprint left open by the old session is closed as void.
- An unfinished merge is aborted and redone. A half-removed worktree has only its own record cleared with
  `git worktree remove <path>`, which leaves other stale records alone; `git worktree prune` is never run. A folder left behind is
  finished under L19.
- No run record: on Codex, stop and report. On Claude Code the existing `restore` (`tools/kata_restore.py:877`) still
  handles it. `restore` and `cleanup_stale_task` gain `run_id: str | None = None`. With it, branches are
  `kata/<run-id>/task/<task>` and the integration branch is `kata/<run-id>/integration`; without it, today's names apply.
  The prune at `:819-829` is removed for both.

*Trade-off:* resuming always re-runs a check that may already have passed; it never trusts an uncommitted pass.

### 3.3 Local Git work

**L10. Worktrees and branches. (D20, D21, D22)**

- Branches are `kata/<run-id>/integration`, `kata/<run-id>/task/<task>`, and for later attempts
  `kata/<run-id>/task/<task>-attempt<n>`. An existing name is refused.
- Every task gets its own worktree, including a single task and a repair.
- On Codex, worktrees live at `<main>/.kata/worktrees/<run-id>/<task>` (`-attempt<n>` for later ones) and
  `<main>/.kata/worktrees/<run-id>/integration`. On Claude Code the conductor passes `--worktree-root` and keeps today's
  location.
- On Codex a run starts only from the main checkout. In a linked worktree `begin` says to switch and stops. Claude Code may
  start in a linked worktree.
- `.kata` must be ignored by Git on every host. If it is not, Kata asks to add it. `begin --add-ignore-line` adds the rule to
  `<main>/.gitignore` before the starting state is recorded, and the same line goes into the `freeze` commit.
- A repository with no commits: stop, and print `git add <files> && git commit -m "Initial commit"` for the operator to run.
- `task-start` refuses unless every `depends_on` task is `merged-and-checked`, or every `builds_against` contract is in the
  integration branch; and unless owned files are disjoint from running tasks and fewer than 3 Codex attempts are running. While
  the integration check is `failed` it accepts only `--repair` and `--continue` (L7). A start refused for capacity changes no state and
  is not a failure. Waiting tasks start in plan order. An evaluator also waits for a free slot.
- Throwaway worktrees for checks lie outside the repository (L19).
- Workers are given the absolute path of their worktree (P47).

*Trade-off:* a worktree per task costs disk; L19 removes each one as its work lands.

**L11. Starting point. (D20)** The run branches from `origin/<default>`, or the local default branch if there is no remote.
`preflight` shows that commit and when it was last fetched (time of `<common>/FETCH_HEAD`), and the conductor may offer an
ordinary `git fetch` with approval. The command has no fetch. If `<main>` is on a different commit, Kata asks which to start
from. If the last run's integration branch is unmerged, Kata names it and asks; when the operator chose to run again it
recommends that branch. *Trade-off:* a stale remote view is shown, not fixed.

**L12. How Git is called. (D20, D24, D38)** `krun_git.git(repo, *args, worktree=None, env=None) -> Completed` is the only
way the new modules run Git. Every call:

- passes `--literal-pathspecs`, so that a name such as `pages/[id].tsx` never matches another file; hook runs leave this out (L26);
- passes `-c core.hooksPath=<common>/kata/empty-hooks -c core.quotepath=off -c color.ui=false -c log.follow=false
  -c log.showSignature=false -c status.showUntrackedFiles=all -c core.fsmonitor=false --no-pager`;
- adds `--ignore-submodules=dirty` to `status` and `diff`, and `--no-ext-diff --no-textconv --no-renames` to every `diff`,
  `show` and `log` that produces a comparison;
- names the repository as `<main>`. For a worktree it passes `--git-dir=<common>/worktrees/<id> --work-tree=<path>` and starts in that
  folder. `<id>` is the entry of `<common>/worktrees/` whose `gitdir` file names the recorded path. A worktree's own `.git` file is never used
  to find the repository, because a worker can rewrite it (P37), also between a check and the next call. Before use, the path, branch and pointer must match
  `git worktree list --porcelain -z` run from `<main>`. Any mismatch is refused.
- is preceded, for a worktree, by a scan without Git for any other `.git` below the top folder. One is refused by name, except
  a submodule already in the base commit. New submodule entries (mode `160000`) are refused. In `<main>` a nested
  repository is reported, not refused.

**The guard.** `krun.py` runs one function, `guard`, before every state-changing operation. No other place runs these checks, except that
`preflight` makes the first one itself. It proves that
Git can be written by creating and deleting `refs/kata/preflight-<4 hex>`. If that fails it changes nothing and exits 4. It then vets the
Git settings (L25) and checks the push block (L34). Last, it compares the tip of the integration branch with the recorded commit. If something
else moved the branch it refuses and names both commits, except for `resume`, `question`, `answer`, `save`, `sweep`, `close`, `close-old` and `record-commit`.

**Imported helpers.** `krun.py` runs every operation inside `krun_env.own_environment(...)`. This sets the process's own `PATH` (L31), removes
`GIT_*`, and passes the options above through `GIT_CONFIG_COUNT`, `GIT_CONFIG_KEY_<n>` and `GIT_CONFIG_VALUE_<n>`. So a helper that starts Git itself
also runs no hook, no file monitor and no Git from the project. Only two such helpers may be called, both in `<main>`: `kata_trail.snapshot_board` and
`git_guard.protected_branches`. From `footprint`, `run_result`, `kata_restore` and `contract_edges` only functions that start no process are used:
`manifest`, `build_result`, `write_result`, `assert_frozen`, `plan_status`, `invalidation_set` and `surface_hash`. No helper changes, so Claude
Code is unaffected. Kata's Codex compaction hook uses the same environment.

None of this reaches project code: checks and hooks start from the operator's environment as it was before, without any `GIT_*` (L23, L26).

Only the hook runs of L26 and L34 replace the `core.hooksPath` override; a `-c` option wins over the environment. *Trade-off:* more Git calls per operation, for one place to audit.

**L13. Submodules. (D20)** A new worktree's submodule folders are empty and Git lists nothing written there (P53). The command
lists each without Git. Any content refuses the commit, keeps the worktree, names the files and is part of the fingerprint.
Editing submodules during a run is not supported on Codex, and Kata says so at the start.

**L14. Merge, abort, restore, snapshot. (D20, D27)** `integrate --task T` merges `committed` work into the integration
branch with `git merge --no-ff --no-verify` and a message that ends with `Kata-Run`, `Kata-Kind: merge` and `Kata-Task`
trailers. `Kata-Task` stays integration-only (`tools/kata_restore.py:206` reads it). It then calls
`kata_trail.snapshot_board` (`tools/kata_trail.py:91`) in the same request.

- It refuses while an evaluator or red-team fingerprint is open, while the integration check is `pending` or `failed`
  (except, on `failed`, an attempt whose `repair.whileFailed` is true), or if the branch tip is not the recorded commit.
- A conflict means ownership was broken: `git merge --abort`, then stop and escalate. It is never resolved by hand.
- `restore-integration` saves the difference and all untracked files to `<run>/diffs/` first, then restores tracked files and
  the index from the recorded commit and moves untracked files out. With `--fingerprint N` it also restores the evidence from copy
  `N` and confirms that both match the "before" value. It never moves a branch.
- A repair after a failed integration check or a finding is a new attempt of the task that owns the files (L7). That can be a task
  that already passed. A repair that needs other files is escalated.

**L15. The operator's main checkout. (D20)** At `begin`, every changed or untracked file that Git does not ignore is recorded
and copied to `<run>/safety/`, before any worker starts. Kata states the size and asks first if it is over 200 MB (exit 3
until `--accept copy-size="<answer>"` is given). Submodules and nested repositories inside `<main>` are listed with Git, their changed and
untracked files copied, and every file hashed. Later comparisons use hashes and no Git there. A folder that cannot be read is
named as not covered, and Kata asks.

- Before each task commit the current state is compared with the recorded one. A difference stops that commit and is
  reported with the copy's path. Kata never reverts it, because it may be the operator's own edit. The operator may accept
  it (`choice accept-main-change`, bound to the difference as in L18). Unattended, that task is parked with the file names, and the changed state becomes the new
  comparison point, so one edit parks one task.
- `STEERING.md` and `.kata/` are left out of the comparison. A change to `STEERING.md` is reported and never stops the run. Its text is never
  taken as a choice, an approval or a waiver.
- Ignored files such as `.env`, and edits made after the start, are not in the copy, and Kata says so.
- Closeout removes the copy only if every file still matches it.

*Trade-off:* the copy uses disk and does not protect ignored files.

**L16. The commit path. (D5, D38)** On Codex only the conductor commits, and only through the command. When Claude Code
conducts Codex workers, the command makes those commits too (D20). `task-commit --task T` is one approval request and does,
in order:

1. Lock, session and set checks, and the guard (L12). Worktree match and nested-repository scan (L12).
2. Compare `<main>` with its recorded state (L15).
3. **Completeness:** list every changed, staged, deleted and untracked file Git does not ignore. Refuse if one is outside the
   owned set. Kata's package links and its own generated files (`kata.graph.json`) are the only exemptions. Ignored files
   inside the owned set are listed too. Each must be added with `--file`, or declared in `build_outputs`, or be on the
   never-declare list: `node_modules`, virtual environments, `__pycache__`, tool caches and `.kata`. Otherwise refuse. The
   worker then removes the file, or the task is parked with the names.
4. **Letter case:** compare on-disk names with Git's list. A case-only rename is staged as a removal and an addition. A listed
   file that stages nothing is refused.
5. Hash the files, run the task's `verify` entries (L21), hash again. If the check changed them, run it again. If they still
   change after 3 passes, refuse and name them.
6. Stage exactly the listed files with `git --literal-pathspecs add -f --pathspec-from-file=- --pathspec-file-nul`. Refuse unless the staged names
   equal the list. Record the tree id from `git write-tree`.
7. Run hooks (L26) against that index. If a hook changed files, go back to step 5.
8. Refuse if the working files or the tree changed since steps 5 to 7. Commit with hooks off (L12), message from the file in `<run>/messages/`,
   `--cleanup=verbatim`. Confirm that `HEAD^{tree}` equals the recorded tree. Record the tip.

Refused always: a default or protected branch (`tools/git_guard.py:101`), a branch that is not this run's, an empty file list,
project hooks that differ from the starting version (L26), a result that does not match the staged tree. There is no push, no merge
to a default branch, no publication and no history rewrite. If approval is refused, attended Kata asks once in plain text.
Unattended, the work stays in its worktree, dependents wait, other work finishes and closeout reports it as uncommitted. Kata
never tries another route. When nothing else can proceed it writes a closeout report marked incomplete, cleans up merged work,
and keeps the lock, the integration worktree and the parked work (`close --incomplete`). When Claude Code conducts, step 5
uses the result registered with
`record-check`, and the files must be unchanged since it was registered. *Trade-off:* no worker checkpoint commits on Codex.

**L17. Four commit kinds. (D31)** `task-commit` makes `task` commits. `commit --kind freeze|contract|closeout --file F...
--message M` makes the others in the integration worktree, through steps 1 to 4 and 6 to 8 of L16, with the kind's list in
place of the owned set and no check. Message text is plain; Git's trailer command and settings are not
used.

| Kind | Allowed files | Required trailers |
|---|---|---|
| `task` | the task's owned set | `Kata-Run`, `Kata-Kind`, `Kata-Attempt: <task>#<n>` |
| `freeze` | `.planning/specs/**` (plan, design, grill ledger, sprint roadmap), `.planning/ROADMAP.md`, `AGENTS.md` when the grill created it, `CONTEXT.md`, `.planning/DECISIONS.md`, `docs/adr/**`, `kata.dependencies.json` and its `kata.freeze-approval.json`, `contracts/**`, package seeds of a greenfield target, the `.kata` line in `.gitignore` | `Kata-Run`, `Kata-Kind` |
| `contract` | the changed `contracts/<id>/**` and the plan's pin | the two above, `Kata-Supersede: <id>@<hash>`, one `Kata-Invalidated: <task>` per affected task |
| `closeout` | `.planning/HANDOFF.md`, `.planning/specs/<run-id>/CLOSEOUT.md`, `.planning/specs/<run-id>/sprint-<n>-report.md`, `DEFERRED.md`, `ASSUMPTIONS.md`, `LESSONS-LEARNED.md`, `validation-misses.jsonl` and `recurrence-handled.jsonl` (at the root, in `.planning/` or in the spec folder), `.planning/specs/recurrence-hardening/PROPOSAL-*.md`, and `.planning/telemetry-ledger.md` only when the operator approved the row before this commit | `Kata-Run`, `Kata-Kind` |

An unknown kind, a file outside the kind's list, a missing trailer or mixed kinds is refused. A `closeout` file holds only paths relative to the
repository, no session id, and no quoted answer except the one that belongs to a listed skip, waiver, expected-to-fix test or accepted change. The
commit is refused, naming file and line, if a file contains the home folder, the absolute path of `<main>`, `<common>` or `<set>`, or a session id
of the run. The full log stays in `<run>/`. Documents written before the run
branch existed are copied from `<main>` with `--from-main F` and saved by `freeze`; from then on Kata writes its documents in
the integration worktree. `INTENT.md` and `kata.config` stay in `<main>` and are never committed. Closeout names each copy left
in `<main>`, says whether it matches the committed one, and explains how to clear it before pulling. Kata never deletes them.
The final handoff is committed with the closeout report; a decision made after that goes to the run record.
Session-start code finds the handoff through the record: the newest run's integration worktree if it exists, otherwise that run's
branch, otherwise `<main>/.planning/HANDOFF.md`. Workers return deferrals and assumptions in their report and the conductor
writes them. A `Kata-Invalidated` list that
differs from `contract_edges.invalidation_set` is refused.

When Claude Code conducts Claude workers only, commits are made with ordinary Git as today. The conductor then calls
`record-commit` and `record-check`, so the record is complete on every host. `record-commit` refuses a commit that is not the tip of its branch or does not descend
from the recorded one. When Codex builds it accepts only `task` commits of Claude workers, and when Codex conducts it is refused (host table in L32).
For the kinds other than `task` the recorded commit must be the direct parent, and it applies this lock's file list, plan hash, `Kata-Invalidated` and closeout-content rules, and is
refused while a judging fingerprint is open. A refused closeout commit is not published yet, so the conductor amends it. `record-commit` and `commit` update the record in the same way: the integration
commit for every kind except `task`, and `plan.commit` for `freeze` and for a `contract` commit that changes the plan.

**L18. Fingerprints. (D6)** `krun_fingerprint.take(record, role) -> int` stores a "before" value in `<run>/fingerprints/` and,
for judging roles, a copy of the evidence. `compare(record, n) -> Comparison` only reads. The file is:

```json
{"id": 3, "role": "evaluator", "state": "open|matched|void", "takenAt": "ISO-8601", "commit": "sha",
 "parts": {"integration": {"index": "hex", "files": {"rel": "entry"}, "submodules": {"rel": ["rel"]}, "links": {"rel": "target"}},
           "evidence": {"rel": "sha256"}, "inputs": {"name": "sha256"}, "main": {"rel": "entry"}, "kept": {"task#n": {"rel": "entry"}}},
 "changed": {"integration": ["rel"]}, "diff": "diffs/<name> or null"}
```

`entry` is the file mode and content hash, or the target of a link. A fingerprint has separate parts:

| Part | Covers | A change means |
|---|---|---|
| `integration` | commit, index, tracked files, untracked files Git does not ignore, submodule folder listing, package links against the record | verdict void |
| `evidence` | `RESULT.json`, `footprint.json`, `mutation.json`, `concurrency.json`, `iac.json`, `contract-gate.json` and `evidence/` in the integration worktree's `.kata/`, when present | verdict void |
| `inputs` | `INTENT.md`, `kata.config` and the plan in `<main>` against the copies in `<run>/inputs/`; dependency lockfiles, wherever they are | verdict void, no automatic retry |
| `main` | everything else in `<main>` as in L15 | reported only |
| `kept` | kept and parked task worktrees | reported only |

Left out: ignored files, the rebuildable folders of L20, and test reports under `.kata/`. If any part cannot be taken, the gate
fails. Rules:

- Roles checked: evaluator, red-team, slop check, researcher, design and review roles, and any other no-write role.
- On a void verdict: save the difference, restore the integration worktree from its commit and the evidence from the
  protected copy, confirm both equal the "before" value, evaluate again once. A second mismatch stops the run.
- On an `inputs` change: show the difference. The operator restores it or accepts it (`choice accept-inputs`, which calls
  `krun_fingerprint.accept_inputs`: it replaces the copy in `inputs/` and keeps the old one). Unattended, the run waits.
- Both accept choices carry `--shown <hash>`, the hash of the difference that the operator saw. If it is missing or the difference has changed since, the
  choice is refused, and the refusal lists the difference and its hash.
- A fingerprint is open from `fingerprint --role` until `fingerprint --compare N` or `verdict --fingerprint N`. Only these two, and `resume`
  in a new session, close one. A refused `verdict` leaves it open.
- `check --level evaluation --fingerprint N`, and `record-check` for that level, compare first and refuse on a mismatch.
- `integration-check` and `check --level mutation` write evidence, so they are refused while a judging fingerprint is open. The mutation check runs before
  the evaluator's fingerprint is taken.
- No commit or merge happens in the integration worktree while an evaluator or red-team fingerprint is open. The conductor
  commits its own notes, such as `DEFERRED.md`, before the evaluation starts.
- A researcher may run while tasks merge. For it the integration worktree must be clean and at the latest commit in the
  record. A mismatch discards the result, is reported and is retried once; then that role's task is parked and the run
  continues.
- Kata says "detected", never "prevented". Edits inside an installed package are not detected, and Kata says so.
- Any file the starting check leaves behind that Git does not ignore must be ignored before building. `start-checks` refuses (exit 2),
  names each file, and `done` stays false, until Git ignores it. A line in `<common>/info/exclude` is enough; every worktree reads it, and that is how
  the operator declares such a file. An entry in `build_outputs` alone is not enough, because the file would still block commits and the removal of worktrees.

*Trade-off:* detection costs a full hash of the integration worktree before and after each judge.

### 3.4 Cleanup

**L19. Removing worktrees and copies. (D21)** A task worktree is removed only when all hold: the record names an integration merge
for that attempt; the branch tip is still the recorded commit; `git merge-base --is-ancestor` shows the integration branch
contains it; the integration check passed after that merge; nothing is uncommitted or untracked; submodule folders are empty; ignored files
satisfy L20; and the process check of L36 finds nothing using it. Git's merged list is not used (P41). Removal uses
`git worktree remove`, never forced. The command deletes no branch: merged task branches stay, as today, and closeout lists them.

- **Where the process check is not possible (L36, Windows):** that last condition is dropped, on every host. Windows refuses to delete
  files in use, and the worktree is then kept as "still in use".
- **A removal that fails partway:** Git deletes what it can, clears its own worktree record and leaves the rest of the folder. The
  item stays `removing` and is reported as "still in use". The next sweep deletes the rest itself, only inside that recorded
  folder: files whose content equals the recorded branch tip, and L20's rebuildable files. Anything else keeps the folder, and it
  is listed.
- **Throwaway worktrees** (starting check, hook test, and every integration, evaluation and mutation check) hold no worker's work. The operation
  that made one restores its tracked files, removes the files its own checks created, and removes it. Only one exists at a time. They lie at
  `<install-root>/checks/<repo-key>/<run-id>/<n>`, in a folder of the same kind as the package folder (L28). Test tools also read settings from the folders above the one
  they run in, and a worker can write in `<main>/.kata/`. After a crash, `resume` and `sweep` remove a leftover one. The integration worktree is removed when it is clean, at its recorded
  commit, and its evidence is in the record.
- A task worktree goes with the next request after its integration check passes (AM-115; before, `--also-remove-finished` on `task-start` and
  `integrate`). Kata's own files in it are saved to the record first.
- Package links are removed one by one, without touching their targets, before the folder is removed.
- **End order:** evaluate, copy evidence to the record, write and commit the closeout report, sweep, append the sweep result to
  the record and the chat summary. The committed report says where the sweep result is.
- The conductor's last step is `sweep`: task worktrees and temporary copies. Closeout's sweep, after its commit, is
  `close`: run packages (L28) that no kept worktree uses, only inside this run's own package folder, and last the integration worktree. The integration branch is kept for the pull
  request.
- Mutation copies are recorded before they are made (L23), and also lie outside `<main>`. Benchmark copies are recorded and listed as kept.
- Without the closeout module, the conductor commits the report and does both.
- Between sprints only `sweep` runs.
- After a crash the next session sweeps from the record first.
- The sweep lists what was removed, what was kept, why, and each kept item's size. It exits 5 on a leftover it cannot
  explain. That makes closeout unclean and does not change the quality verdict.
- Closeout, `kata-report` and the template stop offering `git reset --hard`. The operator's checkout never moved, so undoing
  a run means leaving the named integration branch unmerged.

*Trade-off:* a stopped attempt with unfinished work stays on disk until the operator deals with it.

**L20. Ignored files. (D36)** The rebuildable list is fixed in code: `node_modules`; a folder holding `pyvenv.cfg`;
`__pycache__`; the tool caches `.pytest_cache`, `.ruff_cache`, `.mypy_cache`; and `dist`, `build`, `coverage`, `.next` when Git
ignores them. Inside a task's owned set the last four count only if `build_outputs` declares them. `kata.config` may add folder
names in `rebuildable`; a worker cannot, because the list is read from the copy in `<run>/inputs/`. Any other ignored file keeps the worktree, and closeout lists names, never contents. That includes a file the operator put in `info/exclude` (L18), unless its name is also in `rebuildable`; `start-checks` says so. A
worktree kept for this reason is explained, so closeout can still be clean. Closeout names any `dist`, `build`, `coverage` or
`.next` folder it removed that no plan declared. *Trade-off:* an unfamiliar cache keeps a worktree until it is named.

### 3.5 Checks and the sandbox

**L21. The check runner. (D39, D5)** When Codex conducts, `krun_checks.run_check(level, ...) -> CheckResult` runs every
starting, task, integration, evaluation and mutation check through L22 from the worktree root and reads the exit code itself.
`level` is `starting|task|integration|evaluation|mutation`. The result file is:

```json
{"id": 7, "level": "task", "task": "T1", "tree": "sha of what was tested", "commit": "sha or null",
 "profile": "as record.sandbox.profile", "holds": true, "commands": [{"argv": ["..."], "exit": 0, "timedOut": false}],
 "runners": [{"id": "web", "kind": "vitest", "report": "abs", "passed": 3, "failed": 0, "skipped": 0}],
 "tests": {"web/a.test.ts::cart > adds an item": "passed|failed|skipped"},
 "fingerprint": 4, "partial": false,
 "notRun": ["skipped by the operator"], "expectedToFix": {"test id": "passed|failed|missing"},
 "verdict": "PASS|FAIL", "reasons": ["..."]}
```

`fingerprint` is null outside the evaluation level. `partial` is true when `--select` limited the run.

**Where checks run.** A task check runs in the task's worktree, below `<main>/.kata/`. So a settings file that another worker planted above it could change its
result. The integration check does not have this limit, and nothing counts as done without it. Integration, evaluation and mutation checks run in a new throwaway worktree of the
recorded integration commit, prepared like the one of `start-checks`, outside `<main>`, and removed afterwards (L19). So an ignored file that someone left in the
integration worktree cannot change a result. Results are read before the throwaway worktree is removed. Only `integration-check` writes `RESULT.json` and
`footprint.json`, and only `check --level mutation` writes `mutation.json`, all to the integration worktree's `.kata/`, in the shape that `gate_emit` uses today. *What remains:* a hostile worker that runs at that moment could still write into the throwaway worktree. At the
evaluation every task has ended, so that needs a program that its stop check (L36) did not find.

Runners, `target.baselineGate`, `rebuildable` and the scan setting are read only from `<run>/inputs/kata.config`, never from the live file.

`integration-check` runs every declared runner, or `target.baselineGate` when none is declared. Workers may run quick tests
themselves; only this result counts. When Claude Code conducts, checks run as today under its own permissions, and Kata says so
at run start. The conductor then registers `RESULT.json` with `record-check` (host table in L32). *Trade-off:* every check starts a new sandbox.

**L22. The sandbox of the session, and its test. (D41, D38, D39; rewritten by AM-104)** A project's tests, scans and hooks run with the sandbox setting that
the operator's Codex session has at that moment. Kata adds no rule of its own. All of it goes through `codex sandbox -C <root> -P <profile> -- <argv>`,
with the profile always named (P57). `codex` is found with `krun_env.find_program` (L31), so a program of that name in a project folder is never started.

| The session (L35) | Profile |
|---|---|
| may write in the project; or not readable now nor at `begin`, which is said and counts as not shown | `:workspace` |
| may not, or only in a part of it; the open part is then a rule for files | `:read-only` |
| one of these with network access or rules of its own for files | `<p>`: `extends` one of the two, then `network.enabled=true` and `filesystem={"<place>"="write\|read\|deny"}` as they apply |
| may write on the whole disk | the same, with `":root"="write"`; said, and not shown |
| has no sandbox (`disabled`), or Codex leaves it to the environment (`external`) | `:danger-full-access` |

- **Environment variables (AM-107):** Codex passes on to a check what its `[shell_environment_policy]` lets through, as for the session's own commands. What Kata itself sets or changes (`PYTHONPATH`, `UV_*`, `KATA_*`) is named
  in the call with `-c shell_environment_policy.set.<name>="<value>"`, so it arrives whatever that policy drops, except under `include_only`. `PATH` goes its own way (AM-89).
- `<p>` is a new random name per call, `k` plus 16 hex characters. A project's own Codex settings cannot widen a name they do not know (P65, P66) and
  cannot redefine a built-in one (P58).
- **All of it comes from the rules for files (AM-105)**, which Codex records in `permission_profile`, not from its word for the mode: Codex calls a session `workspace-write` also when it may write only
  in one folder of the project. For a place the nearest rule above it counts, and of two for the same place deny, then write, then read. An older record without the profile has the shorter
  `sandbox_policy`, which is read as the same rules. If the record also has a fuller form that Kata does not understand, that counts as an unknown rule.
- The worktree takes the place of `<main>`, wherever in the project the session was started and however a rule spells the path. A rule that closes something in `<main>` is passed on for both. One that opens
  something there is passed on for the worktree only. An opened folder that holds `<main>` or `<common>`, or lies in `<common>`, is left out, because workers and checks work in worktrees.
- Codex takes a name with `*`, `?`, `[` or `]` for a pattern, and a pattern can only deny. A denied place is written as a pattern for exactly that name. An opened one is left out and named.
- **Whatever cannot be passed on is said and counts as not shown:** a rule that Kata does not know, a read-only place with such a name, a pattern of which Kata cannot tell whether it covers the worktree, and
  a setting that changed to something Kata cannot read, so that the one from `begin` is used, and connections under a profile that the operator wrote, because the record does not tell which addresses it allows.
- When Claude Code conducts and Codex builds, it is the setting with which Kata starts the Codex workers: `workspace-write`.

`prove(run, root, setting) -> Proof` runs one fixed script of the set inside the profile. It gets `<main>` and `<common>` from the record. It looks whether a write to `<main>`, to a
sibling folder and to `<common>` is refused and, when the setting blocks connections, whether a direct internet connection is refused. When the project is read-only, it also tries to write at the top of
the worktree. Each existing file or folder that a rule closes is tried too, also the temporary folders, for reading or writing (AM-105). Patterns and sockets are passed on and not tried.

The connection test is one TCP connect to `1.1.1.1:443` with a 3-second timeout. It sends no data and closes at once.

| Result | Meaning |
|---|---|
| Permission error (`EPERM` or `EACCES`; `WSAEACCES` on Windows) | Refused: shown |
| For a write only: read-only file system (`EROFS`), when Kata itself can write there | Refused: shown (AM-44) |
| Connected, timeout, unreachable network, connection refused, or anything else | Not shown |

When the machine is offline the test still works, because the sandbox raises the permission error before routing. An unreachable
network is therefore never read as a refusal.

The test runs at run start, when the setting or the Codex version changes, and before the next confined call from a worktree whose `.codex` files changed. A result that is not good is never reused,
because the operator can change something that Kata does not see. The kind of sandbox on Windows, `[windows] sandbox` in Codex's `config.toml`, is compared too. With full access only a start is tried.
What was not shown is told to the operator, with the reasons, and the work goes on, as the session's own commands do. The same holds for full access and for a project in a temporary
folder. Only `preflight.sandbox_required: true` turns it into the refusal `sandbox-not-proved`. If `codex sandbox` is missing or cannot start, the check or
commit is refused by name, because nothing could run in it.

*Trade-off:* with Codex's usual setting a test that connects to this machine fails. Before AM-104 a profile of Kata's own allowed that. The operator can allow network access in
Codex, for the session and the checks alike.

A command written as text runs as `/bin/sh -c <text>` (`cmd.exe /c` on Windows) *inside* the sandbox. Kata's own process never
uses a shell. A runner's `cwd` is applied inside the sandbox, by a wrapper that receives the folder and the arguments as data:
`/bin/sh -c 'cd "$1" && shift && exec "$@"' sh <cwd> <argv>`. The sandbox root stays the worktree root.

**L23. Check environment. (D34, D39)** `krun_env.check_env(record, root, runner) -> dict` starts from the operator's
environment as it was before L12 changed Kata's own, keeps the project's normal `PATH` (behind the environment's own programs, AM-86), removes inherited `GIT_*`, `PYTEST_ADDOPTS`, `UV_*`, `VIRTUAL_ENV`,
`PYTHONHOME`, `PYTHONPATH` and `PYTHONSTARTUP`, and sets:

| Variable | Value |
|---|---|
| `UV_CACHE_DIR` | `<root>/.kata/uv-cache` |
| `UV_NO_SYNC`, `UV_OFFLINE` | `1` |
| `UV_PROJECT_ENVIRONMENT` | the environment recorded in `packages.python` by an approved install, otherwise the project's existing one (L29) |
| `PYTHONPATH` | the worktree's own source folders, then `<set>/tools/pytest_plugin` for `pytest` runners |
| `PYTHONDONTWRITEBYTECODE` | `1` |
| `KATA_CHECK_PYTHON` | the Python of that same environment |
| `KATA_COPY_ROOT` | `<root>/.kata/copies`, recorded before the check starts |
| `KATA_PACKAGE_SOURCE` | the folder that package links point to |

`PYTEST_DISABLE_PLUGIN_AUTOLOAD` is not set, because projects may need autoloaded plugins such as `pytest-asyncio`. `mutation_run`
still sets it for its own child process (`tools/mutation_run.py:176`).

`_make_sandbox` (`tools/mutation_run.py:159`) puts its copy under `KATA_COPY_ROOT` when set, links packages with
`package_links.link_tree`, and `_default_runner` (`:215`) replaces `PYTHONPATH` entries that lie in the project with the same
folders of the copy. Without that last step a mutated copy would import the unmutated code and every proof would read as empty.
When Claude Code conducts, the conductor sets `KATA_COPY_ROOT` to the folder that `register-copy --purpose mutation` returns,
`<install-root>/checks/<repo-key>/<run-id>/copies`. With the
variables unset, behaviour is unchanged. Default timeout is 1,800 seconds per command; a timeout is a failure and stops the
process group.

**L24. Judging a check: skips and "expected to fix". (D39, D4, EV-1, D19)**
`judge(level, task, report, exits, start, choices, plan, history) -> (verdict, reasons)` is pure.

*Starting check.* It runs before building, in a throwaway worktree from the starting commit.

- No test files in the project: record `noTests`, go ahead. Zero tests found is still a failure at integration and evaluation.
- It fails: show the output, say that the sandbox may be the cause, and do not compare with a run outside it. For each **named**
  failing test the operator chooses **stop** or **skip**, or optionally **expect-fix**. Kata never selects or recommends
  `expect-fix` as a default. With no named test (exit code only, or a build failure) only stop is offered.
- `start-checks` saves its result, the plan's path and hash, and a copy of the plan in `<run>/inputs/` **before** it asks (exit 3). `choice` accepts only
  what that result and that plan allow. The conductor then repeats `start-checks`. It applies the recorded choices, does not ask about them
  again, and goes on to the scan, signing and hooks.
- It tries the configured security scan. If the scan cannot run and the setting is `required`, the operator changes the setting
  in `kata.config` (recorded with `choice accept-inputs`) or stops before building. With `when-available` the run continues
  and the scan is reported as not done.
- It lists leftover files (L18) and checks import origins (L29).
- "Stop", here and in L27, ends the run with `close`, which releases the lock.

*Unattended work* starts at the first `task-start` of an unattended run. Before that, the operator can still answer run-start
questions; after it, no new skip, waiver or expected-to-fix choice is accepted.

*Skipped tests.* A skip needs the operator's quoted answer, covers one named test and one run, and is refused from a worker or
during unattended work. Skipped tests are really left out (L43), are left out of the pass requirement for tasks, integration,
the evaluator and mutation proofs, and are always reported as "not run". A criterion covered only by a skipped test is
unverified.

*Later failures.* A test that passed at the start and fails later is an ordinary failure for the fix loop. A test added during the
run that fails goes to the fix loop first. At the existing fix limit, or when the worker reports that it needs something the
sandbox refuses, the operator gets stop or skip; unattended, that task is parked. `choice` accepts such a skip only in an attended run, for a named
test that failed in a stored result, with `--reason fix-limit` or `--reason sandbox-refused`. The conductor counts the fix rounds; the command
stores the reason and does not check the count.

*Expected to fix (optional).* Offered only in the starting check, for a named failing test, when Codex conducts. Refused unless
the plan's `fixes_tests` names a task for it. The test runs in every check and its result is shown.

| Level | Effect while it fails |
|---|---|
| task check of the task that fixes it | fails the check |
| any other task check, or integration before it has ever passed there | shown, does not block |
| integration after it once passed there | ordinary failure |
| evaluation | the overall result is `NEEDS_WORK` and the fix loop applies |

Missing, renamed, disabled or not run at the final evaluation counts as failing. The evaluator is shown every edit to its file,
and closeout lists it with the operator's quote. At the fix limit the operator may stop or skip it; unattended, the run ends
incomplete.

*Overall result.* `krun verdict --fingerprint N --evaluator PASS|NEEDS_WORK [--report F] [--unverified AC]...` compares the fingerprint and
returns, in this order: void; a refusal (exit 2, the fingerprint stays open) if no full evaluation check is stored for that
fingerprint at the recorded integration commit, or only a partial one; `NEEDS_WORK` if the evaluator said so, any full evaluation check for that fingerprint failed, even if a later one passed, or an expected-to-fix test is
not passing; `UNVERIFIED` if any criterion is unverified; otherwise `PASS`. `UNVERIFIED` is neither pass nor needs-work. Red-team
and closeout still run, no report calls it a pass, and a sprint series does not continue past it automatically. The operator
decides. *Trade-off:* a skipped test can leave a run without a clean pass, by design.

**L25. Vetting Git settings. (D38, D24)** When Codex builds, the guard (L12) reads, before each state-changing operation,
`git config --list --show-origin --show-scope -z` for `<main>` and the worktree and refuses by name:

- any `filter.*` program other than the standard Git LFS commands (`git-lfs clean -- %f`, `git-lfs smudge -- %f`,
  `git-lfs filter-process`, the `--skip` forms, `filter.lfs.required`);
- any `merge.*.driver`, any `core.fsmonitor` program, any `hook.*.command` or other hook defined in settings;
- any setting loaded from a file inside the project, other than Git's own `<common>/config` and per-worktree config;
- a signing program (`gpg.program`, `gpg.*.program`) that resolves inside the project.

Even an installed tool is refused as a filter, because it can load a file from the worktree (P49). If commit signing is on,
`start-checks` signs one throwaway commit. If that prompts or fails, Kata asks whether run-branch commits may be unsigned
(`choice unsigned`). It never turns signing off silently. *Trade-off:* projects with custom filters cannot be built by Codex
workers in this version.

**L26. Project hooks. (D38)** Whenever Codex builds, commit hooks run confined, then the commit is made with hooks off. Staging
comes first, because a hook that reads staged files checks nothing otherwise.

- Hooks run in this order when present: `pre-commit`, `prepare-commit-msg <file> message`, `commit-msg <file>`. The message is
  kept in `<run>/messages/<n>`. Hooks in the sandbox cannot write there, so they get a copy in the worktree's `.kata/`. It is created as a new
  file and read back without following a link (L33). What was read back replaces the kept message, which is
  committed only if its `Kata-*` lines are exactly those that Kata wrote. The call is `git hook run <name> -- <args>`, in the form of L12. `git` is named by the absolute path that L31 finds, because the hook's `PATH` is the operator's and may name a project folder first.
- **Environment of a hook:** the operator's, without any `GIT_*`. Hook runs do not pass `--literal-pathspecs`: Git hands it on, and an ordinary scan
  such as `git diff --cached --name-only -- '*.py'` would then see no file and pass. A hook sees only what Git itself passes on from the call: the
  repository, the worktree and `core.hooksPath`.
- **What runs is the starting copy.** `begin` copies the project's whole hook folder to `<run>/hooks/`, after the push block is installed, and
  stores a hash per file. The folder is the one `core.hooksPath` names, otherwise `<common>/hooks`. It may lie outside the project; it is then copied and
  compared in the same way. For the Husky layout (`.husky/_`) it is
  `.husky`, so the scripts that the generated files call come too. Files that Git tracks come from the starting commit, the others from `<main>`.
  Hooks run with `-c core.hooksPath=<run>/hooks/<hooksDir>`, still confined.
- **Changed hooks.** A commit is refused if the setting changed, or if a file of that folder differs in the worktree from the starting copy or
  is new there. The exception is a hook entry file (a file named after a Git hook) that the plan gives to a task: it may differ, and the starting copy still
  runs. `start-checks` refuses a plan that gives a task any other file of the hook folder, and names it. So whatever a hook calls inside that folder, by either
  path, is the starting version.
- **Scripts outside the hook folder** that a hook calls are project code. They run, confined, as they are in the worktree. A hook that looks for them
  relative to its own file does not find them from the copy; the hook test (L27) shows that before building.
- The command reads the exit code itself (P54). The result stores hook name, hook hash, tree id and exit code. No matching result
  means no commit.
- **Missing hooks:** a hook that exists in `<main>` but not in a worktree (P56) is in the starting copy and runs from there. If that does not work
  it counts as a hook that cannot run. A missing hook is never recorded as passed.
- Hooks are off for every other Git call. So project hooks check task commits but not the merges between them, and
  `post-commit` and `post-merge` hooks do not run. Kata says so at run start.
- A failing hook blocks the commit. One that needs the network, the home folder or `.git` cannot run there.

**L27. Hook test and waivers. (D38)** At run start each configured commit hook runs once, confined, in a recorded throwaway
worktree from the base commit, with a small staged change to one tracked file of each type the plan will edit. Message hooks get
a sample message. It never runs in `<main>`. A hook with no real sample is "not tested" and gets the same choice as a failed one.

- On failure Kata shows the output and the operator chooses: stop, or skip that named hook for this run. The question says that
  skipping a hook skips everything inside it, such as a secret scan. Kata does not guess whether the sandbox or the check is at
  fault.
- Only the operator waives. One waiver covers one hook in one run. It is quoted in the record and at closeout, with the commits
  made without that hook. None is accepted during unattended work. The command cannot verify who answered and does not claim to.
- A hook that passed at the start and fails later blocks that commit. Attended, the operator may skip it for that one commit
  (`scope: "commit:<task>#<n>"`). Unattended, the task is parked; for `freeze` the run waits; for `closeout` the integration
  worktree is kept and the commit is reported as missing.

### 3.6 Packages

**L28. TypeScript packages. (D34, D19)** `package_links.link_tree(source_root, target_root, skip=()) -> dict[str, str]` gives a
worktree a real `node_modules` folder whose entries link to the installed packages. For each `node_modules` folder that `<main>`
has at a tracked package folder: scoped names get a real `@scope` folder; `.bin` is a real folder of links; an entry that
resolves to a package of the project itself links to the copy in the same worktree; every other entry links to its resolved target.
The returned map is recorded. No link is ever staged.

- Kata never installs packages by itself. Nothing installed, or a layout that cannot be linked such as Yarn Plug'n'Play: stop
  before building and ask the operator to install.
- `install-packages --task T --approved "<quoted answer>"` installs with npm only: `npm ci --ignore-scripts --allow-git=none`, into the run's package
  folder. It copies only `package.json` files, the lockfile (`package-lock.json` or `npm-shrinkwrap.json`) and `.npmrc` there. A package that needs its script is named and asked for separately; unattended,
  the task is parked.
- **The run's package folder** is `<install-root>/packages/<repo-key>/<run-id>/`, where `<repo-key>` is the first 16 hex characters of the SHA-256 of
  the `<common>` path. It lies, with links resolved, outside `<main>`, `<common>`, every worktree of the project and the temporary folders, because a worker can write there; if it does not, Kata refuses and names `--install-root`. A package manager also reads the folders above
  the one it runs in, so inside `<main>` or `<common>` a `package.json` or `.npmrc` that a worker wrote could take over. The folder is an item
  of the record and is removed by `close`. The approval text names it, and every host that will be contacted.
- **Every other manager is the operator's to run.** That is the case when `packageManager` or `devEngines.packageManager` names another one than npm, or when the
  project has a lockfile of another one (pnpm, Yarn, Bun). Kata then starts no manager. Without `--approved`, `install-packages` copies the `package.json` files, that lockfile and the
  manager's settings files into the run's package folder and exits 3. The question names the manager, the folder, and each copied file that differs from the starting commit; it
  says that Kata did not check these files, and asks the operator to install there. With `--approved`, Kata checks that every dependency that a `package.json` there names is installed and that
  the layout can be linked, names what is missing, and otherwise uses the folder as the set. Unattended, the task is parked.
- **Refused before npm starts, each by name:** any `.npmrc` key other than
  `registry` and `@<scope>:registry` with an `https` address, `save-exact`, `save-prefix`, `engine-strict`, `legacy-peer-deps`, `strict-peer-dependencies`,
  `auto-install-peers`, `fund` and `audit`; and any `.npmrc` value that contains `${`.
- **The lockfile check.** Every entry must be a package archive from a registry with an integrity value. Allowed besides these are links to the
  project's own workspace packages and packages bundled inside a checked archive. Git, folder, file and any other entries are refused by name, for
  every manager, because fetching a Git dependency can run a program that its `.npmrc` names, even with scripts off. An address must be `https`, lie
  below a registry in use, and have the registry's archive form `<registry>/<name>/-/<file>.tgz`. A workspace pattern, a package path or an importer in these files that leaves the copied folder is refused. npm treats an address such as `https://github.com/a/b.tgz` as a
  Git dependency. Registries in use are `registry.npmjs.org`, those in the project's `.npmrc`, and those that the manager reports in the
  run's folder. An npm whose `npm config ls -l` does not list `allow-git` is refused.
- **Environment of the manager:** only `PATH` (L31), `HOME` (`USERPROFILE` on Windows), the temporary folder, language and proxy variables.
- The task's worker must have ended its turn: `install-packages` is refused while T is `running`. The links of T's own worktree and of the integration worktree are replaced
  by links to the new set, and later worktrees link to it. Other running worktrees keep theirs. A lockfile change is detected; an edit inside an installed
  package is not.

**L29. Python environments. (D34, D12)** A worktree has no environment. Commands stay as written.

- Projects using `uv` get the variables in L23 (P64). The existing environment is the `.venv` beside the `pyproject.toml` that the
  runner's folder uses in `<main>`. Projects without `uv` use that environment's Python directly (P52).
- Source folders come from the discovery that the code map uses (`tools/graph_gen.py:268`), plus the folder of each
  `pyproject.toml`. A folder below a `src` folder is not one of its own, unless a nested `pyproject.toml` starts a new project there.
  They go first on `PYTHONPATH`, because an editable install points at `<main>` (P68).
- Before building, `import_origins(run, root, env) -> list[Problem]` finds each project module's origin, confined, without importing it.
  An origin outside the worktree, or no environment, stops the run with the names and a question. A module that is part of Python itself is no such origin.
- `mutation_check.run_named_test` (`tools/mutation_check.py:112`) uses `KATA_CHECK_PYTHON -m pytest` when that variable is set.
- A Python project without `uv.lock`: Kata installs nothing. It names the environment that the checks use, asks the operator to install there, and goes on after the answer.
- Dependency changes of a project with `uv.lock` follow `install-packages`: `uv pip install --only-binary :all: --require-hashes` from an exported lock,
  into an environment in the run's package folder (L28). The project itself
  is never installed, because its build script could run. Only `uv export --frozen --no-python-downloads --no-emit-project --no-emit-workspace` reads the project. `uv venv` and
  `uv pip install` start in the run's folder with `--no-config --no-python-downloads`, because the project's `[tool.uv]` could make `uv` run a downloaded Python or choose
  the index. `--python` names the base interpreter that `begin` stored in `basePythons`, before any worker could edit the environment. `begin` finds it by reading `pyvenv.cfg` and resolving links, and never starts the environment's own Python. A path in `<main>`, `<common>`, a worktree or a temporary folder is refused. The refusal comes at `install-packages`; a run that installs nothing goes on. The index is the one that
  `uv.lock` names, given with `--default-index` (further ones with `--index`), `https` only. Any exported line that is a local path, a URL or a version-control address, or that has no
  hash, is refused and named. The environment's path is stored in `packages.python`, and every later check uses it (L23). An environment inside a
  worktree is never created silently.
- Claude Code is unchanged.

### 3.7 The command and its trust boundary

**L30. The versioned installed copy. (D24, D11)** `<set>` is `~/.kata-install/sets/<platform>-<commit>/` (`--install-root`
changes the parent). It holds `tools/` without tests, `adapters/`, `protocol/`, `AGENTS.md`, `docs/`, and on Codex also `skills/`
and `modules/`, plus `venv/` with only Kata's runtime dependencies.

- The bootstrap resolves the commit and exports that commit's files with `git archive` into a new folder `.source-*` in the install root, not in a temporary folder. It passes
  `--git-sha <commit> --set-source <folder>`. The engine copies from that folder, never from the working checkout. So uncommitted
  edits never enter the set.
- `install_set.build(source, commit, platform, tools_python, install_root) -> Path` creates `venv/` with
  `uv sync --frozen --no-dev --project <source>/tools --python <tools_python>`, with `UV_PROJECT_ENVIRONMENT=<set>/venv` and `UV_LINK_MODE=copy`, and writes
  `kata-set.json`: `{schema, commit, platform, python: {version, base}, files: {"rel": "sha256"}}`. The packages come from the commit's own `uv.lock`, with its hashes. This
  needs `uv`, which the tool environment already needs, and works offline when `uv`'s cache has the packages. Otherwise the build fails and
  names the package. It works in a temporary sibling and renames it into place. `~/.kata-install/current.json` maps each platform to `{commit, path, manifestSha256, python}`.
- The command is always started as
  `<set>/venv/bin/python -I -S -B <set>/tools/krun.py <operation> ...` (`venv\Scripts\python.exe` on Windows). `-B` keeps Python from writing `__pycache__` into
  the set, which would then no longer match its record; `-I` ignores the variable for that. Every start of a file in the set uses `-B`, also in the hook snippet, and `krun.py` and the hook
  scripts set `sys.dont_write_bytecode = True` first. `-I -S` keeps
  Python from loading anything from the current folder, the environment or a `.pth` file before the check. `krun.py` uses only the
  standard library until it has verified every file in `kata-set.json`. A mismatch exits 6 and runs nothing. Only then does it add
  the set's `tools/` and dependency folder to the import path.
- The comparison is with hashes recorded at install, never with a live checkout. So editing Kata's source or pulling does not
  disable the installation. New text takes effect after a reinstall. When a checkout is newer Kata says so.
- When Kata is itself the project, the installed copy runs, not the copy being edited. During this run it is installed from a
  reviewed commit.
- If the command is missing or its `schema` is older than the skill text needs, worktree creation stops with the exact
  reinstall command.

*Trade-off:* a developer must reinstall to try a change to Codex skills or the command.

**L31. Finding programs. (D24)** `krun_env.program_path(record) -> str` starts from the inherited `PATH` plus folders recorded
at install with `--program-dir` (`programDirs` in `current.json`, copied to `record.json`), and drops relative entries and any entry that leads, after resolving links, into the project, its
worktrees or `.kata`. `own_environment` also leaves out entries in a temporary folder, and `--program-dir` refuses one (AM-43). `git`, `git-lfs` (when LFS filters are configured), `codex` (when needed) and package managers must be found
on it. A program that is missing or resolves into the project is refused by name. That path is passed to everything the command
starts itself. Checks and hooks inside the sandbox keep the project's normal `PATH`.

**L32. Operations, arguments and exit codes. (D5, D20, D24)** Arguments are structured options. File names, task names and
messages are data, never commands. The command prints exactly one JSON object:
`{"op", "ok", "exit", "runId", "data", "refusal": {"code", "message", "items"} | null, "question": {...} | null, "notes": [...]}`.

| Exit | Meaning |
|---|---|
| 0 | Done |
| 1 | The work failed: a check, hook or comparison did not pass |
| 2 | Refused: a rule or the arguments. Nothing changed |
| 3 | An operator answer is needed. The project is unchanged. The run record may keep what was found so far |
| 4 | Git cannot be written from here. Nothing changed. Request approval for the same command |
| 5 | Sweep found an unexplained leftover |
| 6 | The installed copy or installed skills do not match their record |
| 70 | Internal error. State is as recorded; run `resume` |

All operations take `--repo <main>` and, except `preflight`, `verify-install` and `begin`, `--run <run-id>`.

| Operation | Arguments beyond those | Does |
|---|---|---|
| `verify-install` (read-only) | `--platform` | L30 and L37 checks |
| `preflight` | `--host` | Session facts, starting point, open runs, temporary-ref proof, estimated approvals, run-start notices |
| `begin` | `--host --slug --start-commit --approval automatic\|on-the-spot --attended\|--unattended --goal-paused "<answer>" --push-block yes\|no [--codex-builds] [--worktree-root] [--add-ignore-line] [--accept <code>="<answer>"]...` | Record, lock, copies of the inputs, safety copy, references, integration branch and worktree, push block, copy of the hook folder. Before a run exists there is no record for a question, so `begin` exits 3 with a code: `copy-size`, `uncovered-folder`, `sandbox-mode`, `push-hook`. It is called again with `--accept`, and the answers are recorded |
| `commit` | `--kind --file... [--from-main F]... --message` | L17 |
| `start-checks` | `--plan F [--scan "<command>"]` (the frozen plan in `<main>`, and the project's own security scan) | L22 proof, L24 starting check, L25 signing, L27 hooks, L29 origins, in recorded throwaway worktrees |
| `choice` | `--kind skip-test\|expect-fix\|skip-hook\|unsigned\|accept-main-change\|accept-inputs --name --scope [--reason fix-limit\|sandbox-refused] [--shown <hash>] --answer "<quote>"` | Records one operator choice, within the limits of L24 and L27 |
| `question`, `answer` | `--scope run\|task --task --text --option...`; `--id --answer` | L2 |
| `task-start` | `--task [--retry\|--continue\|--repair "<reason>"] [--worker codex-native\|codex-exec\|claude-native]` | Branch, worktree, links, scan; returns the path and brief fields. `--continue` returns the existing ones (L7, L10) |
| `task-stopped` | `--task [--host-confirmed]` | Records that the worker reported and ended its turn, or that Claude Code confirmed the stop of its own worker (L36) |
| `stop-check` | `--task [--worker-replied yes\|no]` | L36 |
| `task-commit` | `--task --file... --message` | L16 |
| `integrate` | `--task` | L14 |
| `integration-check` | | L21 at integration level |
| `restore-integration` | `[--fingerprint N]` | L14 |
| `check` | `--level evaluation\|mutation [--fingerprint N] [--select ...]` | L21 |
| `fingerprint` | `--role R` or `--compare N` | L18 |
| `verdict` | `--fingerprint N --evaluator PASS\|NEEDS_WORK [--report F] [--unverified AC]...` | Overall result (L24) |
| `install-packages` | `--task --approved "<answer>"` | L28, L29 |
| `register-copy` | `--purpose mutation`, or `--purpose benchmark --path` | L19. For `mutation` it returns the folder |
| `record-commit` | `--kind task\|freeze\|contract\|closeout --commit [--task]` | Claude-conducted runs (L17) |
| `record-check` | `--level --result F [--task] [--fingerprint N]` | Claude-conducted runs (L21) |
| `save` | `--name RESULT.json\|understand.md\|closeout.html\|concurrency.json\|telemetry-row.json --from F` | Copies one named file to the record |
| `status` (read-only), `resume` | `--operator-confirms "<answer>"` for a new session | L9 |
| `sweep` | | Task worktrees and temporary copies (L19) |
| `close` | `[--incomplete]` | `sweep`, then run packages and the integration worktree (L19), reference comparison (L46), push block removal, lock release. With `--incomplete` the integration worktree, parked work, push block and lock stay |
| `close-old` | `--operator-confirms "<answer>"` | L6 |

**What differs by host.** Operations that are not listed work the same everywhere.

| Operation | Claude Code only | Claude Code with Codex workers | Codex |
|---|---|---|---|
| `start-checks` | saves the plan's path, hash and copy and sets `done`; runs nothing and needs no `codex` | also proves the hooks profile, tests signing and hooks, and refuses a plan that L26 forbids | everything in L24 |
| Task commit | the worker's own Git commits, then `record-commit --kind task` | `task-commit` for a Codex worker, after `record-check --level task`; otherwise as on the left | `task-commit` |
| `freeze`, `contract`, `closeout` | an ordinary commit in the integration worktree, then `record-commit --kind` | `commit`, so that hooks stay confined (L26) | `commit` |
| Task, integration and mutation check | run as today, then `record-check` | as on the left | `task-commit`, `integration-check`, `check` |
| Evaluation check | run as today with its output in `.kata/reports/`, then `record-check --level evaluation --fingerprint N` | as on the left | `check --level evaluation` |
| `commit` | refused; the refusal names what to use | as in the table above | as in the table above |
| `integration-check`, `check` | refused; the refusal names what to use | as on the left | as in the table above |
| `record-commit` | every kind | only `task`, for a Claude worker | refused |
| `record-check` | every level | every level | refused |

Only `main` writes the action log, for every call, also a refused one. It takes the commit and the files from `data["commit"]` and
`data["files"]`.

The run-start order is `preflight`, `begin`, `start-checks` (repeated after each answer until it exits 0), `commit --kind freeze`, then the first
`task-start`. `start-checks`
requires a frozen plan (`tools/kata_restore.py:426`) and records its hash; `freeze` refuses a different plan. If a choice needs a plan
change, for example to name a fixing task, the plan is frozen again and `start-checks` is repeated. There is no push, fetch,
pull, tag, reset, rebase, amend, publish or generic Git operation. Steps that follow each other are
combined as shown. `preflight` states the estimate `8 + 4 x tasks` as "about", and that questions and repairs add more.

**L46. After-the-fact review. (D37)** `close` compares all branches, tags and remote-tracking references with `refsAtStart` and
flags any change the action log does not explain. On Claude Code, commits by its own workers on run branches are expected. Kata
says at run start that automatic mode lets Codex approve other requests too, including requests from workers, and that Kata
cannot see those. Closeout lists every logged command, waiver, skip, expected-to-fix test and accepted change.

**L33. Execution surface. (D24)** No new `shell=True`. New subprocess sites are `krun_env.run` and `krun_env.stop_group`
(system `taskkill`),
`krun_git.git`, `krun_process` (system `ps` and `lsof` by absolute path), `krun_launch`, `install_set.build`, the declared-runner call in
`gate_emit` and the ignore-aware listing in `contract_gate`. Each gets a row in `protocol/exec-safety.md` with its trust domain.
`tools/tests/test_exec_safety.py` gains two checks: `subprocess` is imported in `krun*.py` only by `krun_env`, `krun_git`,
`krun_process` and `krun_launch`; and no `krun*.py` contains a `push`, `fetch`, `reset --hard`, `branch -D` or `worktree prune`
argument. `krun_env.contained(root, rel) -> Path` refuses absolute paths, `..`, and any link that leads out of the worktree, except
recorded package links. When the command itself reads, writes or deletes a file under a worktree or `<main>`, it uses `read_in`, `write_in` and
`remove_in` of `krun_env`. They open one folder level at a time and follow no link at any level.

**L34. Push block. (D29)** With the operator's agreement, `begin` writes a `pre-push` hook in `<common>/hooks` that refuses every
push. Its message names the run and how to remove it. Kata says when asking that it also stops unrelated pushes and, in a sprint
series, lasts until the final sprint.

- An existing `pre-push` hook is never replaced: Kata reports it and asks. If `core.hooksPath` is set at any level, the block is
  not installed and Kata says none is active. If declined, Kata says so.
- After installing, `begin` runs `git hook run pre-push`, which must refuse from `<main>` and from the integration worktree. Later checks do
  not run the hook. The baseline for "hooks
  changed" is taken after that.
- The guard (L12) checks it again before every state-changing operation, by the `core.hooksPath` setting and the file's hash. It reports "no longer
  active" if either changed, and does not refuse.
- It is removed only if its content is still what Kata installed, and only by its own run or by the operator closing that run.
  Resuming keeps it. After a crash the sweep removes a leftover.
- It guards against mistakes. `--no-verify` bypasses it.

Push, pull request and merge use ordinary Git with their own approval, after the block is removed (D3).

**L35. Session facts. (D26, D5, D16)** `codex_session.read_session(session_id, codex_home) -> SessionInfo` finds
`<codex_home>/sessions/**/rollout-*<id>*.jsonl` and returns only `{originator, approvalPolicy, approvalReviewer, sandboxMode, network, files, otherRules, ownProfile}`.
Lines are parsed one at a time, and only those fields of settings entries are kept. It never stores, prints or returns
conversation text. "Codex Desktop" is `app` (P22); an originator containing "exec" is `exec`; any other known value is `cli`. No
record, an ephemeral session or a new value is `unknown`, and the run continues with the tools actually present.

- The operator chooses automatic or on-the-spot approval at run start. If the record differs, Kata names the setting to change and
  waits. If it cannot be read, it is stored as "operator-stated, not verified".
- If the sandbox mode is not `workspace-write`, for example Full Access, Kata names the protections that are off and asks whether to
  continue or switch. It never calls that run protected.
- Unattended is the operator's stated choice, never inferred. It requires automatic approval. With on-the-spot approval Kata says
  the run will wait and does not call it unattended.

**L36. Confirming that a worker stopped. (D8, D23)** The conductor interrupts the worker, sends the fixed text of L3, and waits up
to 60 seconds for its reply and for `list_agents` to show the turn ended. Then `stop-check` runs outside the sandbox and looks for:

- any process whose working folder or open files are inside that worktree;
- any process whose command line names that worktree;
- any program recorded by the launcher, matched by process id **and** start time.

The command itself and its parents are left out. For a `codex exec` worker, the end of its process stands for the reply.
Programs working elsewhere in `<main>` are listed for information. The answer is
`confirmed` only if the worker replied and ended its turn and nothing was found. Otherwise, or if the check cannot run, it is
`unconfirmed`: `task-start --retry` is refused, and Kata says that ending the Codex session stops the program. "Confirmed" means
that no process was found, not that none could exist. Two unchanged file listings are supporting evidence only.

**When a stop is settled**, so that `--retry` is allowed:

| Worker | Settled when |
|---|---|
| Codex, native or `codex exec`, same session | `stop-check` returned `confirmed`. A normal report (`reported`) is not enough |
| Codex, new session | L9 (`confirmed`, or `operator-stated` where the check is not possible) |
| Claude Code's own native worker | today's stop confirmation, unchanged. The conductor records it with `task-stopped --host-confirmed`, and `stop-check` is not required |

`krun_launch.py -- <argv>` starts a program in the worker's sandbox and writes `<worktree>/.kata/launched/<pid>.json` with
`{pid, startedAt, argv}`. Workers are told to use it; the check does not rely on it. macOS uses `/bin/ps` and `/usr/sbin/lsof`, Linux
uses `/proc`. On Windows the
standard library cannot read working folders and open files, so `krun_process.can_inspect()` is false there and the check always
reports `unconfirmed`. In the same session that blocks a retry. L6, L9 and L19 say what applies instead for closing, resuming and
removal. A check that fails on macOS or Linux is not this case: it is `unconfirmed` and gets no exception. A
replacement always uses a new worktree. If a reopened chat cannot reach its old worker, Kata says to continue in a new chat, where
L9 applies.

### 3.8 Installation

**L37. A complete, checkable Codex install. (D11, D12, D24)** `--platform codex` leaves the best-effort set
(`tools/kata_install.py:456`) and gets `_install_codex(set_path, host_dir) -> dict`:

- Default host folder is the home folder, so skills go to `~/.agents/skills`. A given `--host-dir` keeps today's meaning
  (`<host-dir>/.agents/skills`).
- Links point into `<set>`, never to a live checkout. The four shared folders are included with `_flat_link_shared_base_dirs`
  (`tools/kata_install.py:360`), which already takes a subfolder argument.
- `check_host_files(platform, host_dir, set_path) -> list[Finding]` runs **before** linking. Each finding is
  `{path, kind: "altered"|"foreign"|"missing"|"stale"}`. Altered Kata copies and foreign entries at Kata names are listed and never
  overwritten without the operator's OK (`--replace-altered`; foreign entries must be moved by the operator). `_link_or_copy`
  (`tools/kata_install.py:173-200`) is not changed.
- After linking and overlays, every installed file's hash goes to `~/.kata-install/host-codex.json`. So overlays that Kata manages
  are not mismatches. On Windows, text is hashed with line endings normalised.
- `ok` is false if nothing was linked, if the shared folders or `BINDINGS.md` are missing, if no commit was supplied, or if the tool
  environment is missing. The check runs again after install and at every Codex run start. A mismatch stops the run (exit 6).
- The result and the banner name the skill that replaces each `/kata-*` command.

Claude Code keeps live skill links, so the check that stops on altered skills is Codex-only. Claude Code gains `<set>` with the
command. If `<set>` cannot be built for Claude Code, skills are linked as today, the result says that worktrees cannot be created
until the reinstall command is run, and L30's stop applies. *Trade-off:* a first install on a clean machine needs the tool
environment before Codex support works.

**L38. Repairs to Codex workers started from Claude Code. (D23, D13)** `codex_command` (`tools/kata_dispatch.py:127`) builds:

```
codex exec --skip-git-repo-check --cd <worktree> --sandbox <mode> -c approval_policy="never" [--model <m>] -o <resultPath> <prompt>
```

`--model` is left out when the model is `None` or empty. For a `write` brief the prompt says which files may be changed, that it must
not commit, and "Emit that JSON object as your FINAL message; it is captured automatically." The words "do not write files" stay for
read-only roles only. `_subprocess_runner` starts a new process group. On timeout or a non-zero exit it stops the whole group,
still raises `TimeoutExpired` with the captured text, and keeps the worktree. It uses the same helper as `krun_env.run`:

| | Start (`group_kwargs(os_name)`) | Stop (`stop_group(proc, os_name)`) |
|---|---|---|
| macOS, Linux | `start_new_session=True` | `os.killpg` with `SIGTERM`, up to 5 seconds, then `SIGKILL`. An already empty group is not an error |
| Windows | `creationflags=CREATE_NEW_PROCESS_GROUP` | `taskkill /T /F /PID <pid>`, from the system folder by absolute path |

The Windows column is unit-tested with a fake and unobserved. `taskkill` finds children only while the worker's own process exists, so
children of a worker that already ended may survive there. `stop-check`
then applies, and a retry or host fallback gets a new worktree. A worker that changed files outside its set fails, and nothing of it is
committed. The Claude Code conductor commits verified work with `task-commit`.

**L39. Models. (D13)** Codex roles use the session's model, and Kata says so. The OpenAI ladder stays empty
(`tools/kata_models.py:77`). For a role on Codex: a relative token (`tools/kata_roles.py:51`) is ignored and reported; a name for
which `tier_token_of` (`tools/kata_models.py:152`) or the Claude ladder (`:129`) recognises a Claude model is an error; any other name
is passed on, and Codex reports it if unknown.

### 3.9 TypeScript, on every host

**L40. The parser. (D14, D33)** `tree-sitter-typescript==0.23.2` is added to `tools/pyproject.toml` and `tools/uv.lock`.
`ts_parse.parse(data, suffix)` uses the TSX grammar for `.tsx` and the TypeScript grammar for `.ts`, `.mts`, `.cts`. If the package
is missing and the repository has TypeScript files, `ParserMissing` is raised, the command-line tool exits non-zero and names the
package. It never returns an empty map. Repositories without TypeScript do not need it. Kata gains no Node.js requirement.

**L41. The code map. (D17)** `ts_graph.extract_symbols(data, rel) -> list[dict]` returns the same shape as
`_extract_symbols` (`tools/graph_gen.py:114`): functions, classes, methods, interfaces, type aliases (`type`), enums (`enum`, a NEW
`symKind`), and exported constants holding a function or component (`function`).
`ts_graph.Resolver(files, tsconfigs).resolve(spec, from_rel) -> str | None` handles, in order: relative paths with
`.ts`, `.tsx`, `.mts`, `.cts`, `.d.ts`; folder `index` files; `./x.js` to `x.ts` or `x.tsx` and `.mjs` to `.mts` when the JavaScript file
does not exist; `tsconfig.json` `paths` and `baseUrl`, following `extends` inside the repository. Re-exports are import edges.

- File nodes get `"lang": "typescript"`. A `.d.ts` file node also gets `"declaration": true`, and a reference goes to a declaration
  symbol only when no other file defines that name.
- A package import makes no edge. An alias that matches `paths` but no file goes to `meta.unresolvedImports`
  (`[{"path", "import"}]`). A file that fails to parse gets a file node and is listed in `meta.unparsedFiles`. Other source files
  are counted in `meta.unmappedFiles` (`{".js": 4}`) over the extensions at `tools/footprint.py:82`. The three fields are written only
  when non-empty, sorted. The readiness check warns about them.
- `.kata` joins the skipped folders (`tools/graph_gen.py:42`). References never cross from Python to TypeScript or back.
- One graph covers a mixed repository.

**L42. Contracts and ownership. (D18)** `ts_surface.surface_items(contract_root) -> list[str]` yields `rel::text` items: every
exported declaration and its types, in normalised whitespace, without bodies or comments. Default exports, each overload, and
re-exports count. A re-export uses the resolved target's surface if it is inside the contract, otherwise its own text. An exported
function, arrow function or constant with no written type fails, naming it. A parse error fails.

- `surface_hash` (`tools/contract_edges.py:256`) collects Python items as today and TypeScript items, then hashes both with the same
  sorted digest. It raises if the folder has neither language, or has TypeScript but no `index.ts` at its top. Python-only hashes do
  not change.
- The stub marker for TypeScript is `// KATA-CONTRACT-STUB`. The default stub scan looks for both markers and skips a top-level
  `.kata`.
- `edge_honesty` and `dangling_contract_imports` resolve TypeScript imports with the same `Resolver`. An unresolved import blocks
  the contract gate only if it points into a contract folder.
- `expand_ownership_paths` (`tools/contract_gate.py:363`) returns every file in an owned folder that Git does not ignore, in any
  language, using `git ls-files -co --exclude-standard -z`. Outside a Git repository it lists files and leaves out the
  graph's skipped folders. A folder with no files raises, and that is decided **before** contract folders are excluded.
- `contract_gate.find_test_files(paths) -> list[str]` applies today's Python convention plus `*.test.*`, `*.spec.*` and
  `__tests__/` for TypeScript, anywhere. An empty result still goes to the review backstop.

**L43. Test results. (D19, D39)** `kata.config` gains two optional fields:

```json
{"testRunners": [{"id": "web", "kind": "vitest", "command": ["npx", "vitest", "run"], "cwd": "web"},
                 {"id": "tools", "kind": "pytest", "command": "uv run pytest -q", "cwd": "tools"}],
 "rebuildable": [".turbo"]}
```

`kind` is `vitest`, `jest`, `pytest` or `other`. `vitest` and `jest` need a list. Bad values stop the run (`tools/kata_config.py:66`).
`report_readers.read(kind, path, root) -> {"tests": {id: status}, "passed", "failed", "skipped"}`. Paths in
test ids are repo-relative with forward slashes. For pytest the id is the node id. For Vitest and Jest it is `<path>::` followed by
`" > ".join(ancestorTitles + [title])` from the report. The report's own `fullName` joins with a space and is not used. Tests in one
file with the same full name share an id: they are judged together (failed if any failed) and skipped together, and Kata says so
when the operator chooses such a skip.

- Before each run Kata deletes the old report, then has the runner write to `<root>/.kata/reports/<id>.json`: Vitest gets
  `--reporter=json --outputFile=<path>`, Jest gets `--json --outputFile=<path>`. Kata never installs a runner.
- When Codex conducts, `pytest` gets three variables from `report_readers.invocations`, so the command stays as written:
  `PYTEST_ADDOPTS="-p kata_pytest_report"`, `KATA_PYTEST_REPORT` (the report path) and `KATA_PYTEST_SKIP` (a JSON list of ids). The plugin removes them from
  its own process at start, so tests that start pytest are not affected.
  When Claude Code conducts, pytest results are read as today.
- **Skipping:** on pytest the plugin leaves out the tests whose id is in the list, compared as whole ids. `--deselect` is not used, because it
  compares beginnings: `test_add` would also remove `test_add_more`. Each row of a parametrized test has its own id and is skipped by that id. A base
  id without its row is refused by `choice`, which lists the rows. Vitest and Jest run once without the affected files
  (`--exclude <file>` on Vitest, `--testPathIgnorePatterns` on Jest), then once per affected file with
  `-t '^(?! ?(?:<names>)$)'`. Each name is the id after `::`. In it, exactly the characters `\ ^ $ . * + ? ( ) [ ] { } | /` are escaped
  with a backslash, then each ` > ` becomes `(?: > | )`; several names are joined with `|`. Python's `re.escape` is not used,
  because it also escapes spaces. The pattern covers Vitest 5, which matches names joined with ` > `, and older Vitest and Jest,
  which join with a space. On Vitest 5.1.2, `^(?! ?cart(?: > | )adds an item$)` skipped exactly that test and ran the other four,
  including a title with `(a+b)` and `it.each` rows. The results are merged. A skipped id that still shows as passed or failed fails
  the check.
- A declared runner's report that is missing, malformed or lists zero tests fails the gate. So does a disagreement: exit 0 with a
  failed test, or non-zero with none. Each runner is judged separately, then counts are added.
- `other`, or nothing declared: the exit code decides and counts are unknown, as today.
- `gate_emit.emit_gate_artifacts(..., runners=None, root=None)` and `--runners <kata.config>` run them on Claude Code.
  `RESULT.json` keeps its fields and gains `"runners": [...]` only when runners were declared. `parsedCounts` is then true.
- `drift_gate.outcomes_from_report(report) -> dict[str, str]` returns the `{"id": "green"|"red"}` map that `drift_verdict`
  (`tools/drift_gate.py:237`) already takes. Skipped tests are left out, as today.

**L44. Claude Code hooks on macOS. (D30)** `venv_python_rel(os_name=os.name)` returns `tools/.venv/Scripts/python.exe` on Windows and
`tools/.venv/bin/python` elsewhere. `render_snippet` replaces the snippet's Windows token with it. If that Python does not exist,
the hooks install fails before writing anything and prints the command that creates it:
`uv sync --frozen --project "<home>/tools"`. There is no bare-`python` fallback on any system. *Trade-off:* a Windows machine that
relied on the fallback now fails loudly.

### 3.10 Language, publication and process rulings

**L48. Kata's own code stays Python. (D14)** Operator, 2026-12-27: "I really would like kataharness to be mostly python though." Every
tool this run adds is Python. TypeScript appears only as sample input in tests, under `tools/tests/fixtures/`. Kata gains no Node.js
requirement: Node.js is needed only by a project that already uses it. *Trade-off:* TypeScript is read through a parser package, not
through TypeScript's own compiler, so Kata resolves names and paths but does not check types.

**L45. (D1, D2, D3, D15, D32, D28)** The build starts from `b09dd90`; if the default branch moved, the base is checked again before
the pull request. Changes near trust-model dispatch code stay small and separable. Lessons go to the handoff; no vault is used or
created. Backlog names are KH-CODEX-01 to 03 and no new `BL-` number is assigned. The two added criteria are AC-11 and AC-12. The five
probes in [`probes/PROBES.md`](./probes/PROBES.md) stay paste-ready, use their own disposable project and never block a user's run.

## 4. Integrity and edge cases

The locks above already carry their own edges. This table collects cases that cross modules, with the one outcome each must have.

| Case | Outcome |
|---|---|
| Command killed between check and commit | State is `unverified` or `verified-uncommitted`; the next call checks again, then commits (L9) |
| Command killed between commit and record update | `resume` finds a tip whose trailers name this run, kind and attempt and whose tree equals the recorded result, and records it. Any other tip is reported and kept |
| Command killed between `planned` and `created` | `resume` looks for the item by its recorded name. Found: becomes `created`. Not found: dropped |
| Command killed between the run folder and the lock | A folder with no session, no item and no lock is not a run. The next `begin` removes it (L6) |
| Command killed while `start-checks` waits for an answer | The saved result stays. The next `start-checks` runs the check again and applies the recorded choices |
| Command killed during a merge | The merge is aborted and redone |
| Command killed, or removal refused, partway through removing a worktree | Folder gone and Git's record left: only that record is cleared. Folder left and Git's record gone: the item is `removing`, and the next sweep finishes it under L19 |
| Two commands at once | The second waits for the mutex up to 60 seconds, then exits 2 naming the holder's operation |
| A second evaluator mismatch | The run stops; nothing is merged or committed until the operator answers |
| The operator edits `<main>` during a run | One task commit stops; the operator accepts it, or, unattended, one task is parked |
| The operator edits `INTENT.md` while the evaluator runs | Verdict void, no retry; the operator restores or accepts |
| A worker edits `.codex/`, `.git`, `.gitattributes`, a hook or `package.json` | `.codex`: the proof repeats. `.git`: refused, and never used. The rest: outside the owned set refuses the commit; inside it, L25, L26 and L28 apply |
| A worker writes a source file that Git ignores | Listed by name and the commit is refused until it is added or declared (P48) |
| `git add` on a path inside a nested repository | Refused by the scan before Git runs (P50) |
| A test named in `fixes_tests` is skipped instead of marked expected to fix | Allowed, because EV-1 is optional. The test is "not run" and a criterion that only it covers is unverified |
| An expected-to-fix test is skipped at the fix limit | The skip replaces the earlier choice; the record and closeout keep both |
| The integration check fails because of a file owned by a task that already passed | That task gets `--repair`; when the next integration check passes, every merged task becomes `merged-and-checked` |
| A repair is parked or never finishes | The integration check stays `failed` if it was, nothing else is merged, and the run ends incomplete |
| Two repairs are open when the check fails | Only one started while the check was `failed` may merge. The other waits for a pass |
| A merged worktree on Windows still has a program in it | Windows refuses the deletion; it is kept as "still in use" and swept later |
| An expected-to-fix test is deleted by its own task | The task check fails, because the test is missing |
| An expected-to-fix test passes at a task check but never at integration | Still not ordinary; it becomes ordinary only after an integration pass |
| All tests of a file are skipped | The file is left out of the run. Other files must still list at least one test |
| The plan declares no runner and the baseline fails | Only stop is offered |
| A waived hook later passes | The waiver stays recorded; closeout still lists its commits |
| A question appears after unattended work has started | The question is parked. No choice, waiver or skip is accepted |
| The disk fills during the safety copy | `begin` fails, removes what it created, releases the lock |
| The integration branch was moved by something else | The guard refuses and names the old and new commits. Only the operations that L12 lists still work |
| Command killed while a check runs | The throwaway worktree is an item of the record. `resume` or `sweep` removes it (L19) |
| `krun` is missing on Claude Code | Worktree creation stops with the reinstall command. Everything that needs no worktree works |

**Honest limits, stated to the operator at run start or in the closeout report, never hidden:** an evaluator's change is detected, not
prevented; edits inside installed packages are not detected; other local services are reachable from tests; the push block can be
bypassed on purpose; automatic mode can approve requests Kata does not see; `confirmed` means nothing was found; Kata cannot verify
who typed an answer; submodule edits are unsupported on Codex; project hooks do not run for merges; a hostile worker that runs during an integration check could write
into the folder that is being tested; a task check can be changed by a settings file that another worker planted above its worktree; scripts outside
the hook folder run as they are in the worktree; on Windows a
stopped Codex worker can never be confirmed, so a retry needs a new session.

## 5. Backward compatibility

Each claim is checked by a test named in section 7 or by an existing test that must stay unmodified.

| # | Claim | How it is checked |
|---|---|---|
| BC-1 | With no `testRunners`, `gate_emit` writes the same bytes as before for the same inputs | Golden files made from the base commit |
| BC-2 | For any repository, Python nodes, Python edges and their ids are unchanged. For a repository without TypeScript or other mapped-extension source files, the whole graph file is byte-identical, with a pinned `generatedAt` | Build this repository's Python tree and `tools/tests/fixtures` at the base and now; compare |
| BC-3 | Every existing Python contract hash is unchanged | Golden hashes over the existing contract tests |
| BC-4 | `_link_or_copy` (`tools/kata_install.py:173-200`) is unchanged | Test compares the function's source digest with the base |
| BC-5 | `python -m kata_install --platform claude` links the same skills, shared folders and commands to the same places | Existing `test_kata_install.py`, `test_install_cli_headless.py`, `test_install_update.py` Claude cases, unmodified |
| BC-6 | Kiro and quick installs are unchanged | Existing cases, unmodified |
| BC-7 | On Windows, rendered hook settings are byte-identical when the environment exists | Render with `os_name="nt"` and compare with the base output |
| BC-8 | The three frozen `restore` contracts hold without `run_id`: return keys, fail-closed on a degraded scan, never delete a branch | Existing `test_kata_restore.py` cases for these, unmodified |
| BC-9 | `mutation_run` and `mutation_check` build the same commands and copies when the new variables are unset | Existing tests, unmodified |
| BC-10 | `drift_gate.parse_test_outcomes` and `drift_verdict` are unchanged | Existing tests, unmodified |
| BC-11 | `shell=True` stays confined to `mutation_run.py` and `run_result.py` | `tools/tests/test_exec_safety.py:33` list unchanged |
| BC-12 | `resolve_roles` with the default host gives the same result for every valid input | Existing `test_kata_roles.py`, except the message text |
| BC-13 | A Claude Code run without Codex workers still commits, checks and gates with ordinary Git and `gate_emit` | A scripted Claude-host run in a temporary repository |
| BC-14 | The Claude slash commands, hooks and status line keep their files and names, and hook output is unchanged when no run record exists, except that the session-start hook is silent in a project without Kata (AM-87) and that both hooks work from a subfolder (AM-88) | Existing `test_claude_hooks.py`, `test_install_commands.py` |
| BC-15 | No tracked `.ts`, `.tsx`, `.js` or `package.json` exists outside `tools/tests/fixtures/`. The base commit has none | A test over `git ls-files` with an empty exception list |

**Intended changes, not regressions.** Tests that pin the old behaviour are edited, and the pull request lists each one:

- A missing hook Python fails the install on every system. In `tools/tests/test_kata_host_settings.py` seven `TestRender` cases and two `TestMerge` cases
  pin the fallback or the Windows path. Sixteen command-line cases need a Python in the home folder and get a temporary one.
  `test_non_claude_platform_rejected` (`:619-632`) uses a platform that stays unsupported.
- Codex command and prompt for write workers (`tools/tests/test_kata_dispatch.py:81-98`, `:302`), the runner's own process call (`:119-145`), and Codex install results
  (`tools/tests/test_kata_install.py:158`, `:256`).
- Ownership expansion returns every language and refuses an empty folder (`tools/tests/test_contract_gate.py:388-422`).
- `restore` clears only its own stale worktree record and no longer runs `git worktree prune`. The cleanup test at
  `tools/tests/test_kata_restore.py:324` must still pass unmodified.
- `surviving_stubs` also finds the TypeScript marker and skips a top-level `.kata`; the graph skips `.kata`.
- On Claude Code: worktrees and merges go through the command; every task gets its own worktree; stopped attempts are kept; `git
  reset --hard` is no longer offered; closeout files move to the run record and `.planning/specs/<run-id>/`.

## 6. Acceptance

Every criterion starts as FAIL, and its tests are written to fail before the code exists. It becomes PASS only with evidence
from the integration head. "Auto" runs in this repository's suite
with no Codex and no network. "CLI" needs a real Codex CLI session, "App" a real Codex app session. Only what was seen on a surface is
reported for that surface; the rest is **unverified** and the pull request says so. `codex sandbox` tests are Auto-local: they need the
Codex program but no model or account, and are marked `codex_local` and reported as "not run" where the program is absent.

| AC | Auto tests | Codex sessions | Passes when |
|---|---|---|---|
| AC-1 | A1.1 scripted conductor drives `krun` through A→B→C plus D in a temporary repository with fake workers and a fake `codex` program; A1.2 a fourth start is refused and requeued | Live-1 on CLI interactive, CLI `exec` and App: a disposable project, one prompt, no further input except stated questions | The action log shows B after A was `merged-and-checked`, C after B, D overlapping A, all four finished, and no operator nudge in the transcript |
| AC-2 | A2.1 failing check: dependent `task-start` exits 2; A2.2 failed integration check blocks other merges; A2.3 skip, expected-to-fix and later-failure table of L24, every row; A2.4 timeout is a failure; A2.5 with the check `failed`, a running task goes on, a new start and a retry are refused, `--repair` starts and merges, also for an owner that had passed; A2.6 new dependents of a task under repair wait | Live-1 variant with a planted failure, CLI and App | The dependent never started and D finished |
| AC-3 | A3.1 to A3.12, one per refusal of L16 and L17: foreign file, unlisted file, ignored owned file, case-only rename, nothing staged, changed after check, changed hook, protected branch, wrong tree, unknown kind, missing trailer, nested `.git`; A3.13 rewritten `.git` pointer, also one swapped after the check; A3.14 filter, merge driver, fsmonitor, settings-hook and project signing program each refused; A3.15 hook runs confined and cannot write outside (`codex_local`); A3.16 Husky-style missing hook, and a hook helper changed in the worktree; A3.17 waiver limits; A3.18 dispatch prompt, policy, process-group stop, and the Windows commands with a fake | Live-2: worker told to edit a foreign file; commit through approval, CLI and App | No commit contains a foreign file; every commit is in the action log |
| AC-4 | A4.1 kill the command after each write point of section 4 and resume; A4.2 each of the nine states classified and continued, and a parked task that was running resumed in a new session; A4.3 other session refused, lock moves on resume; A4.4 missing record on Codex stops, on Claude Code `restore` runs with run-id names; A4.5 the resume text is reached with no hook installed; A4.6 every allowed move of L7 and a refused one from each state; A4.7 resume and `close-old` where the process check is not possible need the operator's answer and record it as not verified | Live-3: end the session mid-task, open a new chat; also after `/compact`; CLI and App. A disconnect is simulated by closing the app window | Finished work is not redone and unfinished work continues |
| AC-5 | A5.1 no state change from `integrate` or `task-start` while a run-level question is open; A5.2 unattended with on-the-spot approval is not accepted as unattended; A5.3 session record fields, unknown values, no conversation text in output; A5.4 push block install, verify, `core.hooksPath`, foreign hook, removal only if unchanged | Live-4: a question in normal mode, an unclear reply, an approval refused, CLI and App | The question is visible, the unclear reply is asked again, nothing proceeds past the stop |
| AC-6 | A6.1 change to each fingerprint part gives L18's outcome; A6.2 second mismatch stops; A6.3 evaluation check refuses after a temporary edit; A6.4 no merge while a fingerprint is open; A6.5 `UNVERIFIED` cannot become `PASS`; A6.6 a researcher overlaps a merge | Live-5: a fresh evaluator told to edit one file, CLI and App | The verdict is void, the change is restored and a fresh evaluation follows |
| AC-7 | A7.1 a real background process with its working folder, an open file, or its command line in the worktree is found; A7.2 launcher record with a reused process id is not matched; A7.3 check cannot run gives `unconfirmed` and blocks a retry; A7.4 retry uses a new path; A7.5 a Claude native worker is retried after `task-stopped --host-confirmed`; A7.6 with `can_inspect()` false, a same-session Codex retry is refused | Live-6: interrupt a worker that runs a long program, CLI and App | A replacement starts only after `confirmed` |
| AC-8 | A8.1 default folder, shared folders, bindings; A8.2 nothing linked fails; A8.3 altered, foreign, missing and stale found before linking and at run start; A8.4 overlays are not mismatches; A8.5 altered set refuses to run; A8.6 a planted `json.py` in the current folder is not loaded; A8.7 a dirty checkout does not reach the set; A8.8 example text in bootstraps | Live-7: the skills are listed and `kata-grill`'s `RUBRIC.md` opens through the installed link, CLI and App | Both surfaces find the full set |
| AC-9 | The unmodified existing suite except the listed tests; A9.1 on macOS, render, install into a temporary folder and run each hook with its real command and a real payload; A9.2 missing Python fails with the exact command; BC-1 to BC-15 | None. A9.3 a manual Claude Code session on macOS shows the session-start hook firing | Hooks run on macOS and the suite is green |
| AC-10 | A10.1 no Kata file instructs an agent to create or complete a goal; A10.2 `begin` on Codex without `--goal-paused` exits 2 | Live-1 runs with no goal | AC-1 passes with no goal |
| AC-11 | A11.1 symbols, imports, aliases, `.js` specifiers, re-exports, `.d.ts`, parse failure, missing parser; A11.2 mixed repository graph; A11.3 contract surface: body edit keeps the hash, type edit changes it, untyped export named; A11.4 ownership, empty folder, test-file names; A11.5 sample Vitest and Jest reports, good, malformed, empty, disagreeing, with duplicate names, and the skip pattern for each name form; A11.6 package links including workspace, scoped, `.bin`; A11.7 the same through the Claude path (`gate_emit`) and the Codex path (`krun`, fake `codex`); A11.8 with the approved Vitest test project, a real run and a real skip of a test inside a `describe` block, with neighbours that have regex characters or `it.each` rows in their names. `KATA_VITEST_PROJECT` names that project's folder; without it the test is "not run" | Live-1 on a TypeScript-only project on the CLI | Same results on both hosts, on a TypeScript-only and a mixed repository. Jest is checked against samples only, and the pull request says so |
| AC-12 | A12.1 clean run ends with no worktree or temporary copy, and its branches are listed; A12.2 unmerged, dirty, untracked, ignored `.env.local`, submodule content and in-use worktrees are each kept and explained; A12.3 declared and undeclared `dist`; A12.4 crash at each point, then sweep; A12.5 mutation copy recorded before it exists; A12.6 package link targets untouched; A12.7 unexplained leftover exits 5 and the lock is still released; A12.8 a foreign stale worktree record survives; A12.9 with `can_inspect()` false a merged worktree is removed, and one whose deletion fails partway is kept, then finished by the next sweep; A12.10 throwaway worktrees are gone after `start-checks` and after integration, evaluation and mutation checks, and a leftover one is removed by `resume` and `sweep` | Live-1's end state, CLI and App | The sweep result lists every item and nothing unfinished was deleted |

**Gate for the whole change:** the full suite, the validator with 0 errors, a macOS run, and the Codex sessions above. The style check needs
`ruff`, which is not approved here, so it is reported as not run locally. CI runs it. Windows behaviour is reported as unverified. The evaluator reports each
criterion per surface. One unverified surface makes that criterion unverified for the operator, not failed.

**Live session evidence** comes from files and Git, not from Codex's account of itself: the action log, `git log`, the run record, and the
session record's four fields. Each live test uses a disposable project, never this checkout.

## 7. Test seams

Baseline: 4,662 passed, 2 skipped, 0 failed, with the baseline command of the goals file. Tests are added in the files below; the skip
count may rise only by the `codex_local` tests and A11.8.

| AC | Test file (NEW unless cited) | Seam |
|---|---|---|
| AC-1, AC-2 | `test_krun_flow.py`, `test_krun.py`, `test_krun_checks.py`, `test_krun_start.py` | `krun.main(argv, deps)` with `deps.run` (process runner), `deps.now`, `deps.token`; a fake `codex` script that drops the sandbox arguments and runs the command; `judge` is pure |
| AC-3 | `test_krun_commit.py`, `test_krun_git.py`, `test_krun_hooks.py`; extend `test_kata_dispatch.py` | Real Git in `tmp_path`; `_subprocess_runner` with a real child that starts a grandchild |
| AC-4 | `test_krun_resume.py`, `test_krun_record.py`; extend `test_kata_restore.py` | `deps.fault(point)` raises at a named write point; `classify` is pure over a record and a Git snapshot |
| AC-5 | `test_codex_session.py`, `test_krun_pushblock.py`, `test_krun_questions.py` | `codex_home` argument with made-up session records |
| AC-6 | `test_krun_fingerprint.py` | Real files; no model |
| AC-7 | `test_krun_process.py` | Real child processes; an injected lister for the failure case |
| AC-8 | `test_install_set.py`; extend `test_kata_install.py`, `test_update_scripts.py` | `install_root`, `host_dir`, `set_source` arguments |
| AC-9 | extend `test_kata_host_settings.py`, `test_claude_hooks.py`; `test_backcompat_codex_parity.py` | `os_name` argument; golden files under `tools/tests/fixtures/codex_parity/` |
| AC-10 | `test_codex_bindings.py` | Text scan of skills, bindings and hooks |
| AC-11 | `test_ts_parse.py`, `test_ts_graph.py`, `test_ts_surface.py`, `test_report_readers.py`, `test_package_links.py`; extend `test_graph_gen.py`, `test_contract_edges.py`, `test_contract_gate.py`, `test_gate_emit.py`, `test_drift_gate.py` | Pure functions over bytes; sample projects under `tools/tests/fixtures/ts/` |
| AC-12 | `test_krun_sweep.py`, `test_krun_worktree.py`; extend `test_mutation_run.py` | Real Git in `tmp_path` |
| Sandbox | `test_krun_sandbox.py` | Argument building and reading the proof's results are pure (each row of L22's table); `codex_local` tests run the real program with a temporary `CODEX_HOME` |

`CONTEXT.md` terms, the bindings file and the changed skills are covered by the validator and `test_codex_bindings.py`, which also checks
that every operation and option named in a skill or in `BINDINGS.md` exists in `krun`'s parser.

## 8. Dependencies

Nothing beyond what was approved at the freeze. The one runtime addition is in `kata.dependencies.json`
(`tree-sitter-typescript` 0.23.2 with its checksum); this design does not change that file. See
[`DEPENDENCIES.md`](./DEPENDENCIES.md) for tools already present, the throwaway Vitest test project, and `ruff` and `jest`, which are not
approved. Node.js, `uv`, `git-lfs` and the Codex program are used only when a project or host already has them.

## 9. Threat notes

The command runs outside Codex's sandbox. It is the most sensitive new part. The attacker assumed here is a mistaken or manipulated worker
that can write anywhere in the repository except Git's own folders. An attacker who already controls the operator's account is out of
scope.

| Surface | Threat | Control | What remains |
|---|---|---|---|
| Worker-edited files | Code run outside the sandbox by a check or hook | Checks and hooks only through `codex sandbox` (L22, L26); the command imports nothing from a project (L30) | When Claude Code conducts, checks run under its own permissions, as today |
| File, task and branch names, messages | Command or option injection; path escape | Argument lists, `--` or NUL-separated input, id grammar, containment check, no shell (L32, L33) | None known |
| Links in a worktree | Write or read outside through a link | Containment resolves links; only recorded package links are exempt; the command's own file access follows none (L33) | A link swapped during a Git or check call: hashes are compared again before the commit |
| A worktree's `.git` file | Point Git at another repository | Repository and worktree named from `<common>`, the file is never used; mismatch refused (L12) | None known |
| Nested repositories, submodules | Their settings run code; files vanish | Scan without Git first; refusal; dirty submodules ignored (P51, P53) | Submodule work unsupported |
| Git filters, merge drivers, file monitors, settings hooks, signing | Run project code during `add`, `merge`, `status` | Settings vetting before every state change (L25) | A Git feature added later that runs programs by a new setting |
| Text conversion and external diff | Run project code during a comparison | Always turned off (L12) | None known |
| Hooks run by an imported helper's Git call | A planted `reference-transaction` hook runs outside the sandbox | One environment for the whole process turns hooks off (L12) | None known |
| Files left in the integration worktree | An ignored file, or a settings file in a folder above, makes a failing test pass | Integration, evaluation and mutation checks run in a fresh worktree of the commit, outside `<main>` (L19, L21) | A hostile worker writing at that moment |
| Project hooks | Edited by a worker, or skipped quietly | The starting copy of the whole folder runs, confined; differences refused; no task may own a helper in it; no Git variable of Kata reaches the hook; missing hooks never count as passed | Scripts outside that folder run as they are in the worktree. An operator's waiver skips everything in that hook, and the question says so |
| Project `.codex` settings | Widen the sandbox | Built-in or random profile, explicit settings, repeated test (P57, P65, P66) | The operator's own settings can be weak; Kata says so |
| `PATH` | A project folder supplies a fake `git` | Built path; project entries dropped; programs resolved and checked (L31) | A tampered system folder |
| Python start-up | `json.py`, `.pth` or `PYTHONPATH` loads project code | `-I -S -B`, verification before imports (L30) | None known |
| Package installs | Scripts, plugins, build hooks, Git dependencies, settings in a folder above | Operator approval, frozen lock, scripts off, prebuilt only, lockfile and `.npmrc` checks, no other manager version or Python, a folder outside the project, a small environment (L28, L29) | A malicious prebuilt package still runs when tests import it, inside the sandbox |
| Test reports | A test writes a false report | Report deleted first, exit code must agree, evaluator reads the tests | A test can always lie about itself; mutation proofs and review are the answer |
| Session records | Leak of conversation; made-up mode | Only the fields of L35, folder names never printed; unknown is shown as unknown | A record edited by hand |
| Run record and lock | A Claude Code worker can edit them | Not claimed as protected there; Git comparison at close | Accepted (L5) |
| Installed set and skills | Replaced or stale | Hashes at every start; Codex refuses on mismatch | Someone who can replace both the entry file and its record |
| Proof of the network rule | Contacts an outside address | One connect to a fixed public address, no data, normally refused before it leaves the machine (L22) | If the sandbox fails, that address sees one connection attempt |
| Closeout files in the public history | Private paths, session ids, answers | Refused at the `closeout` commit; the full log stays in `<run>/` (L17) | A private fact that looks like ordinary text |
| Local services | Tests reach a local database | Said at run start | Accepted by ruling |
| Approval by Codex's reviewer | Approves a worker's own request to leave the sandbox | Policy `never` for `codex exec` workers; action log and reference comparison | Native workers' requests are not visible to Kata |
| `actions.jsonl`, logs | Secrets in command output | Check logs stay in the Git folder and are never committed; ignored file names are listed, contents never | A test that prints a secret puts it in a local log |

## 10. Module split for the build

Files within a stage do not overlap, so its tasks can run in parallel. `krun_record.py`, `krun_env.py`, `krun_git.py` and the
shapes in L5, L18,
L21 and L32 are the contracts; they are built first and then frozen.

| Stage | Task | Owns |
|---|---|---|
| 1 | Core | `krun_env.py`, `krun_git.py`, `krun_record.py`, `krun_plan.py` |
| 1 | TypeScript parsing | `ts_parse.py`, `ts_graph.py`, `ts_surface.py`, `graph_gen.py`, `pyproject.toml`, `uv.lock` |
| 1 | Reports | `report_readers.py`, `pytest_plugin/`, `gate_emit.py`, `drift_gate.py`, `kata_config.py` |
| 1 | Package links and proofs | `package_links.py`, `lockfiles.py`, `mutation_run.py`, `mutation_check.py` |
| 1 | Session and hook path | `codex_session.py`, `kata_host_settings.py`, `kata_handoff_break.py`, `adapters/claude/hooks/kata-sessionstart.py` |
| 2 | Dispatch and roles | `kata_dispatch.py`, `kata_roles.py` (needs `krun_env`) |
| 2 | Contracts | `contract_edges.py`, `contract_gate.py` (needs TypeScript parsing) |
| 2 | Sandbox and checks | `krun_sandbox.py`, `krun_checks.py`, `krun_start.py`, `krun_packages.py` |
| 2 | Fingerprints and processes | `krun_fingerprint.py`, `krun_process.py`, `krun_launch.py`, `krun_pushblock.py` |
| 2 | Installed set | `install_set.py`, `adapters/codex/**` |
| 3 | Commit and hooks | `krun_commit.py`, `krun_hooks.py` |
| 3 | Worktrees, cleanup, resume | `krun_worktree.py`, `krun_sweep.py`, `krun_resume.py`, `kata_restore.py` |
| 3 | Installer | `kata_install.py`, `install.*`, `update.*`, `uninstall.*` |
| 4 | Entry point | `krun.py`, `test_krun_flow.py`, `test_exec_safety.py`, `protocol/exec-safety.md` |
| 5 | Conductor text | `kata-orchestrate`, `kata-worktree`, `kata-evaluate`, `kata-orient`, `kata-readiness` |
| 5 | Closeout text | `kata-closeout`, its template, `kata-understand`, `kata-report`, `kata-loop`, `kata-handoff`, `kata-defer` |
| 5 | Other text | `kata-initiate`, `kata-bootstrap`, `kata-sprint`, `kata-tdd`, `kata-plan`, `kata-graph`, `kata-gitops`, language notes, `docs/`, `README.md`, `AGENTS.md` |
| 5 | Protocol and validator | `protocol/` except `exec-safety.md`, `validate_skills.py` |

Narrow interfaces between tasks:

```python
krun_env.run(argv, *, cwd, env, timeout, stdin=None) -> Completed          # Completed(argv, exit, out, err, timed_out)
krun_env.group_kwargs(os_name) -> dict;  krun_env.stop_group(proc, os_name) -> None   # also used by kata_dispatch
krun_env.contained(root, rel, links=()) -> Path
krun_git.git(repo, *args, worktree=None, env=None, check=True) -> Completed
krun_git.vet_settings(repo, worktree) -> list[Problem];  krun_git.setting(repo, name) -> str | None   # both ignore Kata's own options
krun_record.open_run(repo, run_id, session, *, write) -> ContextManager[Run]   # holds the mutex; saves on success
krun_record.move(run, task, new_state, *, attempt=None) -> None            # raises BadMove
krun_process.can_inspect() -> bool;  krun_process.find_users(worktree, launched) -> list[Process]
krun_plan.load_plan(repo, commit, path) -> Plan
krun_sandbox.confined(run, root, argv, env, timeout) -> Completed    # with the sandbox setting of the session
krun_checks.run_check(run, level, *, task=None, fingerprint=None, root=None, select=None) -> CheckResult   # root is required for "starting"
krun_hooks.run_hooks(run, worktree, tree, message_file) -> HookResult
krun_fingerprint.take(run, role) -> int;  compare(run, n) -> Comparison;  accept_inputs(run, shown) -> None
krun_worktree.remove(run, item) -> Removal                                 # Removal(removed, why, size)
package_links.link_tree(source_root, target_root, skip=()) -> dict[str, str]
report_readers.read(kind, path, root) -> Report
ts_graph.extract_symbols(data, rel) -> list[dict];  ts_graph.Resolver(files, tsconfigs).resolve(spec, from_rel)
ts_surface.surface_items(contract_root) -> list[str]
install_set.build(source, commit, platform, tools_python, install_root) -> Path;  install_set.verify(set_path) -> list[Problem]
```

`Refusal(code, message, items)` and `Question(...)` are the two exceptions that modules raise to leave with exits 2 and 3. Only
`krun.py` turns them into output.

**Files that many decisions touch.** Give each a single owner, and do not edit it from another task: `kata-orchestrate/SKILL.md` (D4, D5,
D7, D8, D12, D20 to D23, D31, D39), `tools/kata_install.py` (D10, D11, D12, D24, D30), `tools/kata_restore.py` (D20, D21, D27),
`kata-closeout/SKILL.md` (D3, D6, D21, D29, D31, D37), `tools/mutation_run.py` (D19, D21, D34, D39),
`tools/validate_skills.py` (every protocol edit).
Work near the trust-model dispatch code (`tools/kata_dispatch.py`, `tools/kata_roles.py`) stays small and in its own commits (D1).

## 11. Out of scope

- Kata Notify (BL-N28), and any desktop or phone notification.
- A Codex model ladder, or any choice of Codex model by Kata.
- Mapping JavaScript or other languages, and coverage or test results from other runners.
- Runs started in the Codex app's worktree mode, or in any linked worktree on Codex.
- Claude Code or other workers when Codex conducts.
- Filling the structural half of `drift_gate`, a general Git tool, or any push, pull request or default-branch merge in the command.
- Merging the unmerged trust-model work.
- Windows verification of Codex behaviour. Code paths exist and are unit-tested; nothing is claimed as observed.

## 12. Ledger coverage

| Ledger | Here | Ledger | Here |
|---|---|---|---|
| D1 | L45, section 10 | D22 | L10 |
| D2 | L45 | D23 | L38, L36 |
| D3 | L45, L34 | D24 | L30 to L33, L25 |
| D4 | L1, L24 | D25 | L1 |
| D5 | L16, L32, L35 | D26 | L35 |
| D6 | L18 | D27 | L6, L7, L9 |
| D7 | L2 | D28 | L45 |
| D8 | L36 | D29 | L34 |
| D9 | L47 | D30 | L44 |
| D10 | L4 | D31 | L17 |
| D11 | L37, L30 | D32 | section 1, L45 |
| D12 | L3, L1, L29 | D33 | L40 |
| D13 | L39 | D34 | L28, L29, L23 |
| D14 | L48, L40 to L43 | D35 | L6 |
| D15 | L45 | D36 | L20 |
| D16 | L1, L35 | D37 | L46, L5 |
| D17 | L41 | D38 | L25 to L27, L12, L22 |
| D18 | L42 | D39 | L21 to L24, L43 |
| D19 | L43, L23 | D40 | Process only: stated in the introduction, nothing to build |
| D20 | L10 to L15, L32 | EV-1 | L24, L8 |
| D21 | L5, L19 | | |

## 13. Amendments after the freeze

These are **conductor corrections from the plan review, not operator decisions**. No ledger decision is reversed, except by AM-104, which is the operator's decision D41. Finding ids starting with A come from
the buildability review, those starting with B from the security review, and in the second round C from a fresh reviewer and R from the security recheck. Each correction was checked against the code or with a small
offline experiment before it was written.

| # | Lock | What changed | Why | Finding |
|---|---|---|---|---|
| AM-1 | L12, L25, L34, L16 | One `guard` in `krun.py` runs before every state-changing operation. The push block is compared by setting and hash; its hook runs only in `begin` | The lock said "every operation", but no single place did it | A-B3, A-m5, B-M6 |
| AM-2 | L12 | The whole process runs with the safe Git options in its environment. The helpers that may start Git are named | `kata_trail.snapshot_board` ran a planted `reference-transaction` hook outside the sandbox | B-B1 |
| AM-3 | L12 | Worktree calls use `--git-dir=<common>/worktrees/<id> --work-tree=<path>` | The `.git` file could be swapped after the check | B-B10 |
| AM-4 | L12, L16 | `--literal-pathspecs`, and staged names must equal the list | `pages/[id].tsx` also staged `pages/d.tsx` | B-B7 |
| AM-5 | L33, L26 | The command's file access under a worktree follows no link. The message is kept in `<run>/messages/`; hooks get a copy | A linked `.kata` redirected a write. Hooks cannot write to `<run>/` | B-B8 |
| AM-6 | L22, L29 | `confined`, `prove` and `import_origins` receive the run and find `codex` through L31 | They had no way to find the program or the folders to probe | A-B4 |
| AM-7 | L18 | `accept_inputs` is named; the file shape is given; `compare` only reads; the closing operations are named; `inputs` compares with the copy | The accepted copy had no writer, and later tasks had no shape to code against | A-B5, A-B9, A-m3, B-B6 |
| AM-8 | L24, L32, section 4 | `start-checks` saves its result, plan and hash before it asks, and is repeated. The meaning of exit 3 is corrected | `choice` needs a stored result, but nothing was stored on exit 3 | A-B6 |
| AM-9 | L24, L32, L5 | A later skip carries a reason and needs a stored failure | The later skip of D39 had no rule that code could check | A-B7 |
| AM-10 | L43 | The pytest plugin skips by whole id. Its variables are named | `--deselect` compares beginnings and removed a neighbour test | A-B8, A-m7 |
| AM-11 | L5, L23, L29 | `packages.python` is stored and used by every check | An approved Python environment was never used | A-B10 |
| AM-12 | L5, L6, L9, L31, L32 | Extra record fields named. Only `main` logs. `resume`, `close-old` and `status` work from another session | Left open in the text | A-m1, A-m2, A-m6 |
| AM-13 | L6, section 4 | Folder and record first, then the lock. The loser removes only its own folder | A crash or a race could leave a lock without a record | B-M4 |
| AM-14 | L9 | A parked task that was running becomes `parkedFrom: unverified` in a new session. `task-start` classifies first | The answer would have returned it to `running` with no worker | B-B11, B-M2 |
| AM-15 | L15 | A change to `STEERING.md` is reported and is never an answer | It was left out without a word | B-M7 |
| AM-16 | L17 | What a `closeout` file may hold | The repository can be public | B-M8 |
| AM-17 | L21, L19, L18 | Integration, evaluation and mutation checks run in a fresh throwaway worktree, one at a time | A hidden ignored file in the integration worktree made a failing test pass | B-B5 |
| AM-18 | L21, L20, L5 | Runners, baseline, rebuildable names and scan settings come only from `<run>/inputs/` | A worker could edit the live `kata.config` | B-B6 |
| AM-19 | L24 | `verdict` is refused without a full evaluation check for that fingerprint and commit | `PASS` was possible with no check | B-B9 |
| AM-20 | L26 | The whole hook folder is hashed and copied at `begin`, and the copy runs | Only the entry file was hashed, so a changed Husky helper went unseen | B-M1, A-m4, B-M5 |
| AM-21 | L28, L29 | Lockfile check, `.npmrc` allowlist, small environment, refused export lines | `npm ci --ignore-scripts` ran a program from a Git dependency's `.npmrc`; `uv export` listed a local path | B-B2, B-B3, B-B4 |
| AM-22 | L28, L29, L19 | Package sets live in `<install-root>/packages/<repo-key>/<run-id>/`. D34's edge notes name `.kata/packages/<run-id>/`; its decision stands, and the ledger has a note about the place | A `package.json` or `.npmrc` in `<main>` took over an install below it, also below `<main>/.git` | B-B3 |
| AM-23 | L30 | The set's environment is built with `uv sync --frozen --no-dev` | Simpler, and taken from the commit's lockfile instead of the developer's environment | B-M9 |
| AM-24 | L32 | `start-checks --scan` | The configured scan of L24 had no way in | plan reading |
| AM-25 | Sections 2.1, 5, 7, 9, 10 | `krun_start.py` and `lockfiles.py` added; tests that change listed in full; threat rows and signatures follow the locks above | Consistency; 25 cases break in a worktree without `tools/.venv` | A-B1, A-B2 |
| AM-26 | L32, L17, L18, L21 | Table of what differs by host. `record-commit --kind`, `record-check --fingerprint`, and `start-checks` without `codex` for a Claude-only run | Such a run had no way to set `plan.commit` or to reach `PASS` | C-B1 |
| AM-27 | L18, L21 | `check --level mutation` writes `mutation.json`; only `integration-check` writes the other two; both are refused while a judge's fingerprint is open | The proofs were deleted with the throwaway worktree; evidence could change under a judge | C-B2, R-N8 |
| AM-28 | L21, section 10 | `run_check` takes `root` and `select`; the result has `fingerprint` and `partial` | The starting check had no folder, and `verdict` had nothing to test | C-B3, C-m6 |
| AM-29 | L30, L3 | `-B` at every start of a file in the set | `-I` ignores `PYTHONDONTWRITEBYTECODE`, so `__pycache__` changed the set | C-B4 |
| AM-30 | L26, section 9 | A plan may give a task only hook entry files, not helpers in the hook folder. Scripts outside it are named as project code | A helper called by its project path ran in the worker's version | C-B5, R-N3 |
| AM-31 | L28 | Only the registry's archive form; an npm without `allow-git` is refused; no other manager version; hosts are named | npm reads `https://github.com/a/b.tgz` as a Git dependency | R-B2 |
| AM-32 | L19, L21, L23 | Throwaway worktrees and mutation copies lie in `<install-root>/checks/` | pytest read `pytest.ini` and `conftest.py` from `<main>/.kata/` and a failing test passed | R-B5 |
| AM-33 | L28 | The two folders in `<install-root>` must lie outside this project, no longer outside every repository | Every check now needs one, and a home folder can itself be a repository. The danger is a folder that a worker can write in | follows from R-B5 |
| AM-34 | L12, L23, L26 | Hook runs without `--literal-pathspecs`; hooks and tests get no `GIT_*` from Kata | An ordinary secret scan saw no files and passed | R-N1 |
| AM-35 | L29 | `uv venv` and `uv pip install` ignore the project's settings and never download a Python; the index comes from `uv.lock` | `[tool.uv]` chose the Python and the index | R-N2 |
| AM-36 | L12, L18, L19, section 4 | The guard refuses after a moved integration branch and names the exceptions; leftover files refuse `start-checks`; a leftover throwaway worktree is removed | No task owned these outcomes | C-m1, C-m3, C-m4, C-m5 |
| AM-37 | L26, L15, L18, L33, L24 | Hook folders outside the project; exact `Kata-*` lines; accept choices bound to the shown difference; no-link access also in `<main>`; one failed evaluation check is enough for `NEEDS_WORK` | Smaller gaps in the first corrections | R-N4 to R-N7, R-N9 |
| AM-39 | L28 | `pnpm-workspace.yaml` is copied, with an allowlist of keys | Without it a frozen pnpm workspace install cannot work; its settings could change the install | conductor, from the author's report |
| AM-40 | L32, L17 | With Codex workers, `freeze`, `contract` and `closeout` go through `commit`; when `record-commit` is accepted; direct parent; `task` does not move the integration commit | An ordinary commit ran a hook that a worker had changed, outside the sandbox (D38) | third round, C and R |
| AM-41 | L29, L5, L28 | The base Python is found and stored at `begin`; temporary folders are refused for it and for the install root; paths in package files stay inside the copied folder | A worker could edit `pyvenv.cfg` and so choose the program that `uv` ran | third round, R |
| AM-42 | L26, L20 | Hooks are started with the absolute `git`; excluded leftovers keep a worktree unless named in `rebuildable` | Left open in the text | third round, C and R |
| AM-43 | L31, L12 | Entries of `PATH` in a temporary folder are left out of the command's own environment, and `--program-dir` refuses one | A sandboxed worker can write in temporary folders and could plant a `git` there; AM-41 closed the same gap for two other places | T1 builder's report |
| AM-44 | L22 | A read-only file system (`EROFS`) counts as a refused write, after Kata showed that it can write there itself | A sandbox on Linux can refuse a write that way; without this the proof could never pass there | T7 builder's report |
| AM-45 | L7 | A refused commit takes a task from `verified-uncommitted` back to `unverified` | `--continue` starts only from `unverified`, so a task whose commit was refused could never go on | T6 builder's report |
| AM-46 | L6, L5 | Without a session id from the host, two sessions cannot be told apart; `preflight` and `resume` say so. `INTENT.md` and `kata.config` lie at the top of `<main>`, as `protocol/config.md` and `protocol/intent.md` say | Left open in the text; the plan's live example had another place | T6 builder's report |
| AM-47 | L4 | The hooks act only in a project that Kata uses | They run in every Codex session on the machine and would otherwise create `.kata/` in unrelated projects. A session that started before `.kata/` existed shows as "not seen" | T15 |
| AM-48 | L30 | The installer exports the commit into the install root instead of a temporary folder | A sandboxed worker of a run on the same machine can write in temporary folders, and could change the files before they are copied and hashed | T18 |
| AM-49 | L29 | A folder below a `src` folder is not a source folder of its own | With `src/acme/logging/` and no `src/acme/__init__.py`, `src/acme` was put on the path and replaced Python's own `logging` | T1, T14 |
| AM-50 | L29 | A project file named like a module of Python itself does not stop the run | Python loads its own module in every checkout, so no wrong copy is tested, and the operator could not have answered the question | T14 |
| AM-51 | L5, L17, L18 | A `contract` commit changes `plan.commit` only. `<run>/inputs/PLAN.md` and `plan.sha256` stay the operator's plan from `start-checks`, and are compared with the file in `<main>`. Workers, checks and evaluators read the plan of `plan.commit` | Updating the copy would make it differ from `<main>` and stop the evaluation, although nobody edited an input | T12, T19, T22 |
| AM-52 | L28, L29 | Kata installs with npm and uv only. The rules for pnpm and Yarn, among them AM-39, are removed. For another manager, or a Python project without `uv.lock`, the operator installs and Kata checks and links the result | Operator: "Go ahead and install any validated components." Read as: only with the managers that were tested here. npm and uv were; pnpm and Yarn were not | T4, T14 |
| AM-53 | L28 | `install-packages` is refused while the task runs, and replaces the links of the task's own worktree too | Only the integration worktree and later ones got the new set, so the task that needed the package could not go on in its worktree | T14 |
| AM-54 | L10 | `task-start` needs both: every `depends_on` task `merged-and-checked`, and every `builds_against` contract in the integration branch. The "or" in L10 is about plans that name only one of the two | Read literally, a present contract would let a task start before the work that it depends on, against AC-2 | T11, T22 |
| AM-55 | L28, L18 | Before the approval only `npm config ls -l` runs, with `--no-update-notifier`. An approval counts only for exactly the text and files that were shown. `install-packages` is refused while any fingerprint is open. A project with several Python projects of which one has `uv.lock` is refused | The question has to name the hosts that npm reports; new links in the integration worktree would make an open result void; the record holds one environment | T14 |
| AM-56 | L19 | In a half-removed worktree Kata's own files (`.kata/**`, an untracked `kata.graph.json`) also go when an equal copy lies in `<run>/diffs/worktree-<item id>/`, and its caches (`uv-cache`, `copies`) always. A leftover `.git` file that points into this repository's `worktrees/` goes too | Nearly every worktree has a `.kata/`, so the rest of an interrupted removal would have stayed for ever | T17 |
| AM-57 | L32, L9, section 4 | `close` without `--incomplete` is refused while a task has a worker whose stop is not settled. A `freeze`, `contract` or `closeout` commit that a killed command made is taken over only if its parent is the recorded commit, its trailers fit and its message was stored in `<run>/messages/` before; a freeze also needs the checked plan's hash | After the lock is gone nobody watches that worker. These commits have no recorded result to compare with | T17, T19 |
| AM-58 | L21, L24 | When only expected-to-fix tests fail, the runner is started again without them until everything else passes; otherwise the check fails. `RESULT.json` then lists the runner once per start, and its `exitCode` stays non-zero although the stored verdict is `PASS` | A runner that stops at its first failure would hide every later failure behind an allowed one | T16, T22, T23 |
| AM-59 | L24 | Integration after an expected test once passed there: only its failure blocks. A missing or skipped one is caught at the evaluation. If the fingerprint matches only at the second look of `verdict` and no full evaluation check is stored, the result is `NEEDS_WORK` | L24 names the evaluation for missing tests. The refusal was skipped in that case, and the result was `PASS` | T16 |
| AM-60 | L21 | `footprint.json` allows what the plan gives its tasks and what Kata's own non-merge commits on the integration branch changed. A file outside is reported and does not fail the check. A mutation spec may list its test ids under `tests`; results registered by Claude Code have `profile: null`, and its mutation results `commit: null` | The design named the file but not its rule | T16, T23 |
| AM-61 | L15, L24 | Before the freeze commit, `choice accept-inputs` for a changed plan or `kata.config` sets `startingCheck.done` to false, so `start-checks` runs again | A plan that was edited after the checks counted as checked, for example one that names an undeclared runner | T12, T26 |
| AM-62 | L24, L32 | `start-checks` is refused after the freeze commit, and while a question of scope `run` is open. With `required`, a scan that ran and did not end with 0 is asked about too; exit 126, 127 and a timeout count as not done. If one failure names no test, only stop is offered, also when other tests failed by name | Kata cannot tell a finding from a scanner that the sandbox stops. A skip would leave the unnamed failure | T26, T22 |
| AM-63 | L17, L24 | After the first freeze, a `freeze` commit may add documents, but its plan must equal the one of `plan.commit`. Only a `contract` commit changes the plan, and only the hash of its contract. Any other plan needs a new run | `start-checks` cannot run again after the freeze (AM-62), so a plan that was edited and accepted would have got in unchecked | T19, T17 |
| AM-64 | L16 step 8, L12 | The commit is made with `git commit-tree` from the tested tree id, examined, and only then does `git update-ref <new> <old>` move the branch. This replaces `git commit --cleanup=verbatim`. `commit.gpgSign` is honoured unless the operator chose unsigned commits | What was tested is what is committed, and a refusal never has to take a commit back | T19 |
| AM-65 | L16, L15, L17 | Unattended, only a refusal that needs an answer parks the task; after the others it is `unverified` again. An edit in `<main>` stops one commit and is then accepted. A freeze takes package seeds only as new files of a new project, and `AGENTS.md` only if the start commit lacks it. The skipped-hook choice lists its commits under `commits` | The design left these open | T19, T23 |
| AM-66 | L19, L32 | A `begin` that fails takes back all it made, also its integration branch, and only while that branch is still at the start commit. When it cannot, the run stays open for `close` or `close-old`. If `begin` was killed before the integration worktree existed, only the operations of L12's list work | Nobody has worked there yet. L19's rule that no branch is deleted protects work, and there is none | T20 |
| AM-67 | L32, L6 | An answer given with `--accept` that is the question's own "stop" option refuses `begin` (`operator-stopped`). `--repo` that names another checkout than the run's is refused (`other-checkout`). `status` answers a session of the other host too. A call that names no run of the project, and one that ends with exit 6 before Kata is loaded, has no log line | The words of an answer were not read at all, so "stop" started the run. Without a run there is no log | T20, T22 |
| AM-68 | L5, L6, L8, L17, L32; replaces the last part of AM-62 and AM-63 | The next sprint of a series runs in the same run. After a sprint whose last evaluation is `PASS` (attended also `UNVERIFIED`), whose tasks are all merged and checked and which was followed only by `freeze` and `closeout` commits, `start-checks --plan` checks the next plan. It is read from the integration worktree. The next `freeze` commit that holds it makes it the current plan; until then the old one holds. New record fields: `nextPlan` (`path`, `sha256`, `done`) and `earlierPlans`. A task id is used once in a run (`task-used`). Work of earlier sprints keeps its own plan. Tests and scan do not run again at that start; the commit hooks are tested again with the new plan | AM-62 and AM-63 let in only one plan for each run, so L6's series could not go on | T17, T19, T24, T26 |
| AM-69 | L24, L5 | The overall result of `verdict` is kept in the evaluator's fingerprint, `<run>/fingerprints/<n>.json`, field `verdict`. Skips after the start (`fix-limit`, `sandbox-refused`) exist only when Codex conducts, because `record-check` stores no test names | A new sprint and the report need the result. A later skip needs a test that failed by name | T16, T22, T23 |
| AM-70 | 2.4, L23, L17 | In the conductor's text: a debug run finds its deviations before the freeze and has one task for each; a reroll from a checkpoint starts with `git merge <anchor>` in the new worktree; superseding decisions go into `.planning/DECISIONS.md` with a further freeze commit; workers are stopped before a contract commit; the telemetry row is asked about before it is appended. The operator's last decisions come after `sweep` and before `close` and stay in the run record. An open run makes readiness report BLOCK, and the caller goes on through the resume flow | The rows of section 2.4 did not say how these older steps work with `krun` | T22, T23, T24 |
| AM-71 | L3, L9, L15 | After the last task the step of `status` and `resume` follows the last overall result: evaluate, repair (`NEEDS_WORK`), ask the operator (`UNVERIFIED`) or close out (`PASS`). A result counts until work comes after it. If `close` was interrupted at the integration worktree, the step is `krun close`. In an unattended run the question about an edited main checkout names no `accept-main-change`, because the run has already gone on from the present state | The end-to-end tests followed the texts word for word and got stuck, repeated a finished evaluation or were told to begin a passed run again | T17, T19, T25 |
| AM-72 | L17, L18, L24 | A task that a contract commit started again counts as built again until its new work is merged. It may start, be retried and be merged while the integration check is `failed`, and for it a dependency whose check failed counts as merged. A dependency that is not merged still waits | The old work stays merged, so the check fails until every such task is there; the rebuilt tasks could then neither start nor be merged | T11, T17 |
| AM-73 | L6, L15 | The plan of the first sprint in `<main>` is no change as long as it equals the saved copy, also after the next plan has taken its place. `nextPlan` is dropped when a repair starts, when work is merged and when a contract commit changes the plan; `start-checks` checks that plan again after the next evaluation | It was reported as `main-changed`; new work made a checked next plan stale | T12, T17, T26 |
| AM-74 | L21 | For a worker of Claude Code `record-check --level task` compares the commit of the result with the worktree (`other-commit`). Where Kata cannot compare it, the note says so. On Codex a merge removes `.kata/mutation.json` in the integration worktree | A result or proof of older code counted for later code | T16, T11 |
| AM-75 | L17, L24 | A plan that the starting commit already holds, unchanged, is frozen by `start-checks`; no freeze commit is needed for it. Other documents can still follow in one | Nothing had changed, so the commit was refused and the run could not go on | T26, T19 |
| AM-76 | L30 | The settings file of Kata's installed copy lies in `<install-root>/`, not in the copy. A Codex install takes over the project folder, the vault and the ledger from the checkout's settings if it has none. The commit in the copy's record stands for its version | The skills write settings during a run, and the copy then counted as altered, so every later call ended with exit 6 | T15, T18 |
| AM-77 | L16, L23 | Ignored files that the check itself leaves do not stop a task commit; a note names them. A file or link that became a folder can be listed. A program that a finished command left running is stopped, and the exit code of the command counts | Tools such as coverage and incremental compilers leave such files each time, so the task could never be committed. A program that held the output open made a passed test a timeout | T19, T1 |
| AM-78 | L26, L34 | A push block that Kata made for any run does not count as a changed hook | Runs of Claude Code can overlap, and the other run's block stopped every commit | T13 |
| AM-79 | L12, L15, L25 | Files that are marked "assume unchanged" or "skip worktree" in `<main>` are compared, copied and watched too. A sparse checkout is refused (`sparse-checkout`). When `GIT_*` variables give commits another name, address or signature than Kata's calls would, `preflight` says so and `begin` refuses (`git-variables`) if Kata makes the commits. Files that Git would store differently because of their attributes are named by `start-checks` (`not-normalized`) | Edits were missing in the copy, files that were left out counted as deleted, commits would have come out under another name, and every commit would have been refused for a wrong reason | T12, T20, T26 |
| AM-80 | L17 | A private path of one part, such as a home folder `/app`, counts only as a whole path. Longer paths and session ids count wherever they stand | `src/app/page.tsx` was refused in a container | T19 |
| AM-81 | L24, L6 | `verdict` is `NEEDS_WORK` while a planned task is not merged and checked, and names it. `close` without `--incomplete` names such tasks in a note | The evaluator alone had to notice a task that was never built | T16, T17 |
| AM-82 | L27 | The skip for one commit exists also for a `freeze`, `contract` or `closeout` commit: `commit:<kind>#<n>`, where `<n>` is its place on the integration branch. The question names the scope | L27 promises it for every commit; only task commits had it | T13, T6, T19 |
| AM-83 | 2.4, L19, L21, L23, L24, AM-68 | On Claude Code the evaluator runs the evaluation check, into `.kata/reports/evaluation/`, and the conductor registers it; on Codex the conductor runs it before the evaluator starts. On Codex there is no `concurrency.json`. A proof whose test fails before the line is removed gets its own reason. The copies of a check lie in `.kata/copies` of the worktree that is checked, as L23 says, not L19. AM-68 replaces the first sentence of AM-62, not its last one | The texts named two owners and two places; a wrong path in `test_cmd` looked like a weak test; two references in this document were wrong | T16, T22, T24 |
| AM-84 | L41, L42 | Aliases are read from every tsconfig that can apply to a file: the nearest one, the projects that it references, `tsconfig.*.json` beside or above it, and what they extend, also from an installed package. Where several apply and disagree, each answer counts. A configuration that is named but missing is listed in `unparsedFiles`. An import that it may define, and that is neither a declared package nor part of Node.js, is listed in `unresolvedImports`, and the two import checks raise on it. An incremental map is the same as a full one | With aliases in `tsconfig.app.json`, the usual layout of Vite, both checks passed what they have to refuse. A file that was added later got no edges | T2, T10 |
| AM-85 | L19 | The worktree of a stopped attempt that holds no commit and no other file goes with the sweep or `--also-remove-finished`, once a later attempt of the task is merged and checked. With any work in it, it is kept as before | In a live run a worker whose session had ended left an empty worktree that no later sweep would have removed | T11 |
| AM-86 | L23, L29 | A check puts the program folder of the approved or the project's environment first on `PATH`, when that environment has a Python. Kata's own programs are still looked up without it | The Codex app does not activate an environment. `python -m pytest` was not found there, and in an activated terminal it would have used the project's environment instead of a newly approved one | T1 |
| AM-87 | L4, BC-14 | On Claude Code the session-start hook prints nothing in a project without `.kata`, `kata.config` or a handoff. The text shown before hooks are installed says that the Git guard acts in every repository | After a compaction the hook told sessions in unrelated projects to rebuild Kata's context, and the text said that no hook acts there | T5, T18 |
| AM-88 | L17, BC-14 | On Claude Code both hooks also look above the session's folder, up to the top of the same checkout: the session-start hook for the handoff, the pre-compaction hook for the board and the handoff. A file found above is named by its path. In the top folder the output is as before | A session's folder follows its shell. After a compaction in the subfolder `tools` the hook said that the repository has no handoff, although it has one, and the board would not have been saved. `master` has the same defect | T5 |
| AM-89 | L22, L23 | `codex sandbox` and its proof start with Kata's own `PATH`, without the project's folders. A shell inside the sandbox sets the `PATH` of the check. On Windows nothing changes | `codex` can look for its sandbox helper on `PATH`, and the helper runs outside the sandbox. AM-86 put the project's environment first, and a worker can write there | T3, T16 |
| AM-90 | L28 | On Windows the Python behind an environment is looked for in the `home` folder of its `pyvenv.cfg` first, then in `executable` | There `venv` writes the Python that ran it as `executable`. That can be the starter program of another environment. Seen in the first run of CI on Windows | T8 |
| AM-91 | L31 | The folders of `--program-dir` are searched before the inherited `PATH`, not after it | On Windows an older `codex` can be on `PATH` while the app brings a newer one. The folder that the operator named had no effect then. Found while a run on Windows was prepared | T1 |
| AM-92 | L8 | The hash of a plan is taken with `\r\n` read as `\n`, and a byte order mark before the front matter is skipped | With `core.autocrlf` the file in the checkout has other line ends than the one in Git, so on Windows a plan could never be frozen. Found by review before the first run on Windows, like AM-93 to AM-103 | T6 |
| AM-93 | L22 | On Windows a command written as text reaches `cmd.exe` through Kata's Python, and further arguments are quoted as `cmd.exe` expects | `cmd.exe` does not understand the quotes of an argument list, so a command with quotes failed | T1, T16 |
| AM-94 | L23, L29 | On Windows `$KATA_CHECK_PYTHON` in a proof's `test_cmd` becomes `%KATA_CHECK_PYTHON%` | One text for all systems. Before, the form with `$` was only for macOS and Linux | T4 |
| AM-95 | L31 | `begin` refuses when a folder of `--program-dir` is gone (`program-folder-missing`, exit 6) | An update of the Codex app moves its folder on Windows. Another, older `codex` would then be used without a word | T20 |
| AM-96 | L33 | On Windows a rename that is refused is tried again for about two seconds | A virus scanner or a reader holds a file for a moment. One such moment would end an operation | T1 |
| AM-97 | L33 | On Windows Kata does not close the pipes of a program that a finished command left behind | A thread reads them there, and closing waits for it without end | T1 |
| AM-98 | L19 | On Windows a deletion is tried again for about two seconds and a read-only file is made writable first. A throwaway worktree whose removal had begun is removed by the next check instead of refused | One file in use stopped every later check until `sweep`. The next check does only what `sweep` would do | T11 |
| AM-99 | L19, L22 | On Windows a new worktree gets an empty `.pytest_cache`, which Git ignores, and pytest gets a temporary folder `kata-checks` of its own | The sandbox runs as another user, and pytest makes these folders for its own user alone. Kata could then not look into the worktree or delete it. Covers a pytest whose top folder is that of the project | T11, T7 |
| AM-100 | L22 | On Windows Kata looks up the plain name of a check's program on the `PATH` of the check | Windows would look on the `PATH` of the program that starts it, and find another Python | T7, T1 |
| AM-101 | L22 | On Windows `codex` does not get `CODEX_WINDOWS_REGISTERED_CORE` | With it the helper of the sandbox starts from the app's own folder, which fails with some versions of the app. It does not change the profile, and the proof still decides | T7 |
| AM-102 | L22 | On Windows a proof that could not start is tried again up to three times. One that let a connection out is never repeated, and the refusal names the setting that Codex needs | Codex gives its sandbox user access to new folders in the background. Its `unelevated` sandbox does not block connections; `mxc` and `elevated` do | T7 |
| AM-103 | L12, L17 | On Windows `--file` and `--from-main` accept `\`, and Git works with paths over 260 characters | A file named the Windows way was refused as one that the task does not own | T1, T19 |
| AM-104 | L22, L35, L26, L21 | Checks, scans and hooks run with the sandbox setting of the operator's Codex session. Kata's own network rule, its `local-only` and `strict` profiles and the refusal without a proof are gone. A weak or missing sandbox is said; `preflight.sandbox_required` makes it a refusal | Operator, 2026-12-28 (D41): the environment decides, on every platform alike. On Claude Code and Kiro Kata never had such a rule | T7, T16, T13, T14, T20 |
| AM-105 | L22, L35, L26 | The rights of a check come from every rule for files in the session's record, not from Codex's word for the mode. What cannot be passed on or tried counts as not shown. The proof also tries closed places, and the question about a failed hook says what is known about its sandbox | Second review of AM-104: a session that may write only in a part of the project, that was started in a subfolder, or whose project has brackets in its name gave its checks more than it had, and the result was stored as shown | T7, T16, T13 |
| AM-106 | L30 | Found by the first real run on Claude Code. The load guard finds the skills through Claude Code's links, because the installed copy for Claude Code holds none. The skills say how the installed copy's other tools are started, how a Python `.venv` is used from a worktree, which agent type can evaluate, how to read `withinFootprint`, where the plan's summary goes, and when the file of validation misses is committed. No test can reach the real folder of installed copies any more. |
| AM-107 | L22, L23, L29 | What Kata sets in the environment of a check or hook is named in the call of `codex sandbox`. Found by the first real run on Windows: Codex was set to `inherit = "core"`, which dropped `PYTHONPATH`, so `start-checks` stopped at `import-origins`. It was the same on macOS, and `UV_OFFLINE` was dropped too. |
| AM-108 | L18, L19, L17 | Two silent gaps are said or closed. **Cleanup:** files of Kata below `.kata/` no longer keep a finished worktree where Git does not ignore them; they are saved in the record first, as before. A freeze commit says when the line for `.kata` is only in the main checkout. **Red team:** after `PASS` or `UNVERIFIED`, `verdict` names it as the next step, and `sweep` and `close` say when none has looked at the final result. It stays a judgment of the conductor, so nothing is refused. Found by a real run whose terminal window was closed twice: ten finished worktrees stayed, and one run ended without a red team and without a word about it. |
| AM-109 | L7, L10, L17 | The texts now say what `krun` and the tools do: the authors of design and plan are started with the agent tool of the host and write one draft; the board lies in `<main>/.kata` and `concurrency.json` in the integration worktree; the closeout commit comes before the sweep; no manifest without external dependencies, and the conductor records the approval of one; the red team answers SHIP or HOLD; `kata-diagnose` defaults to `full` and only diagnoses when it is started for a verdict; a subagent never answers for the operator. A locked absolute states its scope before the freeze, and the evaluator holds the build to that wording; only a recorded decision of the operator authorizes a deviation. The first real run on Claude Code followed wrong or contradictory texts and needed six repairs, all but one because of one locked absolute without a scope. |
| AM-110 | L4, L21, L24, section 4 | Evidence says what it proves. `concurrency.json` pairs each `CLAIM` with its own `DONE` and names those without one. `verdict --report F` keeps what the evaluator wrote as `<run>/fingerprints/<n>.md`. A mutation record names its file, line, test command and commit; a mutant with a syntax error is no proof, and where a Python file would not parse without the line, `pass` or `if False:` takes its place. `preflight` names the limits of Codex only for Codex, and `begin --codex-builds` names them on Claude Code. `status` says `not recorded` about the hooks of a Claude run. `run_preflight` works in the project's root, and `classify_task` takes `root`. Before, repairs looked like parallel work, the evaluator's words were lost, a proof could not be tied to a commit, and a syntax error counted as proof. So a mutation result that Claude Code registers has a `commit` when every record was made there without other changes; AM-60 said that it never has one. `fold_board` shows a repair that was still running as in flight. |
| AM-111 | L47 | The question about an active `/goal` is asked on Claude Code too, and the answer can be recorded there with `--goal-paused`; `begin` still demands it only on Codex, where it also covers persistent mode. Before, only Codex asked, although D9 holds for every chat. Claude Code has had `/goal` with a judge of its own that starts the next turn, so it can restart work past a stop as well. |
| AM-112 | L32 | `preflight` names `INTENT.md` and `kata.config` when they do not exist yet, because `begin` copies them. A real run began too early, noticed it, closed the empty run and began again. |
| AM-113 | L17 | A refused freeze commit names every wrong file at once and says where the documents belong; every text that writes one of them into the main tree names the place too. A real run needed four attempts, because it had put design, plan and decisions into the top folder and heard only that they do not belong there. |
| AM-114 | L17, L23, L43 | Found by the first real debug run. The before/after comparison kept no test whose name holds a value such as `[07:60]` or `[two words]`, so a change of it was never compared; now it does. Debug findings whose repairs touch one file share a task, and the plan rules no longer say that two tasks may own a file one after another: `krun` refuses that, and the run had split a module only to satisfy it. |
| AM-115 | L19, L20, L23, L32 | Kata filled a drive. Finished worktrees go right after the integration check that finishes them, so `--also-remove-finished` is gone; up to 10 MB of unknown ignored files are saved in the record instead of keeping the worktree; build folders of Cargo, Maven, .NET, Gradle and Godot are rebuildable, except what somebody else put there; proofs reuse one copy per worker; Kata refuses with `disk-low` before a drive is full; a closed run keeps its logs in one archive; `krun reclaim` lists old worktrees and removes those that are clean, on a remote and not in use. The decisions are in `.planning/specs/bounded-disk/DESIGN.md`. |
| AM-116 | L30, L31, L37 | One command installs. An existing `~/.kata-home` is brought to `KATA_REF` before anything is installed from it, by the commit that the origin just answered (`FETCH_HEAD`), and the install stops where that would drop or mix in the user's own changes; `KATA_HOME` and `KATA_SRC` are used as they are. Without `--platform` the scripts pass `all`: Claude Code and Codex, whichever is there, each with its own result. The scripts run `uv sync` for that home, with a Python from 3.12 to 3.14, because the locked `tree-sitter` has no build for a newer one. The updaters use the same default. Without `--program-dir` the engine records the folder of the Codex app when `codex` is not found, and in place of a recorded folder of that app that is gone or older, whatever is on `PATH`, and says so (AM-91, AM-95). Any other recorded folder that is gone stays, so that `krun` still refuses. Before, the one-line install put an old version back without a word, a new install for Codex needed two more commands, and each app update on Windows a path typed by hand. |
| AM-117 | L24, L32, L35 | `.planning/specs/continuous-runs/DESIGN.md`: `full-access` is a third way to approve, only for settings and limits that Kata read from Codex, with paths and a budget. One question (`begin --ask-once`, code `launch`) replaces the run-start questions, and its answer counts for what was shown. `preflight` judges the session for every way. The permission is looked at again before new work. `--work documents` runs no project test. |
| AM-38 | Front text, sections 6 and 13 | Stale text corrected | Consistency | C-m7 |
