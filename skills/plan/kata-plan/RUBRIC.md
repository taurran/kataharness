# kata-plan — shared method (RUBRIC)

The tier-invariant plan method. The `kata-plan-<tier>` skills set only depth; they all obey this.

---

## Purpose

The plan is the contract [[kata-orchestrate]] enforces. Its job is to make execution *mechanical*: each task
is small, owns a disjoint slice of files, has a runnable gate, and slots into a dependency DAG. **The plan
adds no new decisions** — it only sequences the frozen DESIGN. An unresolved decision here means the grill /
design-doc was incomplete; go back, don't decide in the plan.

## Decompose vertically FIRST, then assign ownership

Decompose by **vertical tracer-slices** — each task cuts through the layers it needs end-to-end (mattpocock
to-issues; [[kata-tdd]] "vertical slices, never horizontal"). THEN take each slice's touched files as its
ownership set. **File-ownership is the isolation mechanism, not the decomposition axis** — never carve
horizontal layer-tasks just to make files disjoint. If two vertical slices genuinely share a file, one file has one owner:
make them one task, or give the shared part a file and an owner of its own that the others wait for.

## The load-bearing property: DISJOINT file ownership

Partition the work so **no file is owned by two tasks.** This is what lets concurrent workers run in isolated
worktrees and merge with zero conflicts ([[kata-worktree]]) — and what makes "stay in your lane" a checkable
rule rather than a hope. If two tasks genuinely must touch one file, either merge them into one task or split
the file; never let ownership overlap.

## Structure (frontmatter the orchestrator reads)

```yaml
---
status: FROZEN
ownership:                                    # disjoint across all tasks
  T1: ["web/src/cart.ts", "web/src/cart.test.ts"]
  T2: ["tools/report.py", "tools/tests/test_report.py"]
  T3: ["web/src/total.ts", "web/src/total.test.ts"]
  T4: ["web/package.json", "web/package-lock.json"]
waves: { wave1: [T4], wave2: [T1, T2], wave3: [T3] }   # parallelizable sets
depends_on: { T1: [T4], T3: [T1] }            # the DAG
verify:                                       # how each task is checked
  T1: [ {runner: "web", args: ["web/src/cart.test.ts"]} ]
  T2: [ {runner: "tools", args: ["tools/tests/test_report.py"]}, {command: "uv run --directory tools ruff check report.py"} ]
  T3: [ {runner: "web", args: ["web/src/total.test.ts"]} ]
  T4: [ {command: "npm --prefix web ls"} ]
build_outputs: { T1: ["web/dist/"] }          # ignored files that a task makes (OPTIONAL)
fixes_tests: { T3: ["web/src/total.test.ts::total > adds an item"] }   # tests that fail today (OPTIONAL)
installs: [T4]                                # tasks that install packages (OPTIONAL)
---
```

`builds_against` is one more optional key, for contract pins; see *Contract edges* below. `status` starts with `FROZEN` only once the
plan is frozen.

Derive waves from the DAG: a wave is the set of tasks whose dependencies are all satisfied and whose file
sets are disjoint. Sequential single-task waves are fine; parallel waves are the payoff.

## Checks, build outputs and installs

Four optional keys. `krun` reads them from the frozen plan and refuses the plan if one is wrong. Each may name only tasks that
`ownership` has. A plan without them works on Claude Code as before.

- **`verify`:** per task, a list of checks, **required for every task when Codex builds**. Each entry has either `runner`, with
  optional `args`, or `command`, and nothing else. `runner` is the `id` of an entry in `testRunners` of `kata.config`; a runner
  that is not declared there is refused. Prefer it for Vitest, Jest and pytest, because Kata then knows the result of each test. Write paths in `args`
  from the top of the project, also when the runner has a `cwd`. A `command` runs at the top of the project, and only its exit
  code counts.
  For documents see *Documents* below.
- **`build_outputs`:** per task, files or folders that the task makes and Git ignores, as paths without `*` or `..`. An ignored
  file that is not named stops the commit until somebody decides about it.
