---
spec: codex-host-parity
status: frozen
opened: 2026-12-26
frozen: 2026-12-27
tier: advanced
---

# GRILL LEDGER — Codex host parity

Evidence: [`EVIDENCE.md`](./EVIDENCE.md). Frozen 2026-12-27 with the operator's OK. **LOCKED** entries carry an operator ruling.
**resolved** entries were settled by the agent from evidence and the operator's confirmed criteria; the operator has
not ruled on them individually and may veto any. The build follows `DESIGN.md` and `PLAN.md`, compiled from this file.

## Operator rulings already given

### D1 — Base and scope  ·  LOCKED
- **Question:** which code does the run build on, and what must it cover?
- **Provenance:** operator direction, 2026-12-26.
- **Decision:** build on the latest public master (`b09dd90`). Cover Codex CLI and in-app Codex, each verified
  separately, with Claude Code as the benchmark. Unmerged work is evidence and is preserved, not merged.
- **Rationale:** the operator chose the public version over the unreviewed trust-model branch.
- **Edges/scenarios:** if master moves, re-verify the base before the PR. Changes near the trust-model dispatch
  code stay small and separable, so either can land first.

### D2 — Vault  ·  LOCKED
- **Question:** where do this run's lessons go?
- **Provenance:** operator direction, 2026-12-26.
- **Decision:** no live vault. Lessons are collected in the handoff for later synthesis.
- **Rationale:** the operator's vault is not reachable from this host.
- **Edges/scenarios:** never substitute, create or download another vault; vault access never blocks the run.

### D3 — Publication  ·  LOCKED
- **Question:** when may anything leave this machine?
- **Provenance:** operator direction, 2026-12-26.
- **Decision:** a pull request only after complete, reviewed work, attributed to the repository's existing author.
- **Closeout choices:** push, PR and merge use ordinary Git with their own explicit approval, after the push block is
  removed. The Kata command has none of them.
- **Rationale:** the operator set the review gate; master also accepts changes only through a pull request.
- **Edges/scenarios:** incomplete or failing work stays local.

## Open branches, in dependency order

### D4 — Codex may conduct, with no proof gate  ·  LOCKED
- **Question:** lift the rule that only Claude Code conducts (LD11)?
- **Provenance:** `kata-orchestrate`; `HOST_ONLY_ROLES`; P3, P4; operator rulings, 2026-12-26.
- **Options considered:** allow, design from probes, and test through real use (chosen) · enable each surface only after
  a passed run (chosen first, then withdrawn by the operator) · workers only.
- **Decision:** Codex may conduct on the CLI and in the app. Kata does not require a qualifying run and does not stop
  because a surface is unproven. The design is made as accurate as possible with probes, some of which the operator
  pastes into Codex. The real test is using it on KataHarness.
- **Rationale:** operator: "We dont need to prove or stop." This supersedes LD11 for Codex and the first D4 ruling.
- **Edges/scenarios:** the other safety stops are unchanged: failed checks, approvals, ownership and evaluation. The PR
  states which behaviours were observed on each surface and which were not. LD11 wording is updated in orchestrate,
  initiate and `kata_roles.py`.
  - The acceptance criteria are unchanged and judge this run, not a user's run. The evaluator uses the operator's probe
    results and this run's own tests. Anything not observed on a surface is reported as unverified, never as passed,
    and the operator then decides on the PR. An unverified surface goes to the operator, never into the fix loop.

### D5 — Conductor commits through one Kata command  ·  LOCKED
- **Question:** the sandbox blocks commits for workers and conductor alike. What is the commit path?
- **Provenance:** P5, P6, P11 to P16, P30, P35; reviews 1 to 5; operator ruling, 2026-12-26.
- **Options considered:** one Kata commit command (chosen) · pre-approve ordinary git commits (broader, needs a saved
  settings change, unproven) · always ask (cannot finish unattended).
