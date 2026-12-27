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
  `main`, `sibling`, `common`, `internet`, `local` and `proxy`, each `"refused"` or `"allowed"`; `local` and `proxy` are null in strict. T7's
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
- `confined` proves by itself when that is due, so no caller can skip it. Each call first runs `codex --version`; a proof adds two sandbox calls.
- The root must be absolute, without links, with a `.git` entry, and must not contain `<main>` or `<common>`. Nothing runs when a project place lies
  in `deps.temp_dirs`.
- `notes=[]` collects the sentence about the fallback to strict. T16 passes it on in its result.
- `record["sandbox"]` is `{profile, codexVersion, codexFilesDigest}` and serves hooks and checks.
- T17: a crash during a proof can leave `.kata-probe-<16 hex>/` beside the root, with at most one empty file. It is not a run item. `sweep` removes
  it when it holds nothing else, and names it otherwise.
- Tests with a fake `codex` put only the fake's folder on `PATH`. Otherwise the real program can start with the user's real settings.
- T21 states these limits: Linux and Windows are unverified. On Linux, `codex` may look for its sandbox helper on the project's `PATH`. On Windows a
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
