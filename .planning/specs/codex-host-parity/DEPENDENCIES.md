# External dependencies: Codex host parity

Approved at the freeze, 2026-12-27 (`protocol/dependencies.md`). The parser is also in `kata.dependencies.json`.

## Needed, already on this computer

| Name | Version here | Used for | Status |
|---|---|---|---|
| Python | 3.13.18 (`tools/.venv`); project minimum 3.12 | Kata's tools and tests | installed |
| `tree-sitter-typescript` | 0.23.2 | TypeScript mapping (D14, D33) | approved and installed; the build adds the pin |
| `tree-sitter`, `tree-sitter-python` | 0.25.2, 0.25.0 | mapping | existing dependencies |
| `pyyaml`, `rich` | 6.0.3, 15.0.0 | existing tools | existing dependencies |
| `pytest`, `pytest-cov` | 9.0.3, 7.1.0 | tests | existing development dependencies |
| Git | 2.50.1 | worktrees, commits, hooks | installed |
| Codex CLI | 0.180.0-alpha.5.1, inside the ChatGPT app | Codex workers, `codex sandbox`, acceptance | installed; not on the search path |
| Codex app | the same ChatGPT app | app acceptance | installed |
| uv | 0.13.10 | tests of `uv` projects | installed; optional for users |
| Node.js | 26.13.1 | trying TypeScript fixtures | installed; optional for users |

Kata passes the sandbox setting of the Codex session on to `codex sandbox` (D41). It uses no experimental feature of Codex.

## Approved for a throwaway test project only

Vitest 5.1.2 and TypeScript 7.1.2, 38 packages, checksums enforced, package scripts off. They are not part of Kata.

## Would be useful, NOT approved

| Name | Why | Without it |
|---|---|---|
| `ruff` | the repository's style check | the style check is reported as not run |
| `jest` | a real Jest report for criterion 11 | Jest reports are checked against sample files only, and the PR says so |

Each needs its own approval, naming the exact version, before any download.