- **Decision:** on Codex only the conductor commits, through one Kata command that commits named, verified files on run
  branches and never pushes. At run start the operator picks automatic approval (Codex's reviewer) or on-the-spot
  approval. "Codex CLI" means both interactive and `exec`.
- **Rationale:** it reaches closeout unattended with the smallest exception to the sandbox.
- **Edges/scenarios:**
  - **Approval mode:** Kata reads the active mode from the session record and states it. If it differs from the choice,
    Kata names the setting to change and waits. If it cannot be read, it is recorded as "operator-stated, not verified".
    Kata also reads the sandbox mode (P60). If the session is not in the workspace sandbox, for example with
    Full Access, Kata names the protections that are off and asks whether to continue or switch. It never calls such a
    run protected.
    One temporary ref is made and deleted at run start to prove that approval works before building starts.
  - **Unattended** is the operator's stated choice at run start, never inferred. It requires automatic approval; with
    on-the-spot approval Kata says the run will wait and does not call it unattended.
  - **Completeness:** before a commit, code lists every changed, staged, deleted and untracked file that Git does not
    ignore, always with `status.showUntrackedFiles=all`. It refuses if one is outside the owned set or missing from the
    commit list. Links Kata made for packages (D34) and Kata's
    own generated files (D20) are the only exemptions. Ignored files inside the owned set are listed too, and the commit is refused until each is either added or declared as build output in the plan. If a generated file
    was not declared, the worker removes it; if it is unsure, the task is parked with the file names. `node_modules`,
    virtual environments, `__pycache__`, tool caches and Kata's own `.kata` files never need declaring.
  - **Renames that change only letter case:** on macOS and Windows Git may not see them. Kata compares the names on disk
    with Git's list, commits the rename correctly, and refuses if a listed file staged nothing.
  - **Content:** files are hashed before and after their check. If the check changed them, it runs again. The commit is
    refused if they changed since.
  - **Refusals:** a default or protected branch, an empty file list, or project hooks that changed during the run. If the plan itself edits a
    hook, Kata says so before building and uses the starting version of that hook for the whole run.
  - **Approval refused:** unattended, the work stays in its worktree, its dependents wait, other work finishes, and
    closeout reports it as uncommitted. When nothing else can proceed, Kata writes a
    closeout report marked incomplete and cleans up merged work. It keeps the lock, the integration worktree and the
    parked work, so the run can be resumed. Attended, Kata asks once in plain text. It never tries another route.
  - **Crash between check and commit:** check again, then commit.
  - Push, merge to the default branch and publication are never covered (D3).
  - Worker checkpoint commits are off on Codex, and Kata says so. Claude Code's worker commits are unchanged.

### D6 — Evaluator independence on Codex  ·  resolved
- **Question:** native workers inherit write access. How is an evaluator kept honest?
- **Provenance:** P7, P19, P21, P28; criterion 6 accepts prevention or detection.
- **Options considered:** fresh native evaluator plus a before-and-after comparison (chosen) · nested read-only process
  (failed) · a read-only worker role (it still wrote a file).
- **Decision:** a fresh evaluator with no inherited conversation, which did not build the work. Kata compares fingerprints
  before and after. Any difference in the integration worktree or evidence voids the
  verdict. Every no-write role is checked.
- **Rationale:** both ways of preventing changes failed in tests, and detection worked on both surfaces.
- **Edges/scenarios:**
  - The fingerprint covers each checkout's commit, index, tracked files and untracked files that Git does not ignore. It
    includes the integration worktree, the operator's main checkout, gate evidence, `INTENT.md`,
    `kata.config`, the plan and dependency lockfiles. If it cannot be taken, the gate fails. Kata commits its own
    notes, such as `DEFERRED.md`, before an evaluation starts.
  - The "before" fingerprint and a copy of the evidence are kept in the protected run record.
  - On a mismatch Kata saves the difference, restores the integration worktree from its commit and the evidence from the
    protected copy, confirms both match the original "before" value, and evaluates again once. A second mismatch stops
    the run. A change to `INTENT.md`, `kata.config` or the plan voids the verdict wherever the file is,
    and there is no automatic retry: Kata shows the difference, and the operator restores or accepts it. Unattended, the
    run waits. Evaluators always read the copy taken at the start of the run. Any other change in the main checkout is reported, never reverted, and does not void the verdict or stop the run,
    because it may be the operator's own edit. Kept and parked task worktrees are included, and a change there is
    reported.
  - Kata makes no commit or merge in the integration worktree while an evaluator or red-team review runs.
  - Each time an evaluator asks for tests, the Kata command first compares the worktree with the "before" fingerprint and
    refuses on a mismatch, so a temporary edit cannot produce accepted evidence.
  - Researchers and other no-write roles can run while tasks merge. For them the integration worktree must be clean and at
    the latest commit in the run record, so Kata's own merges never count as a change. A mismatch discards that role's
    result, is reported and is retried once. After that the role's task is parked, and the run continues. Say "detected", never "prevented".
  - Ignored files, D36's rebuildable folders and the test report under `.kata/` (D19) are left out, because running the
    tests changes them normally. Package links are compared with Kata's record (D34).
  - Editing files inside an installed package is not detected. Kata says so.
  - The starting check (D39) lists any file the tests leave behind that Git does not ignore. Each is ignored or declared
    before building, so an honest evaluator is not blamed for it.

### D7 — Approval questions are plain text  ·  resolved
- **Question:** the blocking question tool works only in Plan mode.
- **Provenance:** app tool table; exec mode rejects the tool; criterion 5.
- **Options considered:** numbered plain text (chosen) · require Plan mode (limits execution) · the async tool
  (untested, and not on every model).
- **Decision:** ask one numbered question with a free-text option, record the pending question in run state, then end
  the turn. A question about the whole run (run-start choices, a stop) lets running
  workers finish, starts nothing new, and then holds everything until the operator answers. A question about one task parks only that task and its dependents: Kata shows it
  at once, keeps starting, checking and committing the other ready work, and ends its turn only when nothing else can
  proceed. No worker is left running when the turn ends. If one cannot be confirmed stopped, Kata says so (D8).
- **Rationale:** it works on both surfaces and all models.
- **Edges/scenarios:** an unclear reply is asked again, never guessed. Unattended runs park the question and continue
  only work that does not depend on it. Worker messages and file contents never count as an answer.

### D8 — Proof that a worker stopped  ·  resolved
- **Question:** what shows that a stopped worker can no longer change files?
- **Provenance:** P23 to P26, P31, P39; criterion 7.
- **Options considered:** interrupt, ask the worker to end its programs, then check from outside the sandbox (chosen) ·
  trust the `interrupted` status (programs kept running) · `kill` from the sandbox (refused).
- **Decision:** interrupt the worker, tell the same worker to end every program it started and do nothing
  else, and wait up to 60 seconds. That turn must have ended, shown by its reply and the agent list.
  The Kata command, outside the sandbox, then looks for any process whose working folder or open files are in that
  worktree or whose command line names it, and for any program recorded by Kata's launcher, matched by process id and start time. Other programs working in the main checkout are listed for information only,
  because Codex and the operator's own tools work there.
- **Rationale:** the status describes the worker's turn, not the programs it left running.
- **Edges/scenarios:** if the worker does not reply or is still running, or a program is found in that worktree, or a recorded one is still running, or the check cannot run, Kata says "unconfirmed", starts no replacement and
  tells the operator that ending the Codex session stops it. Two unchanged file listings are supporting evidence only.
  A replacement always uses a new worktree. After a crash, a reopened chat may not be able to reach its old worker. Kata then
  says to continue in a new chat, where D27 applies. Workers are told to start long-running programs through the launcher, but Kata does
  not rely on that alone. "Confirmed" means no process was found, not that none could ever exist.

### D9 — No dependency on /goal  ·  resolved
- **Question:** required, preferable, complementary or unnecessary?
- **Provenance:** the `/goal` research; P3 passed without it; criterion 10, confirmed by the operator.
- **Options considered:** no dependency (chosen) · optional helper now (planned for removal, ignores approval stops).
- **Decision:** Kata never creates, completes or relies on a goal. Its plan and evaluator are the only authority.
- **Rationale:** a self-judged goal conflicts with Kata's independent evaluation.
- **Edges/scenarios:** if the operator already has an active goal in the chat, Kata asks them to pause it before the
  run starts, because it could restart work past an approval stop.
- **Added after review 1:** no tool to read an active goal has been confirmed, so Kata asks at run start. An unattended run does not start until that is answered.

### D10 — Hooks help, recovery does not rely on them  ·  resolved
- **Question:** untrusted hooks can silently do nothing, and the compaction output is incompatible.
- **Provenance:** P9; the PreCompact schema; open app issues; criterion 4.
- **Options considered:** opt-in hooks plus recovery from saved state (chosen) · require hooks (unproven in the app).
- **Decision:** offer Codex hooks as an opt-in install with Codex-valid output. Recovery reads committed work and run
  state at the start of every session and after compaction, whether or not a hook fired.
- **Rationale:** a feature that can fail silently cannot carry a guarantee.
- **Edges/scenarios:** Kata reports hooks as active only after seeing one fire in this run. Run state and git
  disagreeing: git wins. No readable state: stop and report, never restart finished work.
- **Added after review 1:** recovery is defined in D27.

### D11 — Complete, checkable install  ·  resolved
- **Question:** default location, shared folders, and altered or stale copies.
- **Provenance:** confirmed defects 2, 3 and 4; the importer finding; criterion 8.
- **Options considered:** fix the default and add a check (chosen) · documentation only (leaves false success).
- **Decision:** with no folder given, install to `~/.agents/skills`. Include the shared folders. Fail if nothing was
  linked. Add a check comparing every installed skill file with the source, run after install and at run start.
- **Rationale:** the reported failure was an altered copy that nothing noticed.
- **Edges/scenarios:** an unmanaged or altered copy is reported and never overwritten without the operator's OK. A
  mismatch at run start stops the run. Operator overlays that Kata itself manages are not mismatches. On Windows,
  copies are compared by content with line endings normalised.
- **Added after review 1:** the check runs before linking and lists altered or foreign entries, so `_link_or_copy`, which is frozen, does not change. It replaces an altered Kata copy only after the operator agrees.
- **Added after reviews 2 and 3:** both this check and D24 compare with the commit and file hashes recorded at install, never with the live checkout. On Codex the host folder links to D24's versioned copy, never to the live checkout, so editing Kata's own source or pulling changes does not disable the installation. New skill text takes effect after a reinstall, and Kata says when the checkout is newer. Claude Code keeps its live skill links, so the run-start check that stops on altered skills applies to Codex only. Claude Code does gain D24's versioned command. If that command is missing or too old, worktree creation stops with the exact reinstall instruction.

### D12 — One Codex bindings file  ·  resolved
- **Question:** 16 files name `AskUserQuestion`, and the conductor names Claude's worker tool.
- **Provenance:** repository search.
- **Options considered:** one bindings file (chosen) · a Codex copy of every skill (guaranteed drift).
- **Decision:** `adapters/codex/` holds one file mapping each Kata action to its Codex tool. The conductor and
  initiation skills load it before acting whenever the host is Codex.
- **Rationale:** the skills stay shared, and only the binding differs.
- **Edges/scenarios:** if a mapped tool is missing from the session, the step that needs it cannot run, and
  Kata names the tool.
- **Added after review 1:** on Codex, the bindings file and the installer name the skill that replaces each `/kata-*` command, because those commands are installed only for Claude Code. When Codex conducts, Kata offers only Codex workers
  in this version, and says so. Kata tools run through the tool environment's own Python, not `uv run` (P17, P18). The file check at run start confirms that the bindings file is installed and unaltered.

### D13 — Workers use the session's model  ·  resolved
- **Question:** the OpenAI ladder is empty.
- **Provenance:** `kata_models.py`; the separate agent-cadre work assumes it is empty.
- **Options considered:** inherit the session's model (chosen) · fill the ladder now (names change quickly, and it
  would decide something that belongs to the cadre work).