- **`fixes_tests`:** per task, the ids of tests that fail at the start and that this task repairs. An id belongs to one task only. For
  Vitest and Jest an id is `<path>::<describe titles and test title joined with " > ">`; for pytest it is the node id. Name only
  tests that you saw fail. The operator is asked about each; never recommend an answer that hides a failure.
- **`installs`:** the tasks that add, change or remove packages. Such a task runs alone, and so does every task that owns a
  `package.json` or a lockfile, so give it its own wave. Kata installs with npm and `uv` only, after the operator approved exactly what was
  shown. With any other package manager the operator installs; say so in the task.

### Documents

A run that only writes documents, such as several source studies, a synthesis and a handoff, needs no test, build or invented command. It is begun with
`--work documents` (only when Codex conducts). Each task then owns only documents, each named by itself, and checks them with one entry:

```yaml
ownership:  { study-a: ["docs/study-a.md"], study-b: ["docs/study-b.md"], synthesis: ["docs/synthesis.md"] }
depends_on: { synthesis: [study-a, study-b] }
verify:     { study-a: [{documents: ["docs/study-a.md"]}], study-b: [{documents: ["docs/study-b.md"]}], synthesis: [{documents: ["docs/synthesis.md"]}] }
```

Kata reads each Markdown file itself. Write these rules into the brief of each task:

- A section `Sources` defines every source that the text cites, one on each line: `- [S1] <title, place, date read>`. The text cites at least one as `[S1]`.
- A section `Uncertainty` says what is not certain, or that nothing is. An open point has an id with the name of its task: `[U-study-a-1]`.
- A task that depends on another repeats each open point of it in its own `Uncertainty`, or marks it there as `resolved:` with the reason. So no doubt disappears on the way to the synthesis.
- A link to another file of the project leads to a file that exists.

Each file that a task owns is named in its entry, also an image or a table. Files that steer agents or builds (`AGENTS.md`, `CLAUDE.md`, `SKILL.md`, folders that begin with a dot, `requirements.txt`) are not documents here. Whether a source really says what the text claims stays with the evaluator.

**Files of Git hooks, when Codex builds.** A task may own the hook files themselves, but not other files in the hook folder that
they call: the plan is refused otherwise. The run uses the hooks as they were at its start, so no task can rely on a hook that this run changes.

## A frozen plan does not change

After the freeze commit the run accepts no other plan, on both hosts: `krun` refuses it with `other-plan`. The one exception is the
contract commit, in which the provider's changed contract gets its new hash. Any other change of the plan needs a new run: tell the operator what has
to change, and let them decide about closing the open run. The plan of the next sprint of a series is a new plan, not a change: it comes after a sprint that has
passed ([[kata-sprint]]), and uses no task id of an earlier sprint. Before the freeze commit you may correct the plan freely.

## Contract edges (`builds_against`) — Freeze/Float M1

**OPTIONAL.** Declares that a dependent task builds against a *frozen interface surface* it does not own, so
it can dispatch at freeze in parallel with its provider instead of waiting on provider integration. Absent
this key, every surface below no-ops (BC). Edge grammar — dependent-task ⇒ list of `contractId@surfaceHash`
pins:

```yaml
builds_against: { D1: ["C1@<64-hex surfaceHash>"] }
```

- **One contract = one `contracts/<id>/` subdir containing an `__init__.py`** — the `__init__.py` makes the
  import namespace and the dangling-import scan's base-module candidates well-defined. It is
  **sentinel-EXEMPT**: it may be empty namespace glue, and requiring a body-less sentinel there would make
  retirement ambiguous.
- **A TypeScript contract** has an `index.ts` at the top of that folder instead. Write the type of every exported value; without it
  the hash is refused. The stub marker is `// KATA-CONTRACT-STUB`. Avoid `export type * from`, `in out` type parameters,
  `export … from … with {…}` and `export import x = require()`: the parser rejects them. Otherwise the rules here apply to both languages.
- **The PROVIDER owns the contract dir.** It appears in the provider task's `ownership:` (one writer). The
  dependent NEVER writes `contracts/<id>/` — it only imports it.
