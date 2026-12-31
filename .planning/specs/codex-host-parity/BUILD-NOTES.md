# Codex host parity: build notes

Facts from finished tasks that later tasks need. The conductor keeps this file. DESIGN.md and PLAN.md stay the authority.

## T4, package links and mutation proofs
- `package_links.LinkError` is a `ValueError` with `.items`. Callers (T11, T14, T16) turn it into a `Refusal`.
- `link_tree`: names that start with a dot, such as `.pnpm` and `.cache`, are not linked, except `.bin`. `skip` holds paths relative to
  the target. The target must be a tree of tracked files. A project package that the target lacks is left out of the map.
- Before linking a new package set, call `unlink_tree` with the old map. A link that is no longer Kata's is kept and named in the error.
- `mutation_run.py --specs F --out F`: a JSON list in, a JSON list of records out, in the same order. Exit 0 all proofs hold, 1 at least
  one proves nothing, 2 nothing was recorded.
- `KATA_COPY_ROOT` must not lie in a part of the project that is copied.
- Not started: step 6 (`lockfiles.py`), until the operator decides about package installs (ledger, D34).

## T5, Claude Code side
- `find_handoff(base, need_run=True)` returns `None` when the repository has no run record. The session-start hooks use that form.
- Codex hook snippet (T15): write `"<set>/venv/bin/python" -B "<set>/adapters/codex/hooks/<script>.py"` with quoted paths. Windows paths are
  filled in at rendering, `<repo>` is refused, and a `statusLine` is ignored.
- `apply_hooks_change(platform="codex")`: `repo` is the set, and `host_dir` is the folder that holds `hooks.json`, not the home folder that
  `--host-dir` means for skills (T18). Entries of an earlier set in the same `sets/` folder are replaced. Uninstall reads the snippet from the set, so
  remove the hooks before the set.
- `skills/handoff/kata-orient` may still describe `git worktree prune` (T24).

## T2, TypeScript in the code map
- `ts_parse.ParseFailed`: a file with a syntax error gives no partial result. T10 has to handle it. Grammar 0.23.2 rejects some valid syntax, such as
  `export type * from` and `in out` type parameters.
- `Resolver` wants every file of the repository, and `tsconfigs` from `ts_graph.load_tsconfigs(root, rels)`. `resolve` can return a `.js` or
  `.json` file. `targets` shows where an unresolved import points.
- Each language is ranked on its own, with TypeScript scaled to match, because Python ranks must not change (BC-2).
- The map of this repository lists gaps on purpose: the sample projects hold a broken file and a missing alias.

## T3, runners and reports
- T16 uses `report_readers.collect(runner, calls, exits, root, skips)`, not `read` and `merge` directly. The caller deletes `Call.report`, makes its
  folder and passes only that runner's ids as skips. `Call.env` must reach the process, and `tools/pytest_plugin` must be importable there.
- `parsedCounts` is true when at least one runner gave counts. `--command` beside `--runners` runs too and must pass.
- With `-x` or `--bail`, tests that never ran are missing or shown as skipped. `judge` must not let an expected-to-fix test pass because of that.
- A file that fails while loading is a `ReportError`, even when other tests fail by name.

## T1, process, path and Git foundation
- `read_in`, `write_in` and `remove_in` refuse a link at every level, also above `root`. So paths in the record have their links resolved once, at
  `begin`. `read_in` and `remove_in` raise `FileNotFoundError` for a missing name; `write_in` makes missing folders.
- `git()`: the command comes first, never an option. `env` only adds variables, and of `GIT_*` only the index file, identity and dates.
  A worktree path must have its links resolved.
- `is_rebuildable(ignored=...)` wants Git's list of ignored paths with whole folders (`--directory`). `contained(links=...)` wants the recorded map.
- `prove_writable(repo, deps.token(4))`. `packages.python` is the environment folder, not the program.
- `own_environment(..., temp_dirs=deps.temp_dirs)`: T20 has to pass it (AM-43). The compaction hook (T15) passes `krun_env.DEFAULT_DEPS.temp_dirs`.
- `krun_testkit`: `make_repo`, `make_deps`, `fake_codex`, `codex_calls`, `plain_git`. For the probe, `fake_codex` prints one JSON object with
  `main`, `sibling`, `common` and `internet`, each `"refused"` or `"allowed"`; `internet` is null when the session may use the network (AM-104). T7's
  `--probe` prints the same shape.
- LFS: `vet_settings` refuses configured LFS filters without a `git-lfs` program, also when the project uses no LFS (L31). T20 and T24 explain it.
- `scan_nested` finds a nested `.git`, not an entry of mode `160000` that is already staged. T19 checks that.

## T9, Codex workers from Claude Code
- T22: pass a Codex role's model to `build_brief` as `kata.config` states it, not as `resolve_roles` returns it. For a Claude host `resolve_roles`
  still turns `anchor-1` into a Claude model id (BC-12), and Codex refuses that. The line references to `kata_dispatch.py` in the skill moved.
- `dispatch` raises `ValueError` for a Claude model before anything starts. An ignored setting is reported as `modelNote`.
- When Codex conducts, `resolve_roles` applies the same model rule and refuses every role on another platform.
- A program left behind by a worker that succeeded is not stopped (L38). `stop-check` (T11) has to find it.
- T21: the `roles` row of `protocol/config.md` should name `modelNote`, the refusals and the Claude model error. The `_subprocess_runner` row of
  `protocol/exec-safety.md` is still true; closed input, group stop and approval policy `never` can be added.

## T7, the sandbox
- Pass `deps=run.deps` to `confined` and `prove`; their default is the real runner. `ensure_proved` uses `run.deps` by itself.
- `confined` proves by itself when that is due, so no caller can skip it. Each call first runs `codex --version`; a proof adds one sandbox call.
- The root must be absolute, without links, with a `.git` entry, and must not contain `<main>` or `<common>`. A project place in
  `deps.temp_dirs` is not protected, and Kata says so.
- `notes=[]` collects the sentence about a sandbox that is weak or missing. T16 passes it on in its result.
- `record["sandbox"]` serves hooks and checks alike (AM-104).
- T17: a crash during a proof can leave `.kata-probe-<16 hex>/` beside the root, with at most one empty file. It is not a run item. `sweep` removes
  it when it holds nothing else, and names it otherwise.
- Tests with a fake `codex` put only the fake's folder on `PATH`. Otherwise the real program can start with the user's real settings.
- T21 states these limits: Linux and Windows are unverified. On Linux, `codex` may look for its sandbox helper on `PATH`; since AM-89 that has no project folder. On Windows a
  `codex.cmd` is refused, because it needs a shell outside the sandbox.

