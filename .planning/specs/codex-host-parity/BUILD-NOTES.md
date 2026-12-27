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