- **Decision:** every Codex role runs on the session's model, and Kata says so. The ladder is deferred.
- **Rationale:** this is today's documented behaviour, so nothing is silently downgraded.
- **Edges/scenarios:** with no model set, the option is left out of the command entirely.
- **Added after review 1:** a relative setting such as `anchor-1` is ignored for Codex roles, and Kata says so. An explicit role model is honoured only if it is a Codex model. A Claude model name is an error, never passed on.
- **Added after reviews 2 and 3:** names on Kata's Claude ladder are refused. Any other name is passed to Codex, which reports it if unknown.

### D14 — Full TypeScript support in this run  ·  LOCKED
- **Question:** mapping and ownership checks are Python-only on every host. How much is in scope?
- **Provenance:** confirmed defect 5; operator ruling, 2026-12-26.
- **Options considered:** full support now (chosen) · close the ownership gap only · leave it out.
- **Decision:** this run adds TypeScript and TSX mapping, contract checks, language-neutral file ownership, and
  TypeScript test results. It applies to Claude Code and Codex alike.
- **Rationale:** the operator chose the larger update so TypeScript projects are covered now.
- **Language of Kata itself:** operator, 2026-12-27: "I really would like kataharness to be mostly python though." Every
  tool this run adds is Python. TypeScript appears only as sample input in tests. Kata gains no Node.js requirement: Node is
  needed only by a project that already uses it.
- **Edges/scenarios:** defined in D17 to D19. The parser is a new dependency and needs the operator's approval
  before download.

### D15 — No new backlog numbers  ·  resolved
- **Question:** several proposed IDs clash with existing unpublished entries.
- **Provenance:** intake reconciliation; the operator's instruction not to renumber.
- **Decision:** use KH-CODEX-01 to 03 and assign no new BL numbers. BL-N28 stays with Kata Notify.
- **Rationale:** renumbering needs an operator decision and access to the unpublished backlog.
- **Edges/scenarios:** follow-ups found in this run are listed in the handoff without numbers.

### D16 — Codex version changes  ·  resolved
- **Question:** Codex changes quickly. Does Kata react to a new version?
- **Provenance:** opened by D4; narrowed by the operator's no-gate ruling.
- **Decision:** the run record notes the Codex version. A version change neither warns nor stops.
- **Rationale:** with no stored proof there is nothing to invalidate, and the version helps diagnosis later.
- **Edges/scenarios:** if a tool that a step needs is missing, that step cannot run: Kata names the tool and reports it.

### D17 — What TypeScript mapping covers  ·  resolved
- **Question:** which files, symbols and imports count?
- **Provenance:** opened by D14; `graph_gen.py`; `protocol/graph.md` (`def`, `ref`, best-effort `import`).
- **Options considered:** TypeScript family only (chosen) · JavaScript as well (a second parser and a wider scope).
- **Decision:** map `.ts`, `.tsx`, `.mts` and `.cts`. Symbols: functions, classes, methods, interfaces, type aliases,
  enums, and exported constants holding a function or component. Imports: relative paths, index files, re-exports,
  and `tsconfig.json` path aliases. Python output stays byte-identical.
- **Rationale:** these are the symbols and links that planning and ownership depend on.
- **Edges/scenarios:** `.d.ts` files are mapped but ranked as declarations. A package import outside the repo makes no
  edge. An alias that cannot be resolved is listed as unresolved, never guessed. A file that fails to parse is
  listed, not skipped. JavaScript and other source files are counted as unmapped, and the readiness check warns.
  Mixed Python and TypeScript repositories produce one graph.
- **Added after review 1:** add an `enum` symbol kind. Unresolved, unparsed and unmapped files get optional fields written only when non-empty. `.kata` is skipped by the graph and stub scans.
- **Added after reviews 2 and 3:** an import written `./x.js` resolves to `x.ts` or `x.tsx`, and `.mjs` to `.mts`, when the JavaScript file does not exist.

### D18 — TypeScript contract checks  ·  resolved
- **Question:** what is a TypeScript contract's surface, and what does ownership protect?
- **Provenance:** opened by D14; `contract_edges.py` refuses a non-Python contract; `contract_gate.py` expands only `*.py`.
- **Options considered:** exported declarations as the surface (chosen) · hash the whole file (every edit breaks it).
- **Decision:** the surface is the exported declarations and their types, without bodies or comments. Folder
  ownership expands to every file in the folder that git does not ignore, in any language.
- **Rationale:** it matches what the Python check already protects, without the silent gap.
- **Edges/scenarios:** default exports, overloads and re-exports count. An owned folder with no files is an error, not
  an empty pass. A contract mixing languages hashes each in a fixed order. Existing Python hashes do not change.
- **Added after review 1:** both contract import checks gain TypeScript versions. The stub marker is `// KATA-CONTRACT-STUB`. An exported function, arrow function or constant without a written type fails, naming it. A re-export hashes the resolved target if it is inside the contract, otherwise its text. The empty-folder rule applies before contract folders are excluded.
- **Added after reviews 2 and 3:** an unresolved import blocks the contract gate only when it points into a contract folder.
- **Test files:** the check that finds dependent tests also recognises `*.test.*`, `*.spec.*` and `__tests__/` for
  TypeScript, wherever they are.
- **Folder marker:** a TypeScript contract folder needs an `index.ts`, the counterpart of the required `__init__.py`.

### D19 — TypeScript test results  ·  resolved
- **Question:** how does the gate read results that are not from pytest?
- **Provenance:** opened by D14; `gate_emit.py` marks other output `parsedCounts: false`.
- **Options considered:** read the JSON reports Vitest and Jest already produce (chosen) · parse their console text
  (fragile) · exit code only (cannot show which tests regressed).
- **Decision:** accept a Vitest or Jest JSON report for counts and per-test results. Any other runner keeps today's
  behaviour: the exit code decides and counts are marked unknown.
- **Rationale:** both report formats are machine-readable and need no extra package in the target project.
- **Edges/scenarios:** a missing or malformed report fails the gate. Zero tests found is a failure. If the exit code
  and report disagree, the gate fails. Kata never installs a test runner in the target project.
- **Added after review 1:** the project declares its runner in `kata.config`. Kata has the runner write its report under the worktree's `.kata/`, which counts as Kata's own file, and deletes any older report before each run. In a mixed repository each runner is judged separately, then the counts are added. If a declared report is missing, the gate fails. With nothing declared, the exit code decides. Test ids are the relative file path plus the full test name, and `drift_gate` reads them. The mutation copy gets its packages the same way as a worktree (D34).
- **Added after reviews 2 and 3:** dependencies are defined in D34.

### D20 — The Kata command covers local run steps  ·  LOCKED
- **Question:** D5 covers commits, but a run also creates worktrees and branches, merges checked work and saves snapshots.
- **Provenance:** `kata-worktree`, `kata-orchestrate`, `kata_trail.py`; P5, P20, P37; reviews 2 to 5; operator ruling.
- **Options considered:** run branches only (chosen) · commits only (cannot finish unattended) · no worktrees on Codex.
- **Decision:** the one Kata command creates the run's worktrees and branches, merges checked work into the run's
  integration branch, aborts a failed merge, restores the integration worktree from its own commit, only after saving the difference and any untracked files (D6), saves recovery snapshots, runs an approved package install (D34),
  and removes finished worktrees. Worktrees go through it on every host, so the run record is complete everywhere.