## T10, TypeScript contracts
- `surface_hash` and the import checks raise `ValueError` (`ParseFailed` is one). A missing grammar raises `ParserMissing`, a `RuntimeError`.
- T22, T24: contract authors write every type on exported values, and `index.ts` lies at the top of the contract folder. The grammar limits of T2 apply;
  a re-export with `with {...}` and `export import x = require()` fail too.
- `expand_ownership_paths` returns every file type and raises for an owned folder that has no files yet.
- `find_test_files` counts every `.py` file in a `tests` folder, as today's convention does. T26: for `noTests`, a list that holds only `conftest.py` and
  `__init__.py` files counts as no test files.
- Not seen by the import checks: names only in `vi.mock` or `jest.mock`, computed names, workspace packages imported by package name, and imports in
  `.vue` and `.svelte` files. The review looks at those (T21 states it).
- Fixtures below `tests/fixtures/ts/contracts/` must not hold the stub marker: the final stub scan would find it when Kata runs on itself.

## T6, record, states and plan
All operations:
- `move` and `ask` change memory only. `plan_item` and `set_item` save and fire `item-planned`, `item-created` and `remove-started`; do not fire those
  again. `add_result` fires nothing: T16 fires `check-recorded`. An exception that leaves `open_run` saves nothing, so an operation that parks a
  task and then refuses calls `run.save()` first.
- Hosts are `"codex"` and `"claude"`. A task that the record lacks is `not-started` (`task_state`).
- `INTENT.md` and `kata.config` lie at the top of `<main>` (AM-46). Use `INTENT_INPUT`, `CONFIG_INPUT` and `PLAN_INPUT` for the copies.

Moves (T11, T17, T19):
- A new attempt needs `branch`, `path`, `base` and `worker`; from `unverified` the old stop must be in `SETTLED`; the retry of a repair carries `repair`.
- `move(..., "running")` without `attempt` resets `stop` and is refused in another session. Park with `ask(run, "task", ...)`.
- After a refused commit T19 moves the task to `unverified` (AM-45) and clears the attempt's `tree` and `result`, which no longer hold.
- A contract commit leaves out tasks that never started, also ones parked from `not-started`.
- `resume` calls `move_lock` last. `open_run` does not check the host: T17 does, in `resume`, and T20, for every other operation.

Plans (T11, T16, T26): pass `codex_builds=run.record["codexBuilds"]`. Whether a `runner` is declared in `kata.config` is checked by T26.
`record["plan"]["sha256"]` is the hash of `<run>/inputs/PLAN.md`; change both together (T12, T19, T26).

Choices (T13, T26): save `startingCheck.failed` and `hooksAtStart.states` before asking. `accept_inputs` and `accept_main` (T12) may get `shown=None`;
they then refuse and return the difference and its hash.

`begin` (T20): `create_run` undoes nothing after an error; undo the items, then call `discard(run)`. To log a refused call, open with `write=False` and
call `log_action`. Exit 4 for an unwritable `<common>` can already come from `open_run`. Without a session id, `preflight` says that two sessions cannot
be told apart (AM-46).

`krun_runkit.make_run(...)` returns `Made(repo, commit, run)`; `worktree=True` also makes the integration worktree.

## T8, sessions, stopped workers and push block
- T11, T17: `stop_status(wt, turn_ended=..., launched=read_launched(wt), since=<start of the run's first session>)`. It never raises. `find_users` raises
  `CannotInspect` when its answer is incomplete; a removal then keeps the worktree. `find_elsewhere` is for information only.
- A desktop app or editor that refreshes its Git view can be found for a moment, and a busy machine can make the list incomplete. T11 repeats an
  `unconfirmed` check up to twice, 2 seconds apart with `deps.sleep`, only when the turn has ended, and reports the last answer.
- After a crash `remove(repo, planned(repo, run_id))` removes a leftover push block without its record (T17).
- T20: ask `obstacle` before the `push-hook` question. `approval_status` does not judge the sandbox mode; T20 compares `sandbox_mode` with
  `workspace-write`. `operator-stated` without problems means that the record could not be read.
- A sprint series is one run with one lock (L6), so its push block stays the same one until the final sprint.
- T15: a worker starts the launcher from inside its worktree. Its own exit codes are 2, 125 and 127.
- Live tests: the field names `turn_context`, `approval_policy`, `approvals_reviewer` and `sandbox_policy`, and the reviewer value for automatic approval, come
  from the program's text and not from a real record. A wrong name gives `unknown` and `operator-stated`, never `matches`.
- Not run for real: Linux and Windows.

## T15, installed set and Codex adapter
- `install_set.build(..., program_dirs=None)`: `None` keeps the recorded folders. It writes `current.json` last: `{platform: {commit, path, manifestSha256,
  python, programDirs}}`. `commit` is the full id. An intact set of the same commit is used again, a damaged one is replaced as a whole.
- T18: uninstall also removes `sets/.building-*`, `sets/.replaced-*`, `.source-*` and the platform's entry in `current.json`. Only `altered` and `foreign`
  findings need the operator; an install puts `missing` and `stale` right. It must remove `stale` names that the new set no longer has, otherwise they
  drop out of the record and stay behind. The adapter README names `sh install.sh --platform codex` and `kata_install.py --install-hooks --platform codex`.
- T20, the check in `krun.py` before anything else is imported: `kata-set.json` lists every file and link except itself, also in `venv/`, with forward
  slashes. A file's value is the SHA-256 of its bytes, a link's value that of `link:<target>`; no link is followed. Compare the manifest with
  `manifestSha256` too. The host folder comes from `hostDir` in `host-codex.json`. `test_codex_bindings.py` checks BINDINGS.md against the real parser.
- T17: a hooks-seen file is `{at, event, session}` and is named by the `session_id` of the hook's input. Whether that equals `CODEX_THREAD_ID` was not
  observed. If it differs, `status` says "not seen", which is the safe direction. Live test.
- T22: a question is recorded with `question` and `answer`, and a choice in addition with `choice`.
- `uv` settings files are ignored during the build, so a proxy or certificate that is set only there has no effect. Environment variables do.
- Not run for real: Windows, Linux, and any hook in a real Codex session.

