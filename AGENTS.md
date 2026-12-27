# AGENTS.md — KataHarness

> **This is the canonical agent-instructions file.** It follows the cross-tool `AGENTS.md`
> industry convention, so Codex, Kiro, Quick (ACP) and any other AGENTS.md-aware agent can read
> it. `CLAUDE.md` is a thin pointer to this file — Claude Code is the *exception* to the
> standard, not the standard. Keep canonical guidance here; keep only Claude-specific notes in CLAUDE.md.

## What KataHarness is

A **tool-agnostic, iteratively-improved agent harness that one-shots complex tasks.** The loop:

```
GRILL (deep planning) → FREEZE (design doc + precise plan) → EXECUTE (distributed, plan-faithful)
  → EVALUATE (default-FAIL) → HANDOFF (two-way) → IMPROVE (kata)
```

The name is the method: **Kata = the Improvement Kata** — continuous, deliberate process improvement.
Every loop run is a kata; the harness improves *itself* via kata. We stand on Anthropic's
long-running-agent harness + the best of mattpocock/skills, GSD, BMAD, and DDD ubiquitous language.

## The Kata Loop

The **full loop** wraps the harness with a front half and back half, sequenced by the thin `kata-loop`
conductor. It is **optional** — absent the conductor, the direct one-shot harness run is unchanged (BC).

```
INITIATION          THE HARNESS              CLOSEOUT
kata-initiate  ──▶  kata-orchestrate    ──▶  kata-closeout ──┐
(intent→           (grill→freeze→exec→       (report+          │
frozen INTENT.md)   evaluate→handoff)         understand+      │
                                              human decision)  │
                                                               │
◀──────── loop-back (version-up: carry context) ◀─────────────┘
          build-new: fresh initiation (cold)
```

`kata-loop` composes three self-contained modules (each a `modules/<name>/` dir with its own `AGENTS.md`,
D91): **initiation** (`kata-initiate`), the **reused harness** (`kata-orchestrate` + the built loop),
and **closeout** (`kata-closeout` + `kata-understand`). On a "run again (version-up)" decision, the
loop-back re-enters `kata-initiate` carrying the prior run's context — new baseline SHA, understand-map,
lessons, and prior `INTENT.md` — so the next cycle starts informed. A platform may swap any module.

## Commands & run-shapes (Claude adapter)

`/kata` prints the index. `/kata-loop` → `kata-loop` (the full-cycle conductor: initiation → harness →
closeout → context-carrying loop-back); `/kata-start` → `kata-initiate` (the front door); `/kata-onboard`
onboards an existing repo (and is the on-ramp for **Debug Mode**); `/kata-resume`, `/kata-status`,
`/kata-validate`.

A run's **run-shape** is chosen at bootstrap (it pre-fills `mode`+`modules`+`target`): `individual` · `batch`
(best-of-N) · `version-up` (improve a repo that already ran the loop) · **`debug`** (systematically debug an
existing repo in confidence) · `advanced`. A **debug run** is filed as `kind: version-up` + `target.kind:
existing`; bootstrap sets `runShape: debug` + module `kata/module/debug`. To start one, ask for it at
`/kata-start` ("debug my repo") or use `/kata-onboard`.

## The spine (non-negotiable principles)

1. **The plan does not drift.** The orchestrator is the **plan-guardian**: it owns the frozen
   design doc + plan, task assignment, file-ownership partitioning, and gating. Worker/peer agents
   **execute against the frozen plan and communicate laterally — they never re-plan.** Discovered
   unknowns **escalate** to the orchestrator for a *deliberate* re-plan. Any drift signal → fall
   back to orchestrator-mediated execution.
2. **One-shot = no plan churn.** Deep plan up front → execute → eval → *targeted fix against the
   same plan*. Re-planning is an event, not a habit.
3. **Agnostic via adapters.** An agnostic **core** (protocol + file conventions + skills + planning
   engine + quality loop) plus thin **per-tool adapters** (`adapters/claude`, `codex`, `kiro`,
   `acp-quick`). Adapters normalize the two real cross-tool differences: **skill-definition format**
   and the **AGENTS.md vs CLAUDE.md** instruction-file standard. The Codex adapter is built, not yet verified
   on any surface: a Codex conductor starts at `adapters/codex/BINDINGS.md`; limits are in `docs/platforms/codex-cli.md`.