- **Rationale:** operator ruling, 2026-12-26, on condition that cleanup is enforced (D21).
- **Edges/scenarios:**
  - It acts only on items this run recorded as created. It never pushes, touches the default branch, rewrites history or
    deletes unmerged work. Before every operation it proves it can write to Git, and changes nothing if it cannot.
  - Before any Git call on a worktree, the command scans it without Git and refuses if it finds another `.git` below the
    top folder, naming it, except submodules already in the base commit. It also refuses new submodule entries, and
    tells Git to ignore changes inside submodules, in the main checkout too. A nested repository in the main checkout is
    reported, not refused. Otherwise nested files could be lost and their settings could run
    code.
  - **Submodule folders** are empty in a new worktree, and Git lists nothing written there (P53). The command lists each one
    without Git. Any content refuses the commit, keeps the worktree, names the files and counts in D6's fingerprint.
    Editing submodules during a run is not supported on Codex, and Kata says so.
  - It never finds the repository from a worktree's `.git` file, which workers can rewrite. It uses the main repository's
    own worktree list and refuses any mismatch of path, branch or pointer.
  - Branch names include the run id, and an existing name is refused. Integration merges carry a `Kata-Task` trailer.
  - Every task gets its own worktree, even a single task.
  - A repository with no commits has nothing to branch from. Kata stops and gives the command for a first commit.
  - Kata's own generated files, such as `kata.graph.json`, are never committed and do not count as a change.
  - **Planning documents:** documents written before the run branch exists are copied from the main checkout into the
    integration worktree and saved by the `freeze` commit. From then on Kata writes all its documents there, including
    later sprint plans, never in the main checkout.
    `INTENT.md` and `kata.config` are the exception: they stay in the main checkout, are read from there and are never
    committed. Closeout names any copies left in the main checkout, says whether each
    matches the committed one, and explains how to clear them before pulling. Kata never deletes them itself.
  - **Starting point:** as today, the run branches from `origin/<default>`, or from the local default branch if there is no
    remote. The Kata command has no fetch, so at run start Kata shows that commit and when it was last fetched, and offers
    an ordinary `git fetch` with the operator's approval. If the main checkout is on a different commit, Kata asks which
    one to start from. If the last run's integration branch is still unmerged, Kata names it and asks whether to start
    from it or from `origin/<default>`. When the operator chose to run again, it recommends the last run's branch.
  - `STEERING.md` stays beside `.kata` in the main checkout. Editing it during a run never stops a commit or voids a verdict.
  - `kata-readiness` stops calling `.kata/` disposable, because it can hold unfinished work.
  - **Sprints:** a sprint series is one run. Its lock, integration branch and integration worktree last until the final
    sprint, on every host. Each sprint starts from the last passing one, and readiness reads progress from the
    integration branch. The sweep between sprints removes only task worktrees and temporary copies.
  - A merge conflict means ownership was broken: abort, stop and escalate.
  - If merged work needs a repair, after a failed integration check or an evaluator finding, it is a new attempt of the
    owning task: a new worktree from the integration branch, the same owned files, and a `task` commit. A repair that needs
    other files is escalated.
  - On Codex, a run starts only from the main checkout. In a linked worktree, such as the Codex app's worktree mode, Kata
    says to switch and stops, because the app can delete that folder with unfinished tasks inside. On Claude Code
    linked worktrees keep working.
  - On Codex, worktrees live in `<repo>/.kata/worktrees/<run>/<task>`. On every host `.kata` must be ignored by Git; if it is
    not, Kata asks to add it, and the rule takes effect in the main checkout before its starting state is recorded. Graph and stub scans skip it. Claude Code keeps its current location.
  - Workers get the absolute path of their worktree. The main checkout, including uncommitted and untracked files, is recorded at run start and compared before each task commit.
    **Safety copy:** at the same moment every changed or untracked file that Git does not ignore is copied into the
    protected run record, because workers can write to the main checkout (P47). Kata states the size and asks first if it
    is over 200 MB. Submodules and nested repositories in the main checkout are included: before any worker starts, Kata
    lists their changed and untracked files with Git and copies them, and records a hash of every file. Later comparisons
    use the hashes, without Git. If one cannot be read, Kata names that folder as not covered and asks. When a difference is reported, Kata names the copy. Ignored files such as `.env`, and edits made after
    the start, are not covered, and Kata says so. The copy is removed at closeout only if every file still matches it. A difference stops that commit and is reported, and Kata
    never reverts it, because it may be the operator's own edit. The operator can accept it and continue.
    Unattended, that task is parked with the file names and other tasks continue; each later commit is compared with the
    changed state, so one edit parks one task, not all of them.
  - When Claude Code conducts Codex workers, this command makes their commits.
  - Steps that follow each other are combined into one request, such as creating a task's branch and worktree, or merging and
    saving a snapshot. The integration check runs next, through D39. Only after it passes is the worktree removed,
    together with the next request. At run start Kata states roughly how many approvals to expect.