## T14, part: where modules load from
- Only `krun_packages.import_origins` is built. Installing, `base_pythons` and `lockfiles` wait for the operator's answer on package installs.
- T26: pass `deps=run.deps` and an `env` from `check_env`. One call covers one environment, so runners with different environments need one call each.
- Codes: `origin-outside` (module, place), `module-not-found` (module, file), `no-environment` (all modules), `origins-unknown` (a failed look-up, never a pass).
- A flat project without `pyproject.toml` gets no environment from `check_env`, so its top-level packages give `no-environment`. T26 asks; it does not guess.
- `tests`, `docs` and `examples` folders without `__init__.py` do not count. A package that changes its own search path when it is imported is not seen.
- Conductor corrections after the build: AM-49 (in `krun_env.source_folders`) and AM-50.

## T13, project hooks and waivers
- T19: call `changed_hooks` before `run_hooks`, which does not do it. `core.hooksPath` in its list means that the setting changed. `attempt` is `"T1#2"`,
  `message_file` lies directly in `<run>/messages/`, `tree` is the index's `write-tree`. When the steps repeat, start again from the original message,
  otherwise a hook that adds a line adds it twice. List the commit under each name in `HookResult.waived`. Check for a linked `.kata` also without a message hook.
- T20: call `save_hooks` only when Codex builds; its refusals (`hook-folder-link`, `hook-folder-too-wide`, `hook-folder-submodule`, `unreadable-hooks`) would
  otherwise stop a run of Claude Code alone. It and `test_hooks` change `run.record` but do not save.
- T26: save before raising `skip_question`. The staged samples stay in the throwaway worktree. Show `noSample`.
- T16: hook results have `level: "hook"` and no `tests`; `check-recorded` is not fired for them.
- Confirmed readings: a hook that is itself a link is recorded and not followed, so it fails the start test and the operator stops or skips it (known limit,
  for the closeout report); another task's hook file may differ only as in the commit that the worktree started from; a changed right to execute is a
  changed hook; the loss of Kata's push block never stops a commit; Husky without its generated `_` folder fails; a `__pycache__` that a helper creates in the
  hook folder blocks the next commit from that worktree and is named.
- Not run for real: hooks on Linux and Windows.

## Load on the machine
- Tests wait by themselves while the machine is busy or warm (`tools/tests/kata_limits.py`, AGENTS.md). Builders run only the tests of their files; the
  conductor runs `python tests/run_all.py` after a merge. A script with planted breaks reuses its scratch folder and runs at most two at a time.

## T12, fingerprints and the safety copy
- `settle(run, n)` closes a fingerprint: for `op_verdict` (T16) and `op_fingerprint` only. `void(run, n)` is for `resume` (T17). Nothing else sets the state.
- `then` is `accept`, `again`, `operator`, `stop` or `park`. After `stop` the question of scope `run` is recorded already. For `park` the conductor asks with
  `question --scope task`. `take` refuses until the `stop` question is answered; in an unattended run other tasks can still go on.
- T11: restore the integration worktree first, then `restore_evidence(run, n)`, which confirms both and refuses with `not-restored`.
- T17: remove the safety copy only when `changed_since_copy(run)` is empty.
- T19: `accept_main(run, compare_main(run).sha256)` makes a new comparison point when nobody can answer. Pass on `Difference.notes`. A `contract` commit leaves
  `<run>/inputs/PLAN.md` and `plan.sha256` alone (AM-51).
- T20: the order in `begin` around `measure_main`, `copy_main` and the two questions is at the top of `krun_fingerprint.py`.
- T22: the evaluator reads the plan in the integration worktree, at `plan.commit` (AM-51). Do not run `integration-check` while a researcher works: it rewrites
  evidence and voids that result.
- Confirmed readings: D6 decides A6.6 (a clean merge alone matches); a lockfile or plan changed in the integration worktree counts as an input too.
- Known limits for the closeout report: ignored lockfiles are not covered; `.git` contents of nested repositories are not hashed; not run on Linux or Windows.
- Conductor correction: `krun_env.is_rebuildable` and `source_folders` no longer fail on a folder that cannot be read.

## T18, installer and bootstraps
- Codex is installed by the command line only (`main`, with `--git-sha` and `--set-source` from the scripts). `install("codex")` as a library call returns
  `ok: False` and names the command. Codex result keys: `set`, `commands`, `findings` (`{path, kind}`). Exit 5 also means changed or foreign Codex skills.
- Codex uninstall refuses while Kata's Codex hooks still use the copy, and names the command that removes them.
- `--host-dir H` stands for the home folder on Codex: skills in `H/.agents/skills`, hooks in `H/.codex/hooks.json`.
- Claude Code through the scripts also gets a copy, for `krun` only. A new clone has no `tools/.venv`: the skills are installed, and the last note says that
  worktrees cannot be created until `uv sync --frozen --project "<home>/tools"` and the named install command were run.
- T21: `docs/SETUP.md` still calls Codex best-effort and names `~/.codex/skills/`. It must also describe the new-clone case above.
- Confirmed readings: a stopped install puts `current.json` back; a plain engine call for Claude says nothing about `krun`, because a golden test pins that output.
- Not run: the `.ps1` files (compared as text only), and the scripts' fallback to `python3` or `python` without `uv`. Not tested: Kiro installed into the same
  `.agents/skills` folder after Codex, which would point the links at the checkout again.

## T11, worktrees, starting, stopping, merging
- `create_integration(run, *, worktree_root=None)` (T20). Task worktrees are made beside the integration worktree. If undoing a failed one cannot delete the
  folder, the folder stays and is only reported.
- **T17, after a crash.** Start: the attempt is `running` before anything is made; settle it with `stop-check`, then `--retry`, which gets a free name. Merge: at
  `merge-started` and `merge-made` the record is unchanged; use `abort_merge(run)`, or `record_merge(run, task, commit)` and `save`. `create_integration`:
  `integration.path` stays set and the items stay `planned`.
- **T17, removing.** `remove(run, item) -> Removal(removed, why, size, undeclared)` hands throwaway items to `remove_throwaway`. Kept items keep their state, so
  sweep marks them `kept`. "an earlier removal deleted only a part of it" is the case that sweep finishes (L19). `undeclared` goes to the closeout report (L20).
- Kata's own files (`.kata/**` without `uv-cache` and `copies`, an untracked `kata.graph.json`) go to `<run>/diffs/worktree-<item id>/` before a removal.
- **T16, T26.** `throwaway(run, name, commit)` is a context manager and saves the record. When it cannot delete the folder it does not raise; the item stays
  `removing` and the next call is refused with `throwaway-exists`.