- **Stub materialization is the plan-guardian's ([[kata-orchestrate]]) job, AT FREEZE, before any worker
  exists:** it commits the contract interface + stub bodies (each bearing the `# KATA-CONTRACT-STUB`
  sentinel) to the integration branch, so dependent worktrees fork with the stubs present. It also computes
  the pin `contract_edges.surface_hash(contracts/<id>)` at freeze, records it in the edge, and commits the
  frozen PLAN to the integration branch **in the same freeze step** — the final gate's bounded scan
  hard-fails on an unresolvable plan fork-point, so the freeze commit is its scan bound.
- **The provider fills real behavior** behind the same import paths in its own worktree, **deleting the
  sentinel lines** (sentinel retirement — the ONLY M1 retirement; whole-dir contract deletion is OUT of
  scope, DESIGN Amendment #2).
- **Edge honesty:** a dependent's test files import ONLY `contracts/<id>/`, never provider impl paths. A
  violation means the edge is really a `depends_on` in disguise — reclassify before freeze.
- **M1-L1 residual:** module constants, `TypeAlias` declarations, and `__all__` are NOT machine-pinned (only
  signatures + return annotations + decorators + defined `def`/`class` names are; re-exports/aliases are NOT pinned) — a contract relying on them is flagged
  for the [[kata-review]] backstop until a later milestone lands the export visitor.

## Version-up ownership (existing-repo runs)

When `target.kind == existing`, the ownership partition's universe is the **footprint**, defined as:
**footprint = modified-files (the files the frozen DESIGN says the feature changes/adds) ∪ the
`marginDepth`-hop reverse-dependents of those files** (over `ref ∪ call` edges; default `marginDepth = 1`,
from `kata.config.graph.marginDepth`). The planner computes the reverse-dependents by inverting the forward
edge list in `kata.graph.json` (built by [[kata-graph]]).

- Files **outside the footprint are off-limits — owned by no task.** This is the structural form of "don't
  break other aspects": a worker physically cannot edit beyond the footprint.
- Pre-owning the depth-1 reverse-dependents puts the common "update a caller of what I changed" case
  in-lane, so it does not trigger an escalation.
- Disjoint-ownership, waves, and the DAG rules are otherwise unchanged.
- The regression contract is enforced at evaluation: the **full baseline suite still green + new feature
  tests green** (gated by [[kata-evaluate]] — no new evaluator).

## Per task

- **owns** — its exact file set (a subset of the partition).
- **read_first** — the DESIGN sections, closest code analogs, and conventions to load before editing.
- **action** — what to build, specifically, tied to the LOCKED decisions (quote them; never paraphrase a
  classification or magnitude — restate verbatim so a worker can't drift). Quote the decision's scope with it.
- **verify** — the runnable, default-FAIL command(s) that prove the task done.
- **acceptance_criteria** — falsifiable checks a fresh-context evaluator can confirm.
- **estimate** *(OPTIONAL, minutes)* — a per-task time estimate feeding the M4 slack signal (A1-Q3, the
  ledger-median → frontmatter → absent precedence). Omit it freely; a task with no `estimate:` simply falls
  through to the next source. When present it MUST be numeric (minutes) — a present-but-non-numeric
  `estimate:` **fails plan freeze** (freeze-time raise, not a mid-run surprise); the runtime
  `kata_telemetry.resolve_estimate` raise is the second-line backstop.
- **class** *(OPTIONAL, one of `code | research | debug`; default `code`)* — the task's work-class, read by
  [[kata-orchestrate]]'s M4 inline-eval scheduler to select the per-class risk leash + weight table
  (`kata_risk.DEFAULT_TAU` / `kata_risk.DEFAULT_WEIGHTS_BY_CLASS`). Omit it ⇒ `code`. An **unknown value**
  (anything other than the three) **fails plan freeze** (freeze-time raise, not a mid-run surprise — the same
  freeze-gate posture as `estimate:`). `class:` is **never** derived from `runShape` (provenance-only, LOW-14b).
- **complexity** *(OPTIONAL, one of `low | standard | high`; D150/AT-L10a)* — the plan-time low-value
  rating for adaptive tiering: `low` ⇒ the task's build worker STARTS one rung below its L0 resolution
  (floor-clamped; `coding`-class dispatches only; inert unless the run's `models.adaptive` block is
  present with `planComplexityDownshift: true`). This rating is **assessed at plan/grill time and FROZEN
  with the plan** — it is the initiative's one new plan-frozen judgment surface, deliberately attackable
  by the plan freeze-gate (never a runtime LLM value judgment). Omit it ⇒ no effect (BC). An **unknown
  value fails plan freeze** (the `estimate:`/`class:` posture). `high` and `standard` are recorded-only
  in v1 (no upward modulation from this field — bumps come from evidence, AT-L8, never from a rating).

## Dispatch sizing (context autonomy)

Plan/freeze time carries two fail-soft sizing checks over the per-task `estimate:` and the
conductor-authored dispatch brief, both computed off the same arithmetic — `kata_gauge.dispatch_budget`
(the CA-L9 rotation-point + over-briefing engine): rotation point = startup load + the **40pp** work
quantum, clamped by the 0.80 hard cap of the worker window.

- **Freeze WARN (CA-L11).** A **WARN** (never hard-fail) when estimated task burn > the 40pp quantum,
  estimator `[TUNABLE]` tokens-per-chunk seeded from ledger `perTask` medians; the budget line is
  mandatory prose in every dispatch brief (D136 posture: the estimate drives a WARN + split suggestion,
  fail-soft; splitting stays planner judgment). Worker-side observance is **compliance**, not soundness
  (M1-L3); TRUE enforcement is conductor-side ([[kata-orchestrate]] liveness machinery + the M4 kill
  primitive).
- **Freeze mandate (CA-L9).** When **startup load > 0.40** the 40pp quantum is unsatisfiable below the
  0.80 cap (`dispatch_budget` returns `over_briefed`), so the dispatch is **OVER-BRIEFED** and is caught
  at plan/freeze time — split the task or slim the brief, a **mandate, not a WARN**. Startup load = the
  conductor-authored dispatch payload only (brief + packed orientation attachments); worker read-ins
  count toward the worker's own budget, never startup. (Over-briefing also WARNs earlier, at startup
  > 0.30 — the early smell.)

## Quality bar (the invariant — all tiers must meet this)

- Ownership is provably disjoint (no file in two tasks).
- Every LOCKED decision the task implements is quoted verbatim from the DESIGN.
- Every task has a runnable verify and falsifiable acceptance criteria.
- The DAG is acyclic and every task is reachable.
- Any "reuses / composes / already exists" claim in `read_first` or `action` obeys `protocol/reuse-claims.md` —
  the surface is cited with a concrete `file:line`, or the capability is labeled NEW.
- If the DESIGN names external dependencies, the Dependency Manifest (`kata.dependencies.json`) is present at freeze per
  `protocol/dependencies.md` (D29); the PRE-FLIGHT phase provisions the approved set before `kata-orchestrate` dispatches. If the
  DESIGN says that there are none, there is no manifest and PRE-FLIGHT is not required. If it says neither, the freeze fails.
- Any per-task `estimate:` present is numeric (minutes); a present-but-non-numeric `estimate:` **fails the
  freeze** (A1-Q3 freeze-time validation — bootstrap does not validate plans, so the freeze is the gate).
- Any per-task `class:` present is one of `code | research | debug`; an unknown value **fails the freeze**
  (same freeze-time validation gate as `estimate:`).
- **No plan task id begins `area:`** — that prefix is reserved for [[kata-orchestrate]]'s M4 per-area
  `failureKinds` attribution convention, so a colliding task id would corrupt closeout attribution; a task id
  starting `area:` **fails the freeze** (re-gate v2 LOW-6).

When these hold, **freeze the plan** and hand to [[kata-orchestrate]].

## Incremental delivery — run the roadmap layer first
When `delivery.shape == "incremental"` (`protocol/config.md`), **before** applying this tier method, run the
**roadmap layer** ([`ROADMAP.md`](./ROADMAP.md), sprint-cadence D85): partition the frozen DESIGN into
prime-frame-sized sprints, emit the roadmap artifact, then apply *this* method at the configured tier to **only
the active sprint's** slice, just-in-time. One-shot delivery (the default) ignores the roadmap layer entirely.
