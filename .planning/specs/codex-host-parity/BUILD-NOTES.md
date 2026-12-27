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