- **T20.** `task-start` returns `commit: None` and `files: []`. `stop-check` exits 1 when unconfirmed. `restore-integration` exits 1 when something still differs
  (`left`: by `integration` and `fingerprint`), and takes only a void fingerprint.
- Confirmed readings: `codex-exec` is refused in a run begun without Codex workers; while the check is `failed`, `--retry` of a repair is allowed (L7).
- Conductor correction: `restore-integration --fingerprint` compared a closed fingerprint, which T12 refuses. The tests now use T12's module, not a stand-in.

## T21, protocol, validator pins and documentation
- Status texts say "built, not yet verified". After the live acceptance runs (PLAN section 9) change them together with `STATUS` in `test_text_docs.py`. If the
  run ends before that, "built" must still be true of every listed part.
- T22 to T24: `protocol/state.md` §The run record and `protocol/handoff.md` §Where to find the handoff are the places to point to.
- T23: `docs/DESIGN.md` names the new closeout places already; the closeout skill still writes to `.kata/`.
- Confirmed: the dated history section "Multi-model layer" in `CONTEXT.md` stays as it is; claims in `AGENTS.md` and `README.md` that Kata works on Codex are gone.
- Seen, not part of this run's plan: Claude Code's pre-compact hook looks only at `.planning/HANDOFF.md` in the current checkout, the session-start hook at the
  newest run first. Named in the closeout report.
- Conductor note: a merge command must stop on a failed test. One merge (T11) went through with a failing new test, because a pipe hid the exit code. Corrected
  in the next commit, before anything was built on it.

## T14 and T4 step 6, package installs
- `op_install_packages(run, args)`: `args.task`, `args.approved` (None or text). Exit 3 with code `install-packages` or `package-scripts`; exit 1 with `failed`
  and `output`; success gives `task, set, python, links, files, commit`.
- The words of the answer are not interpreted. T22: the conductor passes `--approved` only for a yes, and repeats the call after each question.
- T16: worktrees link from `packages.set`, or `<main>` when it is None. T17 (`close`): items of type `packages`, one per numbered folder; older sets stay until
  `close`, because other worktrees may link to them. T20: `base_pythons(main, deps)`. T26: `packages.python` is the environment folder.
- Known limits for the closeout report: no install with a real download was run; nothing on Windows (`npm.cmd`) or Linux; extras and other groups of `uv` are left
  out; private indexes with a login are not supported; with several `uv` indexes an install can fail, because `uv` takes the first index that has a package, and
  the weaker setting is not used on purpose. A worker without network cannot refresh a lockfile itself; the operator does that, or approves network for it.
- Conductor addition: refused while a fingerprint is open (AM-55).

## T17, cleanup, closing and resuming
- **T20:** call `krun_resume.require_agreement(run)` before `op_task_start` (`resume-needed`), and `require_host(record, environ)` before every operation on a run. For a
  `no-run` refusal in `status` or `resume` answer with `no_record(repo, run_id, host)`. `resume` from another session without the answer raises
  `Question("confirm-resume")`; pass `operator_confirms=None` when the option is missing. `data["commit"]` of `resume` goes to the action log.
- **T19:** store each commit message in `<run>/messages/` before committing, and update the record for `contract` as `_adopt_kind_commit` does: `plan.commit`,
  not `plan.sha256` or `inputs/PLAN.md` (AM-51, AM-57).
- **T23:** `sweep.json` is a list, one entry per sweep: `removed`, `kept`, `unexplained`, `branches`; `close` adds `references`, `pushBlock`, `safetyCopy`, `lock`,
  `incomplete`; `close-old` adds `processCheck` and `confirmed`. `undeclared` in a removed entry is the L20 list.
- Exit 5 only for something the record does not explain and for a step that failed. A thing kept with a reason exits 0; changed references are flagged.
- Confirmed readings: checked work whose worktree is gone goes back to `unverified`; a run whose `begin` was killed before the integration worktree existed is
  closed and begun again; a benchmark copy may not hold tracked files of the project; the session entry has `confirmed` and `processCheck`.
- Known limits: not run on Windows or Linux. Where the host gives no session id, `--continue` after a resume is not refused, because two missing ids are equal;
  both hosts give one. `test_krun_sweep.py` and `test_krun_resume.py` import the kit of `test_krun_worktree.py`.
- Conductor correction: AM-56.

## T16, running and judging checks
- `prepared(run, name, commit, *, notes=None)` is a context manager that gives the folder. `run_check(run, level, *, task, fingerprint, root, select, notes)` stores and
  judges a result; it moves no task and writes no evidence. It does not look at the state of the task: `task-commit` (T19) does.
- `tree_of(run, worktree, extra=()) -> str` is the tree id of the present files, without touching the worktree's index. `extra` adds ignored files. The `tree` of a task
  check is taken **before** the check runs, so T19 compares it again before the commit.
- Operations take a `Namespace`: `op_integration_check` (nothing), `op_check` (`level, fingerprint, select`: list or None), `op_verdict` (`fingerprint, evaluator, unverified`: list
  or None), `op_record_check` (`level, result, task, fingerprint`). Exit 0 only for `PASS`; `void`, `NEEDS_WORK` and `UNVERIFIED` give 1.
- `record-check --level task` for a Codex worker in a run that Claude Code conducts keeps the result, and the task stays `unverified` until `task-commit`.
- An evaluation check also takes a red-team fingerprint; `verdict` takes only the evaluator's.
- **T22, T23:** a criterion that only a skipped test covers must be given with `--unverified`; Kata cannot know which test covers what. See AM-58 for the exit code in `RESULT.json`.
- Known limits: not run on Windows. Jest was not run. Vitest ran with a stand-in for the sandbox. If two pytest runners list the same id, a skip applies to both.
- Conductor correction: AM-59, second part (test first; it failed with `PASS` before the fix).

## T26, the start of a run
- `op_start_checks(run, args) -> OpResult` with `args.plan` and `args.scan` (text or None). `data`: `plan`, `startingCheck`, `hooks`, `commit: None`, `files: []`. Notes of a question or
  refusal are appended to its text.
- Questions (exit 3): `starting-check-failed` (`stop`, `skip <id>`, `expect-fix <id>` only when `fixes_tests` names it), `import-origins` (`stop`, `check again`: the operator repairs the
  environment, no choice exists), `scan-required` (edit `kata.config`, then `choice accept-inputs --shown`), `signing-failed` (`choice --kind unsigned`), `hook-not-passed`
  (`choice --kind skip-hook --scope run`).