4. **Default-FAIL quality loop.** Nothing is "done" until evidence is *read* and passes:
   tests/lint/security green **+** a **fresh-context, no-write evaluator** returns PASS. (Anthropic.)
5. **Two-way, file-based handoff.** Handoffs flow both directions — session↔session, agent↔agent,
   tool↔tool — as durable, git-committed, Obsidian-readable artifacts. Plus **self-handoff** at a
   *configurable, non-over-conservative* context threshold (task-boundary preferred; re-anchor on
   the plan).
6. **Everything is versioned.** Every skill carries a semver in its frontmatter; the README skill
   index is the source of truth for what exists and at what version. See `docs/STANDARDS.md`.
7. **The Prime Directives bind every agent, every run.** `protocol/prime-directives.md` —
   never silently defer/stub/skip designed work (PD-1: express operator permission BEFORE any
   bypass; `kata-defer`/escalation are the only sanctioned paths), and absolute truthfulness
   about what exists (PD-2: a stub/scaffold/facade reported as a completed feature IS DRIFT).
   Injected into every launch orientation at the stable tier; never tiered, never mode-gated.
8. **A well-behaved orchestrator does not do the work itself.** `protocol/orchestration.md` — the
   complementary constraint to #1: the plan-guardian owns the plan, assignment, and the gate, but
   authoring the code, tests, design doc, or plan under that gate IS doing the work, not guarding
   it. Graded at review/evaluate time; the contract itself is clause-pinned and fingerprinted so it
   cannot be silently deleted or inverted.

## How to work in this repo

- **Read first — ALWAYS, before any action, conductor and worker alike:**
  **`protocol/prime-directives.md`** (the standing behavioral contract — loaded on EVERY run; PD-1
  never-silently-defer, PD-2 absolute-truthfulness), then this file, then `docs/DESIGN.md` (charter),
  `docs/STANDARDS.md` (frontmatter + versioning + naming + the **Determinism Doctrine**
  `docs/DETERMINISM-DOCTRINE.md`), `.planning/STATE.md` + `.planning/HANDOFF.md`.
- **Plan before building.** Use the `plan/` skills (grill → context → design-doc → plan). Freeze the
  plan before execution.
- **Build in isolation.** Concurrent code work uses git worktrees (one owner per file set).
- **Do not overload the machine.** Tests start thousands of short programs, and some files start far more than others, so judge by load and
  not by the number of sessions or processes. Every pytest process of `tools/tests` waits while the machine is more than half busy or
  warm (`tools/tests/kata_limits.py`). Before you start heavy parallel work, look: `python tests/kata_limits.py` in `tools/`. Run the full
  suite with `python tests/run_all.py`, not one per worktree; while you work, run the test files you touched. Scripts of your own that
  copy folders or start many programs are not covered: check the load and keep them small.
- **Commit at every checkpoint.** Conventional commits (`feat:`/`fix:`/`docs:`/`chore:`). End commit
  messages with the project co-author trailer.
- **Improve via kata.** Every milestone: capture surprises/decisions in `.planning/LESSONS-LEARNED.md`
  and `.planning/DECISIONS.md`; fold improvements back into the skills (`meta/kata-improve`).

## Conventions

- **Determinism is a standard, not a preference** (`docs/DETERMINISM-DOCTRINE.md`): anything that
  gates, scores, orders, hashes, compares, or writes a durable artifact MUST be reproducible —
  same inputs ⇒ same bytes, any machine, any operator config. The ten laws are load-bearing on all
  new engine code; apply them when building and check them in review and at the gate. *(Skill-level
  enforcement in `kata-review`/`kata-evaluate` is a named next-session follow-up.)*
- Line endings pinned to **LF** (`.gitattributes`) — build/handoff sizes must be deterministic.
- Durable artifacts use **YAML frontmatter + `[[wikilinks]]` + `#tags`** (Obsidian-native).
- Machine coordination state (board, task list) is separate from human/durable docs.
- Provenance is required: when a skill adapts external work, record `source:` in its frontmatter.

## Status

v0.3.0 (adaptive tiering, D150 — on v0.2.1 context autonomy and v0.2.0 Freeze/Float M1+M4:
contract-edge float + the inline evaluator/reroll). See
`.planning/ROADMAP.md` + `CHANGELOG.md`. v0.1 = Claude-only one-shot core, dogfooded by building
KataHarness itself, then validated via the D16 planning-varied A/B on small one-shottable test
projects (D57); installs into the PokeVault vault (D58).