### D21 — Worktrees are removed as work lands  ·  LOCKED
- **Question:** what stops worktrees and throwaway copies from piling up?
- **Provenance:** operator requirement, 2026-12-26; P27, P38, P41, P42; reviews 1 to 5. Related: issue #64.
- **Options considered:** remove after each merge and sweep at closeout (chosen) · closeout sweep only (disk use peaks
  during long runs) · leave it to the operator (today's gap).
- **Decision:** on every host, a task's worktree is removed as soon as its work is merged and the integration check has passed. The orchestrator's final step sweeps task worktrees and temporary copies. The integration
  worktree and run packages go in closeout's sweep, after its commit. Without the closeout module, the orchestrator
  commits the report and does both. The sweep reports what was removed, what
  was kept, why, and the disk space each kept item uses.
- **Rationale:** a worktree shares Git history but duplicates files and installed packages, which is what grows.
- **Edges/scenarios:**
  - **Merged** needs all three: the record names an integration merge for that attempt (merges and
    task commits are recorded on every host), the branch tip is still the
    recorded commit, and the integration branch contains it. Git's own merged list is not used.
  - Removed only when nothing is uncommitted or untracked, checked with `status.showUntrackedFiles=all`. Submodule folders must be
    empty (D20). Ignored files follow D36. Removal is never forced, and unmerged branches are never deleted.
  - Kept and listed: unmerged, uncommitted, still in use, or not clearly this run's. A stopped attempt with unfinished
    work is kept, and its replacement uses a new path. Both orchestrate passages that remove it today change.
  - **Run record:** `<git common folder>/kata/runs/<run-id>/`, holding the record, evidence copies, the action log and
    sweep results. Codex workers cannot write there from inside the sandbox. On Claude Code nothing prevents it, and Kata does not claim so.
    Entries go from "planned" to "created", and only created items can be removed.
  - **Order at the end:** evaluate, copy evidence to the record, write and commit the closeout report, sweep, then add the
    sweep result to the record and the chat summary. The report says where to find the sweep result.
    The clickable `closeout.html` is written to the run record, so the sweep cannot break its link.
    So are the result and understanding files that the next run reads, and the readers look there first.
    While the last run's branch is unmerged, the next run also reads its lessons from that branch.
  - Mutation-test copies go under the run's `.kata` folder and are recorded before copying, so a crash cannot hide one.
    Benchmark copies are recorded and listed as kept.
  - Run packages stay while a kept worktree still links to them, and are listed.
  - The integration worktree goes last. Its branch is kept for the PR.
  - **Undoing a run:** the operator's checkout never moves, so closeout, `kata-report` and its template stop offering `git reset --hard`, which would only
    discard their own edits. It says to leave the integration branch unmerged, and names it.
  - The sweep exits non-zero on an unexplained leftover, and closeout is not clean. The quality verdict does not change.
  - After a crash the next session sweeps from the record first. A half-removed worktree has only its own leftover Git
    record cleared. `kata_restore.py` stops running its repository-wide prune.

### D22 — Worker limit on Codex  ·  resolved
- **Question:** how many workers run at once?
- **Provenance:** Codex source default of 4 threads, reported to include the conductor.
- **Options considered:** at most 3 (chosen) · raise the operator's Codex limit (changes their settings).
- **Decision:** at most 3 workers at once. Other ready tasks wait in plan order.
- **Rationale:** it fits the default and also caps how many worktrees exist at once.
- **Edges/scenarios:** if a start is refused for capacity, the task returns to the queue and is not counted as failed.
  An evaluator needs a free slot, so it waits for one.

### D23 — Repairs to Codex workers started from Claude Code  ·  resolved
- **Question:** what changes in the existing `codex exec` worker path?
- **Provenance:** confirmed defect 1; P5; D5.
- **Decision:** a worker that may edit files is told which files it may change and is not told "do not write files".
  It never commits; the Claude Code conductor commits its verified work. Read-only roles keep the current wording.
  Every role is started with approval policy `never`, because by default Codex's reviewer can approve leaving the
  sandbox (P11, P14).
- **Rationale:** the current instructions contradict each other, and with that policy the sandbox blocks its commits anyway.
- **Edges/scenarios:** a worker that changes files outside its set fails and nothing of it is committed. A timeout or failure
  stops the whole process group and keeps the worktree for inspection. D8's check then applies, and any retry or
  fallback worker gets a new worktree.

### D24 — Trust boundaries  ·  resolved
- **Question:** what may never widen a permission, and what protects the Kata command itself?
- **Provenance:** advanced-tier security pass over D5, D11, D20; reviews 1 to 5.
- **Decision:** only the operator, in the conducting chat, chooses the approval mode. In automatic mode, Codex's reviewer
  then approves individual requests. The Kata command takes structured arguments, runs without a shell, and is
  installed with its own Python environment outside every project.
- **Rationale:** it runs outside Codex's sandbox, so it is the most sensitive new part.
- **Edges/scenarios:**
  - The installer copies a versioned set (command, bindings, dependencies and, for Codex, the skills and shared folders)
    from a named commit and records its file hashes. The shell bootstrap supplies that commit.
    Before running, the copy is checked against those hashes, never against the live checkout. A mismatch stops it.
  - The command starts in Python's isolated mode from a fixed folder and clears inherited Python and Git variables, so a
    worktree file cannot load before that check.
  - **Finding programs:** the command builds its own program search path and passes it to everything it starts. It drops
    relative entries and any that lead into the project, its worktrees or `.kata`. `git`, `git-lfs`, `codex` and package
    managers must be found on that path. If one is missing or leads into the project, the command refuses and names it.
    Hooks and checks inside the sandbox keep the project's normal search path.
  - Codex hook scripts and everything they import belong to the same versioned set. Codex hook settings point there.
  - When Kata Harness is itself the project, the installed copy runs, not the copy being edited. During this run it is
    installed from a reviewed commit.
  - File names, task names and commit messages are data, never commands. Paths that leave the worktree, including
    through links, are refused, except the package links Kata recorded (D34).

### D25 — No stored proof  ·  LOCKED
- **Question:** does each release or each computer have to prove a surface?
- **Provenance:** review 1, finding 2; operator ruling, 2026-12-26.
- **Decision:** neither. There is no proof file and no qualification step.
- **Rationale:** the operator chose probes for design and real use as the test.
- **Edges/scenarios:** the approval check at run start (D5) stays, because it tells the operator early that commits will
  not work. The install check (D11) also stays.

### D26 — How Kata tells the app from the CLI  ·  resolved
- **Question:** tools and approval settings differ by surface. What identifies it?
- **Provenance:** P22; Codex source.
- **Options considered:** the session's own record (chosen) · environment names (carry no surface) · ask the operator
  (an avoidable question).
- **Decision:** look up the current session's record by its id and read only its originator, approval policy, approval reviewer and sandbox mode (D5).
- **Rationale:** it is the only signal observed that names the app.
- **Edges/scenarios:** no record, an ephemeral session, or an unknown value is shown as unknown, and the run continues
  using only the tools actually present. Kata never reads the
  conversation in that record.

### D27 — Recovery after interruption  ·  resolved
- **Question:** the existing restore code treats a present board as a healthy run, so it does nothing after a context
  reset or disconnect.
- **Provenance:** `kata_restore.py`; `kata-orient`; P33; reviews 1 to 5; criterion 4.
- **Options considered:** a resume check from the run record (chosen) · extend lost-run detection.
- **Decision:** at session start and before every dispatch, Kata compares the run record with Git and sorts each task as
  not started, running, parked with its question, unverified, verified but uncommitted, committed, merged with its
  integration check pending or failed, or merged and checked.
- **Rationale:** it needs no hook and no memory of the conversation.
- **Edges/scenarios:** running tasks are left alone, and restarted only after D8 confirms the stop, or in a new session once
  the operator confirms the old session has ended and its programs are gone. The session id comes from the host: Codex's session record, or `CLAUDE_CODE_SESSION_ID`
  on Claude Code. Without one, Kata asks the operator before resuming. Resuming moves the lock to the new session,
  and the Kata command then refuses changes from any other session. A parked task is never restarted
  until its question is answered. If the integration check is pending or failed,
  no other task is merged until it passes, and the check runs again. Building and task checks continue. Merged and checked work is never redone, unless a
  contract change marked that task "invalidated, reopen". Committed work is verified, then merged. Verified work is checked
  again, then committed. Unverified work is kept and listed, and the task restarts in a new worktree. An unfinished merge
  is aborted and redone. The Kata command records each change of state. If the run record is missing, Kata stops and
  reports on Codex. On Claude Code the existing `restore` still handles that case, updated for branch names with run ids. `kata-orient` is corrected:
  task branches are renamed, never force-deleted.

### D28 — Probes the operator can paste  ·  LOCKED
- **Question:** how are the interactions Kata relies on checked in real Codex sessions?
- **Provenance:** operator ruling, 2026-12-26; review 1, finding 11.
- **Decision:** a small disposable project with paste-ready prompts covering tools, ordered and parallel workers, failed
  checks, ownership, Git steps and approval, push block, stopping a worker, evaluator changes, questions, and resume.
- **Rationale:** these actions decide the design, and only a real session shows how each surface handles them.
- **Edges/scenarios:** results come from files and git where possible, not from Codex's own account. Results shape the
  design and never block a user's run. Probes never use this checkout or any other project of the operator's.

### D29 — Push block  ·  resolved
- **Question:** the sandbox allowed a push to a local repository. What stops one during a run?
- **Provenance:** P11 to P15; `git_guard.py`; `kata-gitops` section 10.
- **Options considered:** a temporary pre-push hook (chosen) · Codex hooks (can fail silently) · instructions only.
- **Decision:** with the operator's agreement at run start, the Kata command adds a pre-push hook that refuses every push
  and removes it at closeout. The Kata command itself has no push operation.
- **Rationale:** it works for any agent on any host.
- **Edges/scenarios:** an existing pre-push hook is never replaced: Kata reports it and asks. If declined, Kata says no
  push block is active. After a crash, the sweep removes a leftover hook. A deliberate `--no-verify` bypasses it, so
  it guards against mistakes, not a hostile worker.
- **Added after reviews 2 and 3:** if `core.hooksPath` is set at any level, Kata does not install the block and says none is active. Otherwise it confirms with `git hook run pre-push` from the main folder and a worktree. The baseline for "hooks changed" is taken after this install. The refusal message names the run and how to remove the block. It is removed only if its content is still what Kata installed. Only the run that installed it removes it, or the operator closing that run (D35). Resuming a run keeps its block. When asking, Kata says the block also stops unrelated pushes
  and, in a sprint series, lasts until the final sprint. Kata checks the block again at every Kata command and at closeout, and says "no longer active" if a setting has disabled it.

### D30 — Claude Code hooks on macOS  ·  resolved
- **Question:** the hook setup looks for a Windows-only Python path. What delivers criterion 9?
- **Provenance:** `kata_host_settings.py:69`; confirmed defect 6.
- **Decision:** use the path that matches the operating system. If that Python is missing, the install fails and says how
  to fix it, instead of falling back to a bare `python`.
- **Rationale:** a hook that cannot start gives no protection and no warning.
- **Edges/scenarios:** Windows output stays the same. A macOS test runs an installed hook for real.
- **Added after reviews 2 and 3:** this changes Windows too: a missing Python fails the install there instead of falling back to a bare `python`. Generated settings are otherwise unchanged on Windows. The failure message gives the exact command that creates the missing environment.

### D31 — Four kinds of commit  ·  LOCKED
- **Question:** a run also commits its frozen plan, contract changes and closeout record, not only task work.
- **Provenance:** `kata-orchestrate`, `kata-defer`, `kata-handoff`, `kata-design-doc`; reviews 1 to 5; operator ruling.
- **Options considered:** four fixed kinds (chosen) · task work only (an unattended run stops before building) · any
  run-branch commit (mistakes are harder to catch).
- **Decision:** the Kata command accepts only `task`, `freeze`, `contract` and `closeout`, each with its own files.
- **Rationale:** a full run can finish unattended while each commit stays checkable.
- **Edges/scenarios:**
  - `task`: the task's owned set.
  - `freeze`: plan, design, `AGENTS.md` when the grill created it, grill ledger, `CONTEXT.md`, decision records, `kata.dependencies.json`, contract stubs,
    greenfield package seeds, the sprint roadmap, and the `.gitignore` line for `.kata`.
  - `contract`: the changed contract, with its supersede and invalidated trailers.
  - `closeout`: the handoff and its mid-run refreshes, the closeout report at
    `.planning/specs/<run>/CLOSEOUT.md`, sprint reports, `DEFERRED.md`, `ASSUMPTIONS.md`, `LESSONS-LEARNED.md`, `validation-misses.jsonl` and
    `recurrence-handled.jsonl`, and drafted `.planning/specs/recurrence-hardening/PROPOSAL-*.md` files. The telemetry row is written to the run record. If the operator approves it before the closeout
    commit it is included there, otherwise it stays in the record. The final handoff is committed with the report, and any
    decision made afterwards goes in the run record. Session-start code finds the handoff through that record.
  - Workers return deferrals and assumptions in their report, and the conductor writes them.
  - An unknown kind, a file outside the kind's list, a missing trailer or mixed kinds is refused.

### D32 — Two added acceptance criteria  ·  LOCKED
- **Question:** the ten confirmed criteria predate the TypeScript and cleanup rulings.
- **Provenance:** review 1, finding 1; operator ruling, 2026-12-26.
- **Options considered:** add both (chosen) · add cleanup only · keep the ten.
- **Decision:** (11) TypeScript mapping, file ownership, contract checks and test results work on both Claude Code and
  Codex. (12) A finished run leaves no unexplained worktree or temporary copy, and never deletes unfinished work.
- **Rationale:** without them the final check could pass with ruled work missing.
- **Edges/scenarios:** 11 is tested on a TypeScript-only and a mixed repository. 12 is also tested after a crash.

### D33 — TypeScript parser dependency  ·  LOCKED
- **Question:** may `tree-sitter-typescript` 0.23.2 be downloaded and pinned?
- **Provenance:** D14; operator approval, 2026-12-26.
- **Decision:** yes. Installed in `tools/.venv` with its published checksum enforced and no other package.
- **Rationale:** MIT, about 0.3 MB. It loads with the installed parser core 0.25.2 and parsed TypeScript and TSX samples.
- **Edges/scenarios:** the build adds the pin to `tools/pyproject.toml` and `uv.lock`. Until then a fresh checkout does not
  have it. If the parser is missing at run time, TypeScript mapping reports that and never returns an empty map.

### D34 — Packages for TypeScript and Python worktrees  ·  resolved
- **Question:** a new worktree has no `node_modules`, so its tests cannot run.
- **Provenance:** reviews 2, 4 and 5; criteria 11 and 12.
- **Options considered:** a real folder holding links to the installed packages (chosen) · one link to the whole folder
  (Git sees it as untracked, and workspace packages would come from the main checkout) · install or copy per worktree
  (disk growth).
- **Decision:** each worktree gets a real `node_modules` folder whose entries link to the installed packages. A package that
  is part of the project links to the copy in the same worktree. Kata never installs packages by itself.
- **Rationale:** almost no disk use, no network, and tests run against the worktree's own code.
- **Edges/scenarios:** nothing installed: Kata stops before building and asks the operator to install. A layout Kata cannot
  link, such as Yarn Plug'n'Play, is reported the same way. A task that changes `package.json` or a lockfile runs alone.
  After the operator approves the download, the Kata command runs the install, logged like its other operations (D37), with package scripts turned off and refuses
  project files that run during an install, such as `.pnpmfile.cjs`. If a package needs its script, Kata names it and asks
  separately; an unattended run parks the task. The new set goes to `.kata/packages/<run-id>/`, integration and later
  worktrees use it, and the final sweep removes it. Kata records every link it makes, never stages one, and removes links
  without touching their targets. A lockfile change is detected; an edit inside an installed package is not.
- **Python projects:** a worktree has no virtual environment, and plain `uv run` fails in the sandbox (P17). Commands
  stay as written. For every check Kata sets `uv` to use the project's existing environment, a cache under `.kata`, no
  syncing and no downloads (P64). Projects without `uv` use the existing environment's Python directly (P52). For every check Kata puts the
  worktree's own source folders first on Python's import path, because an editable install points at the main checkout
  (P68). Before building, it checks that the project's modules load from the worktree and not from the main checkout. If they do not,
  or no environment exists, Kata stops, names the problem and asks. Dependency changes follow the approved-install route
  above, using prebuilt packages only and never installing the project itself, because its build script could run. They
  go into `.kata/packages/<run-id>/`. An environment inside a worktree is never created silently. Claude Code is unchanged.

### D35 — One run per repository  ·  resolved
- **Question:** what if the app and the CLI both start a run in the same repository?
- **Provenance:** review 3, finding M5.
- **Decision:** one active run at a time, held by a lock in `<git common folder>/kata/` naming the run and its session.
- **Rationale:** otherwise one run could treat the other as crashed and clean up its work.
- **Edges/scenarios:** if another run is open, Kata shows it and asks whether to resume it, close it or stop. An unattended run stops.
  A lock is never taken over by age alone. The
  operator can also choose "close the old run": the operator confirms the old session has ended, Kata checks that nothing is running, sweeps under D21 and D36, keeps unmerged
  work, removes the push block and releases the lock. If something may still be running, Kata says so and keeps the lock.
  A run is resumed only on the host that started it; the other host names it and refuses. Normal closeout always releases the lock, even when leftovers make it unclean. An incomplete unattended run keeps it (D5). Read-only commands ignore it.
  A Codex run is refused while any other run is open, and a Claude Code run is refused while a Codex run is open. Two
  Claude Code runs in separate worktrees still work as today, but Kata warns that they share recovery snapshots.

### D36 — Cleanup removes only rebuildable ignored files  ·  LOCKED
- **Question:** removing a worktree silently deletes files Git ignores (P42).
- **Provenance:** review 3, finding M7; criterion 12; operator ruling, 2026-12-26.
- **Options considered:** remove only rebuildable content (chosen) · remove everything ignored (can lose a settings file
  or database) · save extras, then remove (secrets or large files pile up).
- **Decision:** installed packages, caches and build output are removed automatically. Any other ignored file keeps that
  worktree, and closeout lists the file names.
- **Rationale:** it frees nearly all the space without deleting the only copy of something.
- **Edges/scenarios:** the rebuildable list is fixed in code and covers known folder names only: `node_modules`, virtual environments (only a folder that contains `pyvenv.cfg`), `__pycache__`, tool caches, and `dist`, `build`, `coverage` and `.next` when Git ignores them. `node_modules`,
  virtual environments, `__pycache__` and tool caches are always rebuildable. `dist`, `build`, `coverage` and `.next`
  inside a task's owned set count only if the plan declares them as output. A project can add names in
  `kata.config`, never a worker. Names are listed, contents never are. Closeout also
  names any `dist`, `build`, `coverage` or `.next` folder it removed that no plan declared. A worktree kept for this reason
  counts as explained, so closeout can still be clean. Kata's own files inside the worktree are saved first (D21).

### D37 — Record of approved actions  ·  resolved
- **Question:** in automatic mode, can the operator see afterwards what was approved?
- **Provenance:** P11, P30, P36; reviews 3 to 5.
- **Decision:** every Kata command run is logged in the run record with its operation, files, approval mode and commit.
  Closeout lists them. It also compares all branches, tags and remote-tracking references with their state at run start, and flags any change that
  the log does not explain.
- **Rationale:** automatic approval is only acceptable if it can be reviewed.
- **Edges/scenarios:** commits by Claude Code workers are expected and are not flagged. Kata says at run start that automatic
  mode lets Codex approve other requests too, including requests from workers, and that Kata cannot see those.

### D38 — Project hooks run in the sandbox, then the commit  ·  LOCKED, sandbox rule replaced by D41
- **Question:** Git can run project scripts that a worker has edited, outside the sandbox.
- **Provenance:** P40; reviews 3 to 5; operator ruling, 2026-12-26.
- **Options considered:** check first, then commit (chosen) · run hooks normally · skip hooks on run branches.
- **Decision:** whenever Codex builds, the Kata command stages the files, runs the project's commit hooks through `codex sandbox`,
  and if they pass commits with hooks turned off. This is the same whether Codex or Claude Code conducts.
- **Rationale:** the project's checks still count, and the Kata command never runs worker-edited code outside the sandbox. When Claude Code conducts, it
  runs each task's checks under its own permissions, as today, and Kata says so at run start. In automatic
  mode Codex may still approve such a request from a worker itself (D37).
- **Edges/scenarios:**
  - Staging comes first, because hooks that read staged files pass without checking anything when nothing is staged.
  - Hooks are off for every Git call the command makes, including merges and worktree creation. So the project's hooks check
    each task commit but not the merges between them, and Kata says so at run start.
  - Git filters, merge drivers and file-monitor programs can also run project scripts. When Codex builds, before each operation the command reads the effective Git settings and allows only the standard Git LFS commands. Any other filter, merge driver or
    file monitor is refused by name, because even an installed tool can load a file from the worktree.
    Settings loaded from a file inside the project are refused too, and so are signing programs inside the project and
    hooks defined in Git settings, which newer Git versions may support.
  - If commit signing is on, Kata tests it at run start. If it would prompt or fail, Kata asks whether run-branch commits
    may be unsigned. It never turns signing off silently.
  - Git comparisons are made with external diff and text-conversion programs turned off, because those can run project
    scripts too.
  - The hook result is tied to the exact staged content. Without a matching result the commit is refused. The Kata
    command reads the exit code itself (P54). It names the workspace permission profile every time, because a project's own Codex settings can open the default (P57). D39's proof
    is repeated for this profile too, whenever the worktree's `.codex` files change. If
    `codex sandbox` is missing or fails to start, the commit is refused and the hooks never run unconfined.
  - A failing hook blocks the commit. One that needs the network, the home folder or `.git` cannot run there.
  - **Waiver (operator ruling, 2026-12-26: "Let me waive it. Kata tests hooks at the start; you can skip a named one for
    that run"):** at run start Kata runs each configured commit hook once in the sandbox, in a throwaway worktree made from the base commit, with a
    small staged change to one tracked file of each type the plan will edit. It never runs in the main checkout, where a
    fixing hook could rewrite uncommitted work. The worktree is recorded, then removed. A pass means only that the hook can
    run there. Message hooks get a sample message. A hook
    that cannot be given a real sample is shown as "not tested", never as passed, and gets the same choice. If one fails, Kata shows its
    output and the operator chooses: stop, or skip that named hook for this run. Kata does not guess whether the failure
    is the sandbox or the check itself. The question says that skipping a hook skips everything inside it, such as a secret scan.
    Only the operator can waive, never a worker or the conductor, and a waiver covers
    one hook in one run. The operator's answer is quoted in the record and at closeout. The Kata command accepts no new
    waiver during unattended work. It cannot itself verify who answered, and Kata does not claim that it can. It is kept in the run record, and closeout lists it with the commits made without that hook.
    A hook that passes at the start and fails later blocks that commit. Attended, the operator may skip it for that one
    commit only, because it may have found a real problem;
    unattended, the task is parked. For a `freeze` commit the run waits instead, and for a `closeout`
    commit the integration worktree is kept and the commit is reported as missing. Running a hook outside the sandbox is never offered.
  - If a hook changes files, they are staged and checked again.
  - **Missing hooks:** some tools, such as Husky, generate hook files that Git ignores, so a new worktree lacks them and Git
    commits unchecked (P56). If hooks are configured or exist in the main checkout but not in the worktree, Kata runs the
    main checkout's copy, still in the sandbox. If that does not work either, it counts as a hook that cannot run. A missing
    hook is never recorded as passed.
  - Commit trailers are written as plain message text, because Git's trailer settings can run commands.
  - Message hooks run against the final message. Commits by Claude Code workers are unchanged.

### D39 — Where the project's checks run  ·  LOCKED, sandbox rule replaced by D41
- **Question:** some tests cannot run in Codex's normal sandbox. KataHarness's own suite had 25 such failures (P62).
- **Provenance:** review 10; P61 to P64; criteria 1 and 6; operator ruling, 2026-12-27.
- **Options considered:** a Kata profile through `codex sandbox` (chosen) · the session's own sandbox (local connections
  refused) · outside the sandbox (worker-edited code would have full access).
- **Decision:** when Codex conducts, the Kata command runs task checks, integration checks, the starting check, mutation proofs and the
  evaluator's test command through `codex sandbox`, from the worktree root, and reads the results itself. The profile
  allows writes only in that worktree, temporary folders and, for a mutation proof, its own recorded copy, and connections only within this machine.
- **Rationale:** KataHarness's whole unmodified suite passes this way (P64).
- **Edges/scenarios:**
  - The local-only network rule depends on a Codex feature marked experimental. At run start, and whenever the Codex
    version changes, Kata proves that the profile refuses the internet and outside writes. If not, it falls back to the
    stricter profile without local connections and says so.
  - A project's own Codex settings can widen a profile whose name they know (P65). Kata gives the profile a new random name
    for every call, passes every setting explicitly, and repeats the proof from the worktree whenever its `.codex` files
    have changed. If the proof fails, nothing runs under that profile.
  - Tests can reach other services on this machine, such as a local database. Kata says so at run start.
  - Workers may still run quick tests themselves. Only the Kata command's result counts.
  - A task's check, its hooks and its commit are one request, so this adds few approvals.
  - **No tests yet:** if the project has no test files at the start, the starting check records that and building goes
    ahead. Zero tests found is still a failure at integration and evaluation (D19).
  - The starting check runs before building. If it fails, Kata shows the output, says that the sandbox may be the cause,
    and compares nothing outside the sandbox by itself.
  - **Skipping a test (operator ruling, 2026-12-27: "Let me skip it. You can skip named tests for that run; closeout
    reports them as not run"):** if a test fails in the starting check, the operator chooses: stop, or skip that named
    test for this run. Kata does not guess whether the sandbox or the test is at fault. Only the operator can choose, and
    the answer is quoted in the run record and at closeout, with the same limits as a hook waiver (D38).
  - Skipped tests are left out of the pass requirement for tasks, integration and the evaluator, and are always reported
    as "not run", never as passed. A criterion that only a skipped test covers is unverified and goes to the operator (D4).
  - A test that passed at the start and fails later is an ordinary failure and goes to the fix loop. A test added during
    the run that fails goes to the fix loop first, like any failure. If it still fails at the existing fix limit, or the
    worker reports that it needs something the sandbox refuses, the operator gets the same choice; unattended, that task
    is parked.
  - If the runner reports only an exit code, or the build itself fails, there is no named test to skip. Only "stop" is
    offered.
  - An unverified criterion makes the overall result `UNVERIFIED`, neither pass nor needs-work. The red-team review and
    closeout still run, and the report never calls it a pass. A sprint series does not
    continue automatically past it.
  - A third, optional choice for a named failing test is defined in EV-1.
  - Mutation proofs leave out skipped tests and say so.
  - A security scan that needs the network cannot run confined. Kata tries the configured scan in the starting check. If it
    cannot run and the setting is `required`, the operator changes the setting or stops, before building. With
    `when-available`, the default, the run continues and the scan is reported as not done.
  - Running a test outside the sandbox is never offered.
  - When Claude Code conducts, checks run as they do today (D38).

### D40 — How the design reviews ended  ·  LOCKED
- **Question:** the advanced grill needs two fresh reviews that both pass. Twelve pairs ran. How does the design close?
- **Provenance:** `kata-grill-advanced`; `RUBRIC.md` convergence gate; operator ruling, 2026-12-27.
- **Options considered:** move on (chosen) · one more pair · repeat until both pass (the normal rule).
- **Decision:** operator: "Move on. No more design reviews; the build plan's review also checks these last edits."
- **Rationale:** the operator accepts that a remaining design gap may surface later, when it costs more to fix.
- **Edges/scenarios:** the normal rule was not met, and no report may say it was. In the last pair the security review
  passed and the design review held with four gaps. Those were fixed in D5, D6, D27, D34, D35, D38 and D39, and no
  fresh reviewer has seen the fixes. The build plan's review must check those seven entries by name. This is a one-run
  exception, not a change to Kata's rule.

### EV-1 — Elevate: optional "expected to fix" choice for a failing test  ·  LOCKED
- **Question:** may the operator mark a test that already fails at the start as one this run is expected to fix?
- **Provenance:** ELEVATE step; grounded in D39 (stop or skip are the only choices) and D4 (unverified criteria go to
  the operator); review 12.
- **Options considered:** accept (recommended) · decline.
- **Decision:** accepted with a modification. Operator, 2026-12-27: "A but make it optional". It is a third choice beside
  stop and skip. Kata never requires it, never selects it by itself and never treats it as the default.
- **Rationale:** a run that repairs a failing test should be able to prove the repair, and other runs are not changed.
- **Edges/scenarios:**
  - It is offered only in the starting check, for a named test, when Codex conducts. The answer is quoted in the run
    record and at closeout. Unattended work accepts no new one.
  - The test still runs in every check, and its result is shown. While it fails, it does not block a task or an
    integration check, except the check of the task that the plan names as fixing it. A plan with no such task is refused.
  - It must pass at the final evaluation. If it does not, the verdict is the ordinary needs-work and the fix loop applies.
    At the existing fix limit the operator may stop or skip it, as in D39; unattended, the run ends incomplete.
  - If the test is missing, renamed, disabled or not run at the end, that counts as failing. The evaluator is shown any
    edit to its file, and closeout lists it.
  - Once it has passed in an integration check, a later failure is an ordinary failure.
  - If the build fails, or the runner names no tests, this choice is not offered, like skipping.

### D41 — Kata follows the sandbox of the platform  ·  LOCKED
- **Question:** may Kata confine a project's tests and hooks more than the environment does in which it runs?
- **Provenance:** operator ruling after the freeze, 2026-12-28. It came up when Kata refused to run on Windows, where Codex's sandbox let connections out.
- **Decision (operator):** "I dont think it's sandboxed unless the environment it's being run in is. It should rely on the environment or paltform to dictate that", for the same behavior on every
  platform, provided that this is how Kata works elsewhere.
- **What the check of that found:** it is. On Claude Code, Kata runs tests with the permissions of the session. For Kiro it sets no sandbox. For a Codex helper it names one of Codex's own modes. `sandbox_required` is off
  by default. Only D38 and D39 of this design had a rule of their own.
- **What it replaces:** in D38 and D39 the always-on block of the internet, the profile for connections on this machine only, the fallback to a stricter one, and the refusal when the sandbox is not
  proved. The rest of both decisions stands: one route through `codex sandbox`, results that Kata reads itself, waivers, skips.
- **Reason behind the old rule, kept in mind:** `krun` runs outside Codex's sandbox to write Git, so a test that a worker changed would get full access if `krun` started it directly. That is still prevented: the test
  gets the session's setting, not `krun`'s.
- **What it costs:** Codex's usual setting blocks connections on this machine too. D39 had opened them, because 25 of Kata's own tests need them (P62). Such tests now fail on Codex until the operator allows network
  access there. Then the internet is open to them as well.
- **Edges:** a sandbox that is weaker than its setting, or full access, is said at the start and with the results. With `preflight.sandbox_required` it is refused. DESIGN L22, AM-104.

## Grill close
Convergence: not met by Kata's normal rule; closed by operator ruling (D40). ELEVATE: EV-1. Second-brain emit: none, because
no vault or feed folder is configured for this run (D2).

## Freeze approval
Operator, 2026-12-27: "Freeze with Vitest. Freeze, download Vitest and TypeScript for a test project, then plan and build."
This covers the goals, decisions, run settings and local commits on this branch. It does not cover pushing or a pull request.
The packages went into a throwaway project outside this repository, with checksums enforced and package scripts off:
Vitest 5.1.2, TypeScript 7.1.2 and what they need, 38 packages.

## Notes after the freeze
- **D34, place of approved package sets (conductor correction, not an operator decision).** The edge notes of D34 name
  `.kata/packages/<run-id>/`. The plan review showed that files inside the project can take over an install that runs below it.
  The sets now go to a folder of the run outside this project, and closeout still removes them (DESIGN section 13, AM-22 and AM-33).
  The decision itself is unchanged: links instead of installs, approval first, frozen lockfile, scripts off.
- **D20, where settings are read (conductor correction).** D20 says `INTENT.md` and `kata.config` are read from the main checkout.
  `begin` copies them from there, and the command then reads only that copy, because a worker can edit the live files (AM-18).
- **D35, Windows (conductor reading).** D35 keeps the lock while something may still be running. Where Kata cannot check that, as on
  Windows, it asks the operator, uses the quoted answer and records it as not verified (L6).
- **D6, leftover files (conductor reading).** D6 says such files must be "ignored or declared". Declaring one means a line in the
  repository's local exclude file, because a file that Git still lists would block commits and the removal of worktrees (AM-36).
- **D40, condition met.** The plan review checked D5, D6, D27, D34, D35, D38 and D39 by name. After three rounds of corrections
  (DESIGN section 13, AM-1 to AM-42) all seven pass. Kata's normal rule for ending a design review was not used.
- **D34, open question to the operator.** Package installs had a finding in each round, and pnpm and yarn cannot be tested here. The
  operator was asked whether Kata should install with npm and uv only, never install, or keep all four. Until the answer, the
  install code (T4 step 6 and T14) is not started.
- **D34, answered.** Operator, 2026-12-27: "Go ahead and install any validated components." Conductor reading, told to the operator: Kata installs, after
  approval each time, only with the package managers that were tested here, npm and uv. For any other manager the operator installs and Kata
  checks and links the result (AM-52, AM-53). It is not read as leave to download tools or to install Kata on this machine.