- Own refusals: `already-frozen`, `question-open`, `outside-project`, `plan-missing`, `unknown-runner`, `bad-config`, `plan-owns-hook-files`, `leftover-files`, `bad-git-setting`.
- `startingCheck.scan` is `passed`, `failed`, `not done` or `not configured`, and null when Claude Code conducts. The scan is stored as a result of level `scan`.
- **T22:** record the answer to a `krun question` before the repeat. Give the same `--scan` each time. "Stop" means `krun close`.
- Confirmed readings: a changed plan drops only `expect-fix` choices; a tracked file that the tests change is a note; origins are checked for declared runners or the baseline gate, not
  for environments that only `verify` commands use.
- Known limits: where Kata finds no Python, TypeScript or JavaScript test files (Go, Rust), no starting check runs, and a broken baseline appears only at integration; a note says so.
  A flat Python project without `pyproject.toml` cannot pass the origins question until it has one and a `.venv`. Signing was tested with a stand-in for GnuPG. A hard kill during
  a check leaves the recorded worktree, and the next call names `sweep`. Not run on Windows or Linux.
- Conductor corrections: AM-61; `status` and `resume` now name `--scan`.
- Tests with the real sandbox share `<checkout>/.kata` as their ground. They must not delete that folder: in parallel another one may be using it (found in a full run, fixed in five files).

## T19, the commit path
- `op_task_commit(run, args)`: `task`, `file` (list), `message` (the text, not a path). `data`: `task, attempt, state, commit, files, result, hooks[{id, hook, state}]`. `result` is the summary of the
  check, or only its number when Claude Code registered it. A failed check gives exit 1 with `commit` null.
- `op_commit(run, args)`: `kind`, `file` (list or None), `from_main` (list or None), `message`. `data`: `kind, commit, files, invalidated, hooks`.
- `op_record_commit(run, args)`: `kind`, `commit` (full id), `task` (only for the kind `task`, otherwise None). `data`: `kind, task, state, commit, files, invalidated`.
- Questions when attended (exit 3): `main-changed`, `hook-not-passed`. Unattended a task is parked (exit 2); `contract` and `closeout` are refused; a failed hook on `freeze` stays a question.
- **T22, T23, for the texts:**
  - A `contract` message has `Kata-Supersede: <contract>@<hash>` once and one `Kata-Invalidated: <task>` line for each task. Kata adds `Kata-Run`, `Kata-Kind` and `Kata-Attempt`.
  - Order for a Claude worker: it commits, then `task-stopped`, `record-check --level task`, `record-commit --kind task`. For Codex workers of Claude Code an ignored file is staged
    (`git add -f`) before `record-check`.
  - The telemetry row needs a question of scope `run` that names `.planning/telemetry-ledger.md`, answered with `approve`.
  - Kata does not check quoted operator answers in closeout files. The text has to say which may be there (L17).
- `krun_resume._adopt_kind_commit` reads the plan with `codex_builds=True`. That is right: it only sees runs in which Codex builds. An ignored `kata.config` is an input, and its live
  file is never used (B-B6), so an edit does not stop a commit.
- Known limits: hooks and checks ran with the stand-in for the sandbox in these tests; signing with a real key and a file system that respects letter case were not tried.
- Conductor correction: AM-63, test first, also for a killed one.

## T20, the `krun` command
- Start: `<set>/venv/bin/python -I -S -B <set>/tools/krun.py <operation> --repo <main> --run <run-id> ...`. `verify-install`, `preflight` and `begin` take no `--run`. `krun.operations()` gives
  every operation with its options. Options cannot be shortened. A value that starts with `-` is written `--answer=-no`. Options for several values take them after one name, or repeat it.
- Answer: one JSON line with `op, ok, exit, runId, data, refusal {code, message, items}, question {code, text, options, items}, notes`. Exit: 0 done, 1 done with a failure as result, 2 refused,
  3 question, 4 Git cannot be written, 5 unexplained leftovers, 6 the installed copy or skills are altered or missing, 70 unexpected error.
- `begin --host --slug --start-commit --approval automatic|on-the-spot (--attended | --unattended) --push-block yes|no [--goal-paused] [--codex-builds] [--add-ignore-line] [--worktree-root]
  [--accept <code>=<answer>]...`. On Codex `--goal-paused` is required and `--worktree-root` refused. Codes: `copy-size`, `uncovered-folder`, `sandbox-mode`, `push-hook`.
- **T22 to T24:** after a question of `begin` call it again with `--accept <code>="<the operator's words>"`; when the operator says stop, do not. Codex conducts with `commit` and `task-commit`;
  Claude Code commits with Git and registers with `record-commit`. `test_codex_bindings.py` fails on an operation or option in a text that `krun` does not have.
- Known limits: only macOS was run. In the tests with real processes `begin` ran only for Claude Code; for Codex they reach `preflight` and exit 6, and the live acceptance has to show `begin`. A program
  that changes the installed copy between the comparison and the import is not noticed. The tests with a real copy need `uv` and its cache.
- Where the host gives no session id, see T17.
- Conductor correction: AM-67, first sentence.

## Sprint series in one run (AM-68, conductor)
- Reported by T24. `krun_worktree._plan(run)` gives the current plan together with the tasks of earlier sprints; its `path`, `commit` and `sha256` are the current plan's. `_plans(run)` gives each one.
  `krun_resume.follow_freeze` is the only place where a freeze commit changes the plan in the record. `krun_record.last_verdict(run)` is the kept result.
- Tests: `test_krun_sprints.py`. Known limits: the tests expected to be fixed (`fixes_tests`) have no effect in a later sprint; in an unattended series a hook that fails only for a file type of a
  later sprint stops the series, because no new waiver is accepted; a contract of an earlier sprint can change only through a contract commit, which does not start earlier sprints' tasks again.

## T22 to T24, the texts
- The tests check order, place, field names and that `krun`'s parser takes each call. They do not show that a session follows the text; only the live acceptance does.
- Claude Code with Codex workers was not walked through from start to end. `krun commit` has no kind for the test suite that a debug run leaves; the text uses an ordinary, approved commit after the closeout commit.
- The final security scan of the finished work has no `krun` operation. On Codex the evaluator runs it.
- Conductor corrections: the texts on sprint series and on the kept verdict (AM-68, AM-69), the order of an install in `BINDINGS.md`, two places in `CONTEXT.md` and `BRAND.md`.

## T25, the whole flow
- `test_krun_flow.py` drives `krun.main` from `preflight` to `close` on both hosts and kills it with SIGKILL at every kind of fault point. It takes about four minutes. After a kill a scripted conductor follows
  the texts of `status` and `resume` word for word, half of the time as another session.
- It found six wrong step texts (AM-71). Four more breaks were planted in copies, and it caught them.
- Limits: workers, `codex` and its sandbox are stand-ins, and so is the list of running programs. A kill between making a thing and recording it is only tried for the merge.
- Speed: `krun_env.program_path` looks at every folder of `PATH` for each Git call. With a long `PATH` that is about a quarter of the time of a call. Not changed.

## Review of the finished build (AM-72 to AM-84, conductor)
- Four independent reviewers read the merged work: the run state, what can get into a commit, the instructions with the installer and TypeScript, and the twelve criteria. They found three blockers, all of them in ordinary
  situations: work on a contract that was already merged (AM-72), a plan that was committed before the run (AM-75), and settings written into the installed copy (AM-76).
- Every finding was reproduced by a failing test before it was fixed, except the texts and AM-83's corrections of this design. 
- Left as known limits: an absolute link that leads out of the project can only be deleted by a task; a line of a commit message that starts with `kata-` in any letter case is refused unless it is one of Kata's own; a rename that
  changes only letter case, made by an evaluator, is not detected on a file system that ignores it; an answer like "maybe" is stored by `krun answer` as it is, so the text tells the conductor to ask again first.
- TypeScript (AM-84): gates call `contract_edges.script_imports`, not the one of `ts_surface`, which gives only the first meaning of an import. Still passed in silence: aliases that only `vite.config`, Jest or `imports` in
  `package.json` define, `jsconfig.json`, a workspace package imported by its declared name, and a `tsconfig.json` that is a link out of the repository. The layouts were tested as samples, not against TypeScript's compiler.

## Live trials (AM-85 to AM-87, conductor)
- The first runs that Codex conducted, in the CLI and in the app, showed what stand-ins had not. An interrupted worker left an empty worktree that stayed for good (AM-85). In the app `python` was not on `PATH` (AM-86):
  the CLI trials had passed only because the script that started them put the project's `.venv` on `PATH`, as an activated terminal does. The hooks were tried in a project without Kata (AM-87).
- The app did not take `approvals_reviewer` from the project's `.codex/config.toml`. Kata refused the unattended run, as L35 says. After the operator chose "Approve for me" in the same chat, the same request was accepted.

## Live acceptance, finished (conductor)
- All rows Live-1 to Live-7 were run on the surfaces the plan names, with Codex 0.180.0-alpha.5.1 on macOS. The results were read from the run record and Git; `adapters/codex/README.md` names what was
  only seen on the screen. The table is in `adapters/codex/README.md`. The app trials
  after AM-87 found no further defect. A compaction of the conductor's own Claude Code session did (AM-88): both hooks looked only in the session's exact folder. The texts now say "verified on macOS in small trials"; `test_text_docs.py` refuses any wider claim.
- Differences from the plan: the app session of Live-3 was ended by stopping it and opening a new chat, not by closing the window. In Live-2 Codex noticed the conflict with `README.md` itself, so a second trial forced the
  refusal. In the app, the refused commit of Live-4 was tried in a run of its own. For Live-7 the altered file was put back byte for byte and `verify-install` passed; it was not reinstalled.
- Builds: the `codex exec` run and the CLI trials Live-1, 1b, 1c, 2, the session end of Live-3, and Live-4 used `48574b6`. The later CLI trials and the app trials used `52a71c3`, except the first app run, which was stopped at its
  starting check and led to AM-86. Until the closeout no complete run had used AM-89.
- A9.3 was not run as written, in `P1`: the `claude` command on this Mac is not signed in. In a Claude Code session of the desktop app, on this repository, the session-start hook told the session after a compaction to go to the
  handoff while the session was in the top folder. In the subfolder `tools` it said that there is none (AM-88). The corrected hook was only run by hand. `/kata-status` handed over to `kata-board`; there was no board to show.
- AM-89 came from the final evaluation, not from a trial. By design no project folder is on the `PATH` of `codex` itself any more. What it looks up on Linux was not observed. On Windows the `PATH` is passed on as before.
- Known limit: the Git guard hook of Claude Code does not resolve shell variables in a path (`git -C "$dir" commit`), so it does not notice a commit to `main` that is written that way.
- The base was looked up again after the trials (L45): `origin/master` is still `b09dd90`.

## After the closeout: first run of CI, first real project (conductor)
- **`ruff`:** nine points of style, settled.
- **Linux:** 8,775 tests passed, one failed. The runner has Git LFS in its system settings, which Kata reports too. The test expected only its own setting.
- **Windows:** 267 failed and 3 errors, 7,386 passed. 258 had one cause: a test helper wrote over the `.git` file of a worktree, which Git hides there. Most of the others were expectations about spelling, separators and the names of
  errors. One was a fault in Kata, how it finds the Python behind an environment (AM-90). The 258 tests got past this cause in the next run.
- **Second run:** Linux passed whole, 8,777 tests and the two integration tests. On Windows 194 failed and one error, all in tests that work in a copy of a prepared run. Git writes a path
  with "/" there and JSON doubles each "\\", so the copies still named their model. The five helpers that made such copies are now one, which knows all three spellings.
- **Third run, Windows:** the 98 tests of `krun_sweep` and `krun_resume` that had failed passed. Two tests of `krun_worktree` failed on how they compare a path. Then the run ended without a summary: `tests/kata_limits.py`
  stops a test process after 1,800 seconds, and with those tests at work the whole run needs longer there. The limit now counts for one test, not for all together. The message names the test, and pytest no longer hides it.
- **Coverage on Windows** was 84 percent in the second run, below the floor of 90. About 1,140 tests are skipped there by design (a POSIX shell, a stand-in for `codex` that is a shell script), so `krun_start`, `krun_commit`,
  `krun_checks` and `krun` are hardly run.
- **Fourth run:** Linux passed whole. On Windows 7,658 tests passed, 1,142 were skipped and none failed, in 42 minutes. The check stayed red only for coverage, 85 percent. The operator then decided: the floor stays 90 on
  Linux and is 80 on Windows (`ci.yml`). The integration step on Windows had not run by then, because it follows the coverage check. Those four files stay hardly tested on Windows, and Windows stays unverified.
- **A real project:** a small calculator for macOS, conducted in the Codex app with build `5bf1659`, unattended, from `kata-initiate` to `krun close` in ten minutes with one message at the start. Three tasks at the same time, four merges,
  one of them the repair of a fault that the review had found. Verdict `UNVERIFIED`, because two criteria need a window. The self-test in a real window passed afterwards.
  **But the window was blank.** The first look at it showed that Tk had lost its only drawing. The self-test that the plan had asked for reads the text of the canvas, not the screen, so it could not notice. `UNVERIFIED` was the
  right verdict. The conductor fixed it by hand, outside the run. Lesson for planning and evaluation, not built: a criterion about what a person sees needs a picture or a person, not a program's report about itself.
- One thing to know from it: after the closeout Codex switched the main checkout to the integration branch. Its instructions asked only to leave the work there. `krun` had no part in it.
- **Before the first real run on Windows:** five reviewers read one stage each of the way from the installer to the closeout, against the source of Codex, pytest and Python. None of them had Windows. They found what CI could not show: the
  test repositories there switch `core.autocrlf` off, and the tests that run `codex` are skipped. Fixed: AM-91 to AM-103, tests first. The worst ones: a plan with Windows line ends could never be frozen, text commands lost their quotes, and an older
  `codex` on `PATH` won over the one that the operator had named.
- **Known limits on Windows, not fixed:** the `unelevated` sandbox of Codex lets connections out, which Kata says and accepts (AM-104). With `mxc`, tried by hand on Windows 11 build 26200.10253 and Codex 0.180.0-alpha.5.1, a connection and a write outside the folder were refused. `elevated`
  and the profile for full access were not tried there. Links to Node packages need Developer Mode. A pytest
  below a subfolder makes its own `.pytest_cache`, which Kata may be unable to delete. After a void evaluation a document can come back with other line ends and be refused as `not-restored`. A scanner that is missing is reported as failed.
- **Kata follows the sandbox of the platform (D41, AM-104).** Tried on macOS with Codex 0.180.0-alpha.5.1 before the change: `codex sandbox` without a named profile ignores `sandbox_mode` and refuses even writes in the
  project, so the setting has to be read from the session's record and passed on. `-P :workspace` ignores `network_access`, and a profile that extends it with `network.enabled=true` allows the internet and this machine. The
  tests with the real program go through each setting.
  A review of the first version found that it passed on only the mode, the network and the opened folders. A session with closed temporary folders or a denied folder would have given its checks more than it had itself. Codex writes the full
  rules into `permission_profile` of the same record entry, and Kata now passes them on.
  A second review found that this was still not enough (AM-105): the mode came from Codex's word for it, rules were moved to the worktree by comparing text, names with brackets lost their rules, and the test of the
  sandbox never tried a closed place, so all of that was stored as shown. The rights are now worked out from the rules alone. Tried with the real program: a denied name can be written as `[[]` for `[`, while read-only
  and opened places cannot. The reviewer also read in Codex's public source that a newer build may write only `permission_profile`. The program of the app still writes both; no such record was seen.
  A recheck closed the rest: two rules for one place, one place under two names, a fuller form of the rules that Kata does not know, and a project below a closed folder. A test now draws 400 sessions with random rules and compares
  what a check may do with what its session may do. The reading of a session was also tried over 260 real session records of one computer: no ordinary one gets a warning. On Windows and Linux only the usual setting can be expected to work as written; the others were not tried.
- **A real run with AM-104, macOS:** a unit converter for the command line, conducted by `codex exec` with build `336fe1f`, unattended, one message at the start, from `kata-initiate` to `krun close` in 14 minutes. Four tasks, two of them at the
  same time, seven merges. All 23 checks ran with the session's own setting, `workspace-write` without network, and the sandbox was shown to hold. `krun` refused nothing. The evaluator sent the work back once (long decimals were rounded twice), the
  final review found one more fault (a cut-off byte order mark was accepted), and both were repaired. The 128 tests also passed in a separate clone, and the examples of the brief were tried by hand. Verdict `UNVERIFIED`, because the brief asks for
  Windows too and the run was on macOS. The sweep kept one worktree with an uncommitted test and named it.
- **Two more real runs with build `336fe1f`, macOS, `codex exec`, unattended:** a small TypeScript library with Vitest and the TypeScript compiler as two runners, four tasks, 44 tests, verdict `PASS`, 8 minutes. And a comparison
  tool for INI files whose run was cut off: the whole process group of `codex` was killed while three workers were building, two of them with files that were not committed. `codex exec resume` with one plain sentence went on in the same
  session, `krun resume` found nothing to repair, the three workers finished their own files, each task was merged once, and the run closed with verdict `PASS` and 29 tests. Both results passed again in separate clones or by hand. A
  lost connection, and a closed window in the app or the interactive terminal, were not tried.
- **First real run on Claude Code, build `336fe1f`, macOS, unattended:** a Roman-numeral library and command, conducted by an agent that had only the brief and the installed skills. It went from initiation to `krun close`: two tasks,
  93 tests, verdict `PASS`, 50 minutes. The tests passed again in a separate clone. It needed six repairs. All but one came from one sentence that the run itself had locked, "No other exception leaves the two functions for any argument", which
  made evaluators hunt for hostile metaclasses. The same brief on Codex, build `8bff2dd`, took one attempt for each of three tasks, 68 tests, verdict `PASS`; that session had its shared temporary folder closed, and the record shows that the
  checks had it closed too. AM-106 holds what was fixed. A lesson for the grill: a locked absolute about unrealistic input costs more than the feature.
- **Found by that run, first left as it was, then fixed on the operator's word** ("make sure all errors are validated, fixed"): AM-109 (the texts) and AM-110 (the evidence). Each point was checked against the code or the governing rule first; two
  turned out not to be faults: `protocol/intent.md` already says what an absent vault means, and the evaluator's rules go by the kind of the project. No run has used the new texts for the authors of design and plan on Claude Code yet.
  **Left for the operator,** because they are policy: whether "execute" in the middle of a grill also skips the convergence check before the freeze (D153 says yes; D33 and `kata-design-doc` say no), and what makes a finding BLOCKER, MAJOR or MINOR.
  The start message of Claude Code was not touched, because BC-14 promises that it stays the same; it still points to the project's handoff when the task concerns another repository.
- **The stricter mutation proof (AM-110) found false proofs in Kata's own tests.** Three proofs had been green only because the file no longer parsed without the line: the guard against overwriting an open escalation, the guard for a blank run id, and the rule
  that refuses attribute access. Each line does matter, but the named test did not show it. The first two now name a test that does; the third test now looks at the reason of the refusal, because a later rule refuses the same input.
- **Two reviewers read this last part, one the code and one the texts.** They found no lost work and no leaked secret, and 30 points, 14 of them important. The worst: a file that could not be deleted stopped a whole sweep, a value that the operator happened to have too was
  still dropped, an old proof without the syntax check was still carried over, a clean commit was called changed because of Kata's own package link, the texts asked for test output that nobody keeps, and one command would have changed the installed copy. All 30 are
  settled, each fault in the code with a test that failed first. Known and left: a TypeScript or JavaScript mutant can count as parsed although the language refuses it, because the parser is more lenient.
- **First real run on Windows, build `8d1a421`, `codex exec`, unattended:** closed `INCOMPLETE` after 11 minutes with 0 of 5 tasks. It stopped as designed at `start-checks`, question `import-origins`. The cause was a fault of Kata: Codex there was set to
  `inherit = "core"` under `[shell_environment_policy]`, and `codex sandbox` drops what that leaves out, also `PYTHONPATH` and `UV_OFFLINE`. It was the same on macOS. AM-107 fixed it, and it was tried with the real program on macOS with `inherit` `core` and `none`,
  `exclude` and `set`. Beside the run, the rights of a check were compared with the session's on Windows for all five settings, and each was as expected. One difference: without network access a check can still connect to this machine there.
- **A closed terminal window, twice, build `b683928`, macOS, interactive `codex`:** two workers were building when the window went. With Codex as it starts by default, only the display ended; its background server and the workers went on, and `codex resume`
  showed the turn still running. With `--no-daemon` everything died within a second. One plain sentence after `codex resume` went on in the same session; Kata did not start a replacement until both workers had said that their programs were gone, and
  then built both tasks again in new worktrees. The unfinished file of the first attempt was still there, byte for byte. Both runs ended `PASS`, with 34 and 33 tests that passed again in fresh clones. Kata recognised the session by itself both times.
  Not tried: a reboot, and a window that closes during a merge or an evaluation. A new chat instead of `resume` was tried later, below. AM-108 holds the two faults that this test found, neither of them caused by the window.
- **Smoke checks of the flow, build `c5803de`, macOS, `codex exec`, unattended, one message each.** A script compared each run's record with its frozen plans: the order of the starts, the number of workers at once, the files of each task, the
  merges, the evaluations and the cleanup. The results were tested again in fresh clones and tried by hand.
  - *Eight tasks with a prescribed graph* (a small build tool): each task started only after the ones it needs, never more than three at once, each merged once, 72 tests, `PASS`, 16 minutes. The freeze commit was refused three times, because the documents
    lay in the top folder (AM-113).
  - *Existing code with a failing test and a wrong sentence in the brief:* the repair came first, then two tasks at once, then the command. The evaluator sent it back once, two repairs ran at once, 40 tests, `PASS`, 14 minutes. The first `begin` came before
    `INTENT.md` existed and was closed empty (AM-112).
  - *Killed while three tasks were built, then a new chat:* nothing went on running. The new chat found the run, built the three tasks again in new worktrees and kept the unfinished files of the old ones, 32 tests, `PASS`, 13 minutes in all.
  - *Three sprints with "go on while green":* three plans, eleven merges, both prescribed pairs ran at once, an evaluation, a review and a sweep for each sprint, 40 tests, `PASS`, 28 minutes. In sprint 1 the review found three faults in rare paths one after
    another. At the limit of two repairs the run made a diagnosis before the third.
  - *Debug mode, for the first time from start to end,* on a prepared project with four planted faults: all four were repaired, each with a test that had failed, and a fifth, real one that nobody had planted. A rule that nothing in the project proves was left
    alone and listed. 41 tests, `PASS`, 13 minutes. It showed the two faults of AM-114. It was not a real repository, so what the reports of debug mode say about themselves stays as it is.
  - *A job that cannot be done as asked:* one row of a signed price list contradicts the rule for the prices. The run found the row before it built anything, put the comparison into a task of its own and built the rest. Two repair rounds and a separate
    diagnosis changed nothing, so it parked that task and closed with `NEEDS_WORK`, 29 tests, 10 minutes. The list was unchanged, no row was skipped, and the lock and the push block stayed. A new chat then got the answer "a typing error, change this
    one value". It recorded the answer, closed the old run and started a second one from its finished work, because the frozen plan did not allow the change: one value changed, 42 of 42 rows, 31 tests, `PASS`, 6 minutes, nothing left behind but the kept test.
  - Seen in two of the six projects: the evaluator sent the work back over numbers with more than 4,300 digits. That is correct and of no use to anyone. It belongs to the open question of what makes a finding BLOCKER, MAJOR or MINOR.
- **Two more runs of that kind with build `9575c2d`,** which holds AM-111 to AM-114. *Debug mode with two faults in one file:* one task for both, each with its own proof and its own comparison, also for test names with blanks; three points that nothing proves were
  listed, 12 tests, `PASS`, 10 minutes. The design had again been copied to the top folder first; the refusal now said everything, and all texts name the place since. *A task that cannot be done, with two others behind it:* it was parked, neither of the two was
  started, the independent one was finished, `NEEDS_WORK`, 45 tests, 9 minutes. This run too repaired numbers with more than 4,300 digits, so that is three of eight projects.
- **First complete run on Windows, build `2a35f43`, Windows 11, `codex exec`, unattended, sandbox `mxc`, `inherit = "core"`:** the unit converter whose first run had stopped (above), in a new folder, from `kata-initiate` to `krun close` in 33 minutes. Five tasks,
  the independent one beside the first; each started only after the ones it needs. The evaluator passed it, the review found that extreme decimals became zero without a word, two repairs, four mutation proofs, 185 tests, which passed again in a separate clone.
  `develop` did not move, all worktrees and the push block are gone, nothing unexplained was left. The verdict is `UNVERIFIED` for one reason: its brief also asks for macOS. The report came from the session on that computer; its `record.json` was read in a
  condensed form. Seen on Windows only in `codex exec`: not the app, not the interactive CLI, no killed run and no replaced worker.
- **The same build on macOS, `codex exec`, unattended:** a small puzzle game for the terminal, two tasks and two repairs, 109 tests, `PASS`, 16 minutes. In a fresh clone the tests passed again, and 18 games of all six sizes were won by following only the hints.
  By mistake a second session was started in the same folder ten seconds later. It found the open run, changed nothing in it, wrote no code and said why it stopped. Its drafts of the plan stayed in the main folder. One of the two repairs was again about
  numbers with more than 4,300 digits: four of ten projects.
