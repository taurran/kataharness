# CONTEXT — KataHarness ubiquitous language

The project glossary (per `kata-context` / STANDARDS §5). One canonical term per concept; `_Avoid_` lists
the synonyms we don't use. Glossary only — no implementation detail.

## Core loop
**Kata Loop**:
The **full outer cycle** — `INITIATION (kata-initiate) → the Harness → CLOSEOUT (kata-closeout)`, sequenced by the
thin `kata-loop` conductor, repeatable via loop-back. The branded name for what early docs called the "Greater
Loop" (D92). It *is* the Improvement Kata: run a build, evaluate, and loop back for the next version-up.
_Avoid_: Greater Loop (superseded placeholder, D92); outer loop.

**the Harness**:
Both **the tool** (KataHarness) and **the inner one-shot loop** it runs — `GRILL → FREEZE → EXECUTE → EVALUATE →
HANDOFF → IMPROVE` (`kata-orchestrate` drives it). One pass through the Harness is one build; the Kata Loop wraps
and repeats it. (Operator kept the shared name; context disambiguates, D92.)
_Avoid_: the inner loop (use "the Harness").

**Loop-back**:
The version-up **re-entry**: on a closeout "run again" decision, `kata-loop` re-enters `kata-initiate` Phase 1b
carrying the prior run's context (baseline SHA · `.kata/understand.md` · lessons · prior `INTENT.md`). The turn of
the Kata Loop that makes it iterate. _Avoid_: restart, re-run (those imply cold starts).

**Spine**:
The skills that run in **every** mode — the one-shot machine (grill→…→evaluate→handoff). Always present; the
source of consistency.
_Avoid_: core set, base skills

**Module**:
An additive, independent feature-set of skills layered onto the spine (e.g. `quality`, `design`, `bakeoff`,
`improve`). Declares what it needs/produces/where it slots; bolts onto any mode.
_Avoid_: plugin, pack, extension

**Mode**:
A named operating point = spine + a module bundle + the tier of each tiered skill. The three: **Essential /
Standard / Advanced**. Sets breadth (modules) and depth (tiers) on one axis.
_Avoid_: profile, level, preset (preset = the *default* bundle of a mode, not the mode itself)

**Effort overlay**:
An orthogonal dial — model + reasoning effort (Claude `effort`) — set independently of the mode.
_Avoid_: power, intensity

**thin orchestrator**:
The conductor's own contract (`protocol/orchestration.md`): a well-behaved orchestrator does not do the
work itself — it owns the plan, task assignment, file-ownership partitioning, dispatch, and default-FAIL
gating, but never authors the code, tests, design doc, or plan under that gate.
_Avoid_: supervisor, manager (a thin orchestrator is not merely a supervisor — it also holds the gate).

## Quality & consistency
**Consistency**:
The harness's north star: the same mode yields comparable, reproducible output run-to-run. Enforced by
declared bundles + the uniform conformance floor + the frozen spec control + `kata.config` provenance.

**Conformance floor**:
The uniform `kata-evaluate` default-FAIL gate every mode ends at ("builds/tests/scan green"). Never tiered —
the invariant that makes modes/variants comparable.
_Avoid_: quality gate (too broad), the bar

**Tier**:
The depth level of a *tiered skill* (essential/standard/advanced), selected by the mode. Tiered via separate
files (high-cost skills) or a mode-passed depth hint (medium skills).

**Tier-family**:
A skill that exists as multiple per-tier files (`kata-<verb>-<tier>`) sharing one rubric resource.

**RUBRIC**:
The tier-invariant method shared by a tier-family's per-tier files, at `skills/<cat>/kata-<verb>/RUBRIC.md` —
a resource, **not** a skill (no SKILL.md). The tier files carry only their depth knob and point to it
(DRY-by-pointer).
_Avoid_: base skill, template, shared SKILL

**Family-alias**:
A bare `[[kata-<verb>]]` reference = the **tier-agnostic family**; `kata-orchestrate` resolves it to a
concrete tier via `kata.config` (fallback **Standard**, D25). Cross-skill references stay bare by design.
_Avoid_: default skill, the base

**Structural invariant**:
A spine guarantee that holds at **every** tier — no-self-certification (L8), no-drift (verbatim LOCKED-decision
quoting), default-FAIL, DRY-by-pointer. **Never tiered** (D33); tiers vary depth only. Generalizes the
conformance floor from one skill to a principle.
_Avoid_: rule, constraint

## Pre-flight & dependencies
**Pre-flight**:
The mandatory spine phase between FREEZE and EXECUTE that pre-stages every external dependency —
human-approved at FREEZE, then installed + verified — **before** the loop runs; workers cannot install (D29).
A long-running loop must never stall mid-flight on a missing tool/lib/MCP.
_Avoid_: setup, provisioning, install step

**Dependency manifest**:
The frozen list of external deps (name · version · install · verify · source/trust · scope · build-time/runtime)
approved at FREEZE and provisioned at pre-flight. Schema: `protocol/dependencies.md`.
_Avoid_: requirements, deps list

**cost-weight**:
A skill's 1–5 token-cost rating (base × amplification × exec-context), metadata used to price a mode.

**Amplification**:
The cost-driver dimension: `spawn` (dispatches subagents = fresh windows) ≫ `loop` (iterates in-context) ≫
`none`. Dominates a skill's true cost over base footprint.

## Modes of operation (the feature)
**Bake-off**:
Running N variants of the same one-shot in parallel, judging, picking the best, then refining the winner up a
tier. (Uses AgentHub / worktrees.) The `bakeoff` module; its "tier" is N.
_Avoid_: best-of-N (the underlying technique — fine to reference), tournament

**Escalation / step-up**:
Refining an existing result up a tier (Essential→Standard→Advanced). Cheap because the prior tier's frozen
artifacts seed the next; the validated cost-saving path.
_Avoid_: upgrade, promote

**`kata.config`**:
The per-branch provenance record: mode, active modules, effort, bake-off lineage, skill versions. Reproducibility backbone.

**Bootstrap**:
The pre-loop GSD-style Q&A (`kata-bootstrap`) that selects mode + modules + effort, previews cost, writes
`kata.config`, and launches the loop.
_Avoid_: wizard, setup

**Version-up**:
A one-shot feature-rollout / new version of an *existing* project, driven through the modes (the
Improvement-Kata applied to live repos). **Built in Spec A4** (absorbed the old "Spec C").

**Run-shape**:
A named preset over the mode axis (individual / batch / version-up / advanced) that `kata-bootstrap`
pre-fills; not a new axis (GB1/D34). Sets `(mode, modules[], config-defaults)` before the user drills
down via the D24c composition ladder.
_Avoid_: mode (the underlying axis), workflow-type

**Preset**:
The `(mode, modules, target)` bundle a run-shape pre-fills; the user may then drill down via the ladder
(D24c). Pre-seeds the bootstrap interview without locking the user in.
_Avoid_: template, default

**Readiness**:
The pre-run check (`kata-readiness`) of harness-health + target-readiness + re-entrant config detection,
invoked by bootstrap (D44/GB11). Distinct from pre-flight (D29), which is the dependency-provisioning
phase between FREEZE and EXECUTE.
_Avoid_: pre-flight (that's the dependency-provisioning phase, D29)

**Load-guard**:
`kata-orchestrate`'s fail-closed `kata.config` check on read: absent ⇒ Standard (D25),
present-but-broken ⇒ stop (D45/GB12). Bootstrap writes by construction; this is the consumer-side
guard against stale or hand-edited configs on re-entrant runs.
_Avoid_: validation (bootstrap writes by construction; this is the consumer-side guard)

**`target`**:
The run's subject: `greenfield` (new project) or `existing` (version-up — an existing repo `path` +
a `baselineGate` regression command). Set in `kata.config`; determines which run-shape bundle applies.
_Avoid_: project, repo

## Version-up & the code graph (A4)
**Structural map / `kata.graph.json`**:
The feature-**agnostic**, content-hash-cached code graph built by `kata-graph` (nodes = files/symbols, edges =
def/ref/call/import, per-node PageRank). The token-saving substrate version-up ingests. Schema: `protocol/graph.md`.
Based on aider's repo-map; Graphify is an optional MCP oracle backend. _Avoid_: index, AST dump.

**Digest**:
The **use-time**, feature-seeded, token-budgeted projection of the structural map (top-PageRank signatures,
~3k tokens default) injected into grill/plan. A view, not the cached graph. _Avoid_: summary.

**Seeding**:
Use-time boosting of PageRank (×10) for symbols matching the feature description + user-named files, so the
digest is the feature's neighborhood. Never cached (the graph stays feature-agnostic). _Avoid_: filtering.

**Footprint**:
The ownership universe of a version-up run = **modified-files ∪ depth-1 reverse-dependents**; files outside are
**off-limits, owned by no task**. The structural form of "don't break other aspects." _Avoid_: scope.

**Blast-radius**:
Reverse-reachability over `ref ∪ call` edges from the changed symbols = the regression-risk surface. Computed by
the **planner** (inverting the graph's forward edges), not by `kata-graph`. _Avoid_: footprint (related, distinct).

**Rolling frontier / frontier dispatch**:
`kata-orchestrate`'s dispatch model — a task runs the moment its `depends_on` are integrated **and** its files are
disjoint from every in-flight task; **waves are a derived view**, not a hard gate. Generalizes the old wave-gate.
_Avoid_: wave (now derived).

**Async escalation**:
An escalation **parks** its task + DAG-dependents but does **not** halt the run; the frontier keeps draining;
hard-wait for a human only when the frontier is empty ∧ open human-required escalations remain. _Avoid_: blocking escalation.

**Escalation payload**:
The structured artifact (`.kata/escalations/<task-id>.json`, `protocol/escalation.md`) carrying
decision/options/recommendation/cost — its **own contract**, separate from the one-line board `ESCALATE`
pointer. The engram learning surface (future, D56). _Avoid_: board message (that's just the pointer).

## Surroundings (D57/D58)
**PokeVault**:
The Obsidian vault that is KataHarness's install/test home: `C:\Users\taurr_nvs748q\PokeVault\PokeVault`
(local). Zones: `daily/ personal/ projects/ research/ scratch/ second-brain/ toolkit/ work/`; KataHarness
installs under **`toolkit/`** (`agents/ agent-sops/ context/ skills/`). Vault alignment principle (matters
for the future KG-emit spec): the **wiki layer is universal** — every zone's `wiki/` tree is structurally
identical (`index/log/review` + `raw/{inbox,notes,media,processed,_archive}` +
`pages/{sources,entities,concepts,synthesis,references}`) — while the **CRM layer is zone-specific by
design** (never align it). _Avoid_: PortaVault (superseded name, D58); PocketVault (the upstream vault
PokeVault replicates — a different vault).

**Test-project target**:
The D16 A/B's target shape (D57): **small, one-shottable greenfield projects** landing in a dedicated test
directory — repeated paired measurements instead of one large task. _Avoid_: CPP phase (retired target).

## Live telemetry & the dashboard (loop-hardening S1, 2026-06-21)
**Coordination board** (`.kata/board.md`):
Append-only event log of an orchestrated run (`protocol/board.md`): `<utc> | <agent> | <TYPE> | <task> | <msg>`.
Workers append (`CLAIM/DONE/BLOCK/ESCALATE/NOTE/PROGRESS`); only the orchestrator authors `DECISION`. Written by
`tools/kata_board.py`. _Avoid_: editing prior lines (append-only, L3); confusing it with `state.json`.

**Run state** (`.kata/state.json`):
Single-writer current-truth snapshot owned by the orchestrator (`protocol/state.md`): tasks/gate/driftLedger/
wavesDone. Written ONLY via `kata_board.write_state`/`update_task`. _Avoid_: a worker writing it (corruption, L3).

**PROGRESS heartbeat**:
Originally the opt-in S1 board TYPE for dashboard bars; since Milestone 1 (F3) it is the **mandated liveness
heartbeat** — `… | PROGRESS | <task> | <modulesDone>/<modulesOwned> <label>`, one per owned-module completed and
at least once per `livenessDeadline`/2 wall-clock (see `protocol/board.md`). Read by the dashboard AND the
orchestrator's liveness monitor; still **excluded from coordination logic and concurrency evidence**. Maps to
`percent = round(done/owned*100)`. _Avoid_: treating it as a coordination signal — or as optional (F3).

**kata_board**:
`tools/kata_board.py` — the single telemetry emitter both orchestrator and workers use; self-creates `.kata/`,
atomic single-writer state, `..`-guarded paths. _Avoid_: duplicating its write logic (the demo delegates to it).

**The dashboard (改善型)**:
`tools/kata_dash.py` — a `rich` separate-terminal TUI that **tails** board+state and renders workers as artistic
ASCII (block bars, braille spinners, loop ribbon, board feed). Title `KATAHARNESS 改善型` (kaizen-gata, "improvement
kata"). Host-agnostic (reads files, not a host UI). Pure model = `kata_dash_model.py`; replay/demo = `kata_dash_demo.py`.
_Avoid_: expecting it to render inside Claude's own session (append-only transcript — separate terminal only).

**loop-hardening**:
The sprint-cadence effort (`.planning/specs/loop-hardening/`) closing the verified gaps **G1–G7** the Phase-4
dogfood accounting exposed (no live board, no mutation proof, no interactive prompt, no grounding/research fire, no
loop-back, no per-platform status surface). **COMPLETE** — all 7 closed; **G6 proven** by the S3b live loop-back
(`222cc7e`, D93). The loop is "vetted, and demonstrably loops." _Avoid_: re-opening it as the active milestone.

## Platform targets & separation (WS-1, 2026-06-21)
**Platform target** (`target.platform`):
The agent host that drives a run — enum `claude | codex | kiro | quick | other`. **`claude` + `codex`** are the
v0.1 **public-FM** targets; **`kiro`** is the planned v0.3 adapter (public Amazon product); **`other`** is the
catch-all. _Avoid_: naming any work-internal host on a public surface.

**Quick (the plumbing seam)**:
The named **ACP desktop-host target** (`platform: quick`, the `acp-quick` adapter) and the **integration seam** the
separate work version plumbs its backend in behind — kept first-class *on purpose* (with explicit pointers) so the
future plumb-in is low-friction. Quick (Amazon Quick) is public and OK to name; the **work backend binds behind it
and is never named on a public surface**. _Avoid_: stripping Quick (it is the seam, not the secret).

**code-bearing** (`footprint.json.codeBearing`):
A run that **introduces or changes executable logic** (derived from changed-file extensions, `footprint.py`
`code_bearing()`, MAJOR-3). `kata-evaluate` rubric item 1 requires the mutation proof **only** for code-bearing
runs; pure docs/config runs are exempt. The flag makes that "is this code?" call evidence-driven, not the
evaluator's opinion. _Caveat:_ the extension set is conservative ⇒ `false` means "probably not code-bearing per the
heuristic," not "definitely not." _Avoid_: treating `codeBearing:false` as a guarantee on out-of-set languages.

**kata-slop-check / `kata/module/slop`** (D94, 2026-06-22):
An **optional EVALUATE-phase module** — a fresh-context, **no-write** check that grades a run for **AI-slop /
spiraling-session** signals (general checks G1–G6 + 3 MIT-attributed checks adopted from `ai-slop-detector`,
re-implemented as in-context heuristics, no Python). **Default-FAIL:** `SLOP-DETECTED ⇒ NEEDS_WORK`, never
advisory. **Off by default**; dispatched alongside `kata-evaluate` only when `kata/module/slop` is in the run's
modules (silent no-op otherwise). Built via the WS-2 version-up dogfood that also **exercised** rolling-frontier
parallelism + the in-loop RS research path (D94).

**exercised vs proven** (honesty convention, 2026-06-22):
A capability run live **once** end-to-end = **"exercised" (n=1)**, not **"proven"** — the latter implies an
automated regression test. WS-2's parallelism + RS path are *exercised*, not *proven* (board timestamps are
orchestrator-written → can't distinguish live from replay). Calling exercised work "proven/genuine" is itself an
**inflation** slop signal (the very thing `kata-slop-check` catches) — keep the words honest.

## User-facing UX (WS-3, 2026-06-24)
**Persona / SOUL** (`protocol/persona.md`):
The harness's single agnostic voice contract — Identity / Style / Avoid / Defaults (Hermes `SOUL.md` shape). The
voice is the **calm kata-craftsperson who translates** (改善型 patience + always "what I did and why it matters to
you"), **nameless** (the harness's own voice, not a mascot). Skills reference it **by path**, never `[[wikilink]]`
(wikilinks resolve to *skills*). _Avoid_: named character/mascot; per-skill bespoke voice.

**Register**:
The language-sophistication level the voice speaks at. v0.1 default = **moderate non-expert** (static, in
`persona.md` Defaults). _Avoid_: claiming it adapts live (see **register-adaptation seam**).

**Register-adaptation seam** (engram **E23**):
The gated, **not-live** path by which a matured fingerprint would dial the register toward the user's real
sophistication (LEARN surface = comprehension/correction signals + grill-ledger choices, D72). Emit/observe-only,
zero CONSULT (D9/D56/D74). _Avoid_: treating register adaptation as an active v0.1 feature (inflation slop).

**Reflective goal mirror** (`kata-initiate`):
The intake front: the agent synthesizes inputs into a plain-language *"here's what you want / what success looks
like / how I'd set it up"* and the human edits it conversationally before `INTENT.md` freezes — **infer-then-confirm**,
which **refines (not reverses)** the S2 anti-drift STOP gate (every frozen value still traces to an explicit human
confirmation, verified per-value, blanket "looks good" fails). _Avoid_: "config form" / "intake interview" (the thing
it replaced).

**"How careful" dial** (`kata-bootstrap`):
The single plain question surfaced to the user ("how careful should I be"; how often it stops is no part of it, D173); the agent infers
the rest and maps the dial to **existing** `kata.config` fields (`mode` + `tiers["kata-grill"]` + `delivery.boundary`).
The full composition ladder lives behind an **advanced drawer**. _Avoid_: exposing run-shape/mode/tier/cost machinery
to a non-expert; a new config field.

**Narration map** (`protocol/narration.md`):
The contract translating internal phases into human-action phrasing for the **conversation** channel (milestone
cadence, quiet between). **Internal stage names (GRILL/FREEZE/…) are never surfaced.** The `改善型` dashboard/board
stay the granular **firehose**. _Avoid_: streaming every action; reciting stage names.

**Breakthrough alert**:
The **never-tiered** (D33-class) invariant that anything needing the human — a decision/escalation or a critical
failure — surfaces in the conversation immediately and unmissably, regardless of routine narration quiet. _Avoid_:
burying an alert; gating it behind a verbosity setting.

**Goal-anchored closeout** (`kata-closeout` + `kata-report`):
The fixed closeout shape: restate the goal → **lead with what-changed-and-why in plain language, by goal-aspect**
(before any path/gate number) → did-it-hit-the-goal → risks/uncertainties → linked evidence → offered options
(incl. **backout**). Adapts Hermes by-topic synthesis; closeout still **never gates** (`kata-evaluate` owns the gate).
_Avoid_: leading with machine detail; a file-by-file dump.

**Offered backout** (WS-4):
The first-class, plain-language "I can cleanly roll this entire run back" option at the human gate, anchored on the
emitted `.kata/RESULT.json.baselineSha` (`git reset --hard`), **human-gated & never autonomous** (diff shown first).
_Avoid_: a buried git incantation; anchoring on a `pre-<run>` tag no surface guarantees.

## Closeout report (WS-3R, 2026-06-24)
**Two-tier closeout**:
The closeout's output shape — a **concise CLI/GUI summary** (persona voice, goal-anchored essentials) that **ends
with a link** to a **durable in-depth report**. The summary is glanceable; the report is keepable. _Avoid_: a wall
of chat text; a single dense dump.

**Closeout report** (`closeout.html` + `CLOSEOUT.md`):
The durable in-depth artifact `kata-closeout` writes each run. `CLOSEOUT.md` is the **Markdown
source-of-truth**, committed on the run's branch in `.planning/specs/<run-id>/`; `closeout.html` is the **self-contained, on-brand HTML** (rendered by filling the
template **in-context** — no new Python; `.html`/`.css` aren't code-bearing). It stays in the run
record. A segment without a run record keeps both in `.kata/` (gitignored). _Avoid_: committing the rendered HTML; a server-rendered or external-asset report.

**Closeout report template** (`modules/closeout/resources/closeout-report.template.html`):
The committed, **self-contained** (inline CSS + inline SVG, no external/CDN/font refs — opens offline) report
skeleton with a **placeholder-token contract** (`{{GOAL}}`, `{{CHANGED_BY_ASPECT}}`, `{{VERDICT_BADGE}}`, …). `kata-report`
authors the content keyed to the tokens; `kata-closeout` substitutes them. _Avoid_: external refs; renaming tokens
out of sync with `kata-report`/`kata-closeout`.

**KataHarness logo**:
The project's first logo (defined 2026-06-24 in the report template + `BRAND.md`): an inline-SVG mark of **three
ascending Prussian-blue bars with a thin ochre arrow rising over them** — the Improvement-Kata "raise the bar"
idea. Subtle; reusable (favicon / docs / statusline glyph). _Avoid_: a mascot; making it loud.

**Report brand** (`BRAND.md`):
The closeout report's visual system — a **Hokusai-derived** palette (aged paper · Prussian blue · ochre · rust),
readable **serif** Title-Case section headings, the logo, and **callout tiles**. Recorded in
`modules/closeout/resources/BRAND.md`. _Avoid_: the dropped experiments (an SVG wave motif; a loop-phase ribbon
that read as broken tabs).

**Callout tiles**:
The report's scannability system — severity blocks: `.tile--warning` (ochre, risks), `.tile--error` (rust,
critical / backout), `.tile--note` (blue), `.tile--ok` (deep). Risks render as warning tiles; the backout as an
error tile. _Avoid_: a flat undifferentiated list for risks/alerts.

## Second-brain learning — Recall · Reason (the C-arc, D99, 2026-06-24)
**Second brain**:
The **data** layer of the learning subsystem — a **bring-your-own, agnostic** vault (PokeVault, the work repo, …)
holding raw knowledge + the user's decision history + (over time) synthesized decision-pattern pages. **Supersedes
"engram"** (which conflated data + a synthesized layer + a controller into one word — rename pending, D99).
_Avoid_: engram (being retired); assuming PokeVault (it is one backend among many).

**Recall** (the *Librarian*):
The **per-vault fetcher/adapter** that knows *its own* second brain's structure and serves KataHarness's standard
**Recall contract** — **lives with each second brain** (downstream repos build their own), **never decides**. The
adapter pattern (spine #3) applied to the second brain; it *is* the D30 clean-room backend binding, named. You point
KataHarness at the Recall, not the raw folder. _Avoid_: putting decision logic in a Librarian (kills cross-vault
consistency); pointing the core at a raw vault structure.

**Reason** (the *decider*, `kata-reason`):
KataHarness's **decider** — asks Recall to surface material, fuses it with research (RS + the grounding gate),
returns a **calibrated recommendation that mirrors the user**. **Advisory, not authoritative** (it pre-fills; the
gates/human dispose). The CONSULT read-path, finally named + skilled. _Recall serves; Reason decides._ _Avoid_:
treating Reason as authoritative; letting it expand the frozen goal (it re-plans *toward* the goal only).

**C/B invariant**:
The LOCKED-class line that keeps gated-learning (C) from sliding into Hermes-fluid (B): **every Reason decision
stays a deliberate, frozen, gated, thrash-bounded, audited event toward a human-frozen goal** — *protect the
process, not the decider.* Test: *did it produce a discrete frozen artifact the gates judged, or did the plan just
quietly become something else?* First = C; second = B. _Avoid_: equating "who decides" with the boundary (it's
"is it still a gated event").

**Readiness exam**:
The measurable gate that unlocks C — `kata-reason` must predict the user's **held-out** past decisions (with
research context) at **calibrated confidence** (high-confidence-wrong fails hard); fresh-context, no-self-cert,
standing + cached (project-start / on-request / corpus-growth — **not** every loop). Pass → C unlocks; fail →
graceful fallback to A. The measurable definition of "mature." _Avoid_: scoring raw confidence (must be
calibration vs held-out truth); running it every loop.

## Debug Mode P3 — closeout report · language profiles · onboarding (D117, 2026-06-27)
**Debug closeout report** (`tools/debug_report.py` + `kata-debrief`):
The fixed LD12 closeout shape for a **debug** run — per-module **confidence map** (assessed / low-confidence /
skipped, every entry `heuristic:true`) · each **deviation→fix→pinning-test** (route-gated `applied` claim) ·
a **proof rollup** (drift + characterization suite + mutation + **real Snyk before/after**). `tools/debug_report.py`
is the PURE assembly engine; `kata-debrief` (skills/evaluate) authors/renders it in the two-tier `kata-report` shape.
Reports **never gate**. Honesty is pinned at the engine (behavioral-only · heuristic-confidence · n=0-live).
_Avoid_: trusting prose-supplied Snyk counts (the engine recomputes `effective_new`); claiming "structure preserved"
(behavioral drift only).

**`.kata/snyk/<finding_id>.json`**:
The persisted Snyk **before/after** artifact a debug fix-loop writes (the D117 freeze-gate BLOCKER fix — the
DESIGN cited a `RESULT.json` Snyk field that no surface emitted). `finding_id` derivation is identical to
`drift_gate.defer_record`. _Avoid_: reading Snyk state from `RESULT.json` (it carries none).

**Language profile** (`kata-lang-profile`, LD10):
A **prose-only** in-mode specialist selected by **footprint file extensions** (the function-model has no `language`
field), injected at dispatch (the IaC-specialist precedent), layered on `kata-tdd`/`kata-diagnose`. 6 language
profiles + a config/context specialist. **No fork, no new Python.** _Avoid_: a per-language code path; a new agent.

**Onboard / convert-to-loop** (`kata-onboard`, LD13):
The dedicated first-run on-ramp (skills/coordinate) — fresh install → offer Debug Mode → on success offer
**convert-to-loop** + vault setup (writes kata.config + `.planning/` scaffold + commits the characterization suite).
Composes the BUILT install-portability surfaces. Tagged `kata/spine` (validator requires spine-or-module; least-wrong
for an on-ramp — a recorded divergence from PLAN-p3). _Avoid_: treating convert-to-loop/`.planning`-scaffold as reuse
(honestly labeled NEW).

## Recurrence-hardening Tier 2 — recurrence→proposal (D118, 2026-06-27)
**Actionable recurrence** (`tools/recurrence_detect.py`):
A failure **CLASS** that has recurred across **3 distinct runs** (or **2** for a BLOCKER), clustered by
`responsible_skill`×`failure_class`, **not yet `handled`**. Distinct-run counting uses `run_id` with a `ts`-fallback
(blank/whitespace `run_id` coerces to `ts`). The detector READs the manifest; it never writes guards. _Avoid_:
counting raw rows (must be distinct runs); re-tripping a `handled` cluster.

**`failure_class` (soft enum)**:
A curated 8-member classification on a validation-miss. **Soft:** published `_FAILURE_CLASS_VALUES` + a schema `enum`
key + non-blocking `is_known_class`; **`validate_miss` is UNCHANGED for `failure_class`** so an off-vocab value is
flagged by the detector, never DROPPED at write. _Avoid_: hard-rejecting off-vocab (would lose a real miss).

**T2 proposal** (`PROPOSAL-<class>.md`, `kata-improve` v0.2.0):
The human-gated hardening proposal the loop **auto-drafts** when a recurrence becomes actionable — cluster + evidence
rows + proposed target surface + guard text/test sketch. Routes to **freeze-gate `kata-review` → human merge** (NOT
`kata-promote`). Writable footprint pinned to EXACTLY `PROPOSAL-<class>.md` + the `proposed` sidecar marker. **T2
INVARIANT (load-bearing):** T2 proposes — it never changes a gate verdict, edits a skill/protocol/tool, writes the
`guarded` marker, or merges its own proposal. **T3** (auto-authoring the guard) = C-arc future. _Avoid_: treating the
proposal as the guard; auto-merging it.

**recurrence-handled sidecar** (`.planning/recurrence-handled.jsonl`):
The append-only `proposed`/`guarded` marker log the detector consults to skip already-actioned clusters. _Avoid_:
editing prior lines (append-only).

## IaC Tier-2 — preview/approve HALF (execution DEFERRED) (D119, 2026-06-28)
**IaC apply engine** (`tools/iac_apply.py`):
The PURE preview/approve/plan-capture engine for live IaC — structured-argv builders (TF + CFN; `shell=False`, no
`-target`/`-auto-approve`, dedicated CFN ARN grammar), `plan_hash`/`canonical_cfn_plan_bytes`, `approval_verdict`
(plan-hash-bound; re-plan ⇒ `APPROVAL_INVALIDATED`), the typed self-binding `capability_gate_verdict`, `apply_state`,
and the sibling `.kata/iac-apply.json`. **Contains NO subprocess on the path.** _Avoid_: extending `.kata/iac.json`
(sibling artifact only); reading it as proof apply "works".

**`run_apply` seam** (DEFERRED):
The single function that would actually mutate cloud infra — **raises `NotImplementedError` always.** The
**catastrophic invariant** (no reachable cloud mutation; a destroyed DB can't be `git revert`ed) holds **by
construction**. Live execution is future-gated on operator-authenticated CLOUD creds (its own session). _Avoid_:
claiming Tier-2 can apply; conflating cloud creds with the (now-installed) Codex CLI.

**Capability gate** (`capability_gate_verdict`, typed self-binding):
The stateful-destroy/replace gate (operator chose this over Tier-1's hard-block) — clears ONLY when all three hold:
`grant.approvedPlanHash == computed_plan_hash` AND `authorizedStatefulAddresses ⊇` the stateful-destroy set AND a
typed `confirmedToken`. Fail-closed on every miss. Contract: `protocol/iac-safety.md` **§9** (Tier-1 §1–§8 untouched).
_Avoid_: a grant not bound to the plan hash (a stale grant must not pass).

## Recall (BUILT) — read-contract + files-only adapter (D120, 2026-06-29)
**Recall engine** (`tools/recall.py`):
The BUILT read side of cross-run learning (the D99 *Librarian*, now concrete). `recall_payload_schema` validates
**SHAPE only, NEVER a closed vocabulary** — `source`/`provenance.backend`/`provenance.produced_by` are **OPEN**
adapter-supplied labels (the deliberate opposite of `validate_miss`'s hard enums) so an external Librarian implements
the contract without re-contracting. `recall_from_paths` is the **files-only default adapter** (six sources);
`select_records` is a **hard token-overlap>0 predicate** (recency only RANKS) — **NO embeddings/RAG**. **No exec
sink, NO WRITE PATH** (returns a dict). _Avoid_: adding embeddings; making the contract files-only-shaped.

**`engram.backend` (named)**:
The long-reserved CONSULT seam (D9/D30/D99), now named by Recall's read-side. The gated CONSULT **decider**
(`kata-reason`) stays OFF (deferred to its own grill); the write/distill half stays emit-only (β LEARN, D74).
Contract doc: `protocol/recall.md` (registered in `validate_skills.py REQUIRED_PROTOCOL`). _Avoid_: treating Recall
as the decider; re-opening the write half.

**INTENT-never-written invariant** (Recall):
`recall.py` has NO write path of any kind; `intent_scaffold.write_intent` (fed only by operator-confirmed `answers`)
stays the SOLE INTENT writer. `kata-initiate` Phase-1b renders a read-only **RECALL BRIEF** (open recurrences first,
then matched records w/ provenance/date/`stale`) that informs the mirror/grill and never enters `answers`.
**Structural, not procedural.** _Avoid_: writing recall output into INTENT; hard-filtering on staleness (surface it).

## Multi-model layer — now LIVE on Codex (D121, 2026-06-29)
**Multi-model LIVE status**:
The D108 read-only role routing (validator→codex, researcher→kiro) is **LIVE-proven on a real 2nd platform** for the
first time (n=0→1). Operator installed **Codex CLI 0.142.3** (ChatGPT-authed); the first live run caught a real
adapter defect (codex needs `--skip-git-repo-check` + closed stdin) → fixed in `kata_dispatch`/`kata_install`.
`kata_install.py --platform codex --confirm` → `confirmed:true`. **Coder-routing + evaluator-thresholds remain
DEFERRED** (D108 LD11/MM-1). _Avoid_: claiming the benchmark ran (the `kata-loop-benchmark` is still unbuilt — e step 2).

**Confirm-probe** (N5 standing guard):
The `kata_install` confirm probe that runs a real platform CLI and checks for the `SSENRAHATAK` token — the standing
guard the multi-model BRIEF anticipated for **stale per-CLI flags between releases**. It did its job: it surfaced the
codex 0.142.3 flag/stdin change. `_PROBE_COMMANDS ⊆ _COMMAND_BUILDERS` (L-MP2 invariant). _Avoid_: trusting a
stub-only adapter as live-confirmed.

## kata-loop-benchmark — the C-arc keystone (D123 BUILT · D124 deep-ad-val'd, 2026-06-29)
**The benchmark**:
The deterministic **outcome+efficiency benchmark** for the loop — the D99 keystone that measures **C-on/C-off learning
lift**. A **hidden, off-by-default `benchmark` module** (mirrors `kata/module/slop`; flag/`KATA_BENCHMARK=1`/config block;
**not in `kata-bootstrap`** — a power-user surface). **n=0 LIVE** — proven on synthetic fixtures + unit/e2e dry-runs,
**never run on a real control repo (= D5, operator-supplied)**. _Avoid_: claiming it ran live; calling it "proven."

**Control (the immutable reference)**:
The experimental **control** — an immutable reference (code repo or research project), **cloned per run** into
`<base>-katabenchmark<N>` (`benchmark_control.clone_control`; the reference is **never mutated**). **Rigidity lives in the
control** (byte-identical start + identical inputs across arms via `content_hash`/`detect_drift`), **not in the metric**.
_Avoid_: mutating the reference; treating the metric as the rigid element.

**Two-axis scorecard**:
**Axis Q** (∈[0,1], gated): the `kata-evaluate` default-FAIL **floor** (floor-fail ⇒ **Q=0 absolute**) + the SWE-bench-style
**dual-gate** `FAIL_TO_PASS`×`PASS_TO_PASS` + a **mutation** multiplier. **Axis C** (efficiency): tokens/$/wall-clock/
tool-calls/escalations/thrash (host-dependent fields **nullable**; missing/invalid → **worst-case imputed**, never excluded,
so omitting a dimension can't win). **Floor-gated composite**: a Pareto point `(Q,C)` + a convenience scalar
`Q/(1+λ·C_norm)`, efficiency scored **ONLY among floor-passers** (a cheap-wrong answer can't win). Profiles
`balanced|cost-lean|quality-strict`. _Avoid_: scoring efficiency for a floor-failer; letting a negative/NaN cost win
(the read-path `_validate_numeric` guards it).

**Benchmark Definition · repeat_from · delta** (replay-by-definition):
The durable, content-pinned `benchmark.def.json` (`benchmark_id`, `criteria_ref`, `control.content_hash`, `provenance`;
written to `def_out`, NOT `.kata/`). **A `repeat_from` re-run REUSES the prior `benchmark_id`** → `compute_delta.sameDefinition:true`
→ the **honest harness-delta** (same definition + newer provenance = the C-on/C-off number). **`parent_benchmark_id` is
FORK-only** (a NEW benchmark deriving from an old one); a plain repeat leaves it absent. Delta rendering activates on
`repeat_from`/`sameDefinition` — **NOT** `parent_benchmark_id`. _Avoid_: minting a fresh id on a repeat (→ false "drifted").

**Embedded criteria**:
`.kata-benchmark/criteria.json` in the control (`{fail_to_pass:[], pass_to_pass:[]}` of pytest node-IDs). `benchmark_def.load_criteria`
reads it → `benchmark.run_dual_gate(clone_root, f2p, p2p)` runs the IDs **as DATA** via `mutation_check.run_named_test`
(`cwd=clone_root` + PYTHONPATH so the control imports; `shell=False`; `_guard_node_id` blocks traversal). Missing criteria
⇒ empty lists ⇒ `dual_gate_evaluated:false` (no free credit). _Avoid_: shell-executing a control's command strings (only
declared test-IDs run); running the dual-gate without `cwd` (→ Q=0 for any importing control).

**Benchmark engines + report**:
PURE engines `tools/{usage_meter,benchmark,benchmark_def,benchmark_control}.py` (no new direct exec sink — `run_dual_gate`
delegates to the registered `mutation_check` sink, external-trust row in `exec-safety.md`). The `kata-benchmark-report`
skill (evaluate) renders the **two-tier** report into `modules/closeout/resources/benchmark-report.template.html` (the
new BRAND-consistent template). **Reports NEVER gate** (`kata-evaluate` owns the gate); **n=1 directional** honesty pinned
in the engine `honesty` block. _Avoid_: the report re-deriving a join in prose (it drives `benchmark.py`).

**k-repeats (honest-simplify, v1)**:
k-repeats are **independent per-repeat rows** (`<arm>·repeat<k>`); **mean±spread aggregation + cross-repeat ranking are
DEFERRED** (operator decision (b); DESIGN §6b superseded with an explicit R6-no-drift note). _Avoid_: claiming mean±spread;
ranking a repeat as "dominated" by its own sibling.

**Benchmark DEFERRED set (D1–D5)**:
**D1** concurrent bakeoff arms (gated on Spec B execution — v1 = sequential/single-arm + k-repeat + arm-ranking scorer);
**D2** research-mode judge; **D3** benchmark→`kata-improve` T2 optimization-proposal hook; **D4** promote-best-arm-to-master
(real-repo only); **D5** the real control FIXTURE (operator-supplied; design is fixture-agnostic). _Avoid_: treating any of
these as built.

## kata-validate — the validation mini-loop (D125, 2026-06-29)
**kata-validate / validation mini-loop** (`skills/evaluate/kata-validate`):
The always-available, **programmatically-callable** validator — `validate(payload, target="auto", profile) ->
Report{passed, findings[]}`. Runs **inline on ANY data** and **requires NO freeze/INTENT/`kata.config`** (its
defining property); **dual-target** (arbitrary content OR another agent's output) with **payload-as-data isolation**
(the payload is graded, never obeyed — injection containment). Four deterministic-first legs by **method-by-reference**
(grounding = `kata-evaluate` injected-knowledge + grounding_gate · review = `kata-review` 5-surface RUBRIC · slop =
`kata-slop-check` G1–G6/A1–A3 · score = `kata-evaluate` conformance, conditional/N-A when no plan). Drives its **own
thin conductor** (the `kata-loop`/`kata-onboard` composition-wrapper precedent) — it does **NOT** route through
`kata-orchestrate` (untouched); bounded **≤2 passes**; **tripwire + cross-family-judge** safety rails. **Report-only
by default**; a **per-finding human-gated fix** is applied by a **single writer** (the validators themselves stay
no-write). _Avoid_: calling it a module (it is always-available, not module-gated); saying it needs a freeze/plan;
routing it through `kata-orchestrate`; letting a validator write a fix (only the sole writer does, human-gated).

## Install & onboarding — final polish (D126, 2026-06-29)
**one-command install / bootstrap** (`install.sh` · `install.ps1` · `uninstall.sh` · `uninstall.ps1`, repo root):
The cross-platform front door — `curl|sh` (POSIX) or `irm|iex` (PowerShell) clone/seed then **invoke the existing
`tools/kata_install.py` engine** (the bootstrap scripts never re-implement install). Idempotent, no-cruft;
**`KATA_SRC`** overrides the source for **offline** install; an **uninstaller ships** alongside. The `curl|sh`
security caveat is **honest**: the checksum protects the **downloaded artifact** (download-then-run), **NOT the
pipe itself**. _Avoid_: "the installer" (name the engine `kata_install.py` vs the bootstrap scripts); implying
`curl|sh` is verified end-to-end (the network fetch is exercised, not proven); calling the engine new (it is
byte-for-byte untouched — the scripts wrap it).

**headless install surface** (the `kata_install.py` flags + exit codes):
The agent-friendly / non-interactive entry — ADDITIVE flags (`--yes`/`--non-interactive`, `--answers-json`,
`--json`, `--uninstall`, `--target-dir`) + non-TTY auto-skip, with **semantic exit codes** (0 ok · 1 not-confirmed
· 2 usage · 3 not-found · 4 permission · 5 conflict=non-kata-only). Machine JSON → stdout, human → stderr;
**idempotent re-install = exit 0 no-op** (deliberately **no `changed` field** — that would force an engine edit).
Autonomous-loop mode is **DEFERRED** (the build loop's commit/merge/fix gates stay human). _Avoid_: "the install
API"; expecting a `changed`/diff field; assuming it can drive an unattended build loop.

**kata_router / router stanza** (`tools/kata_router.py`; the marked block in a target AGENTS.md):
The pure stanza engine — `render`/`write`/`remove_stanza` perform a **`..`-guarded, idempotent marked-block
upsert** between `<!-- kata:begin -->` and `<!-- kata:end -->` (the **router stanza**, ~15 lines, instruction-
budgeted). `kata-onboard` (v0.2.0) gains an **opt-in, human-gated Step-3 item** that writes the stanza into the
target project's **canonical AGENTS.md**; the uninstaller removes **exactly that block**. _Avoid_: editing
CLAUDE.md (it stays a pointer, D5); hand-editing inside the markers; leaving an **orphan/unbalanced marker** (the
engine fails loud rather than risk the data-loss upsert edge).

**acceptance-criteria step** (`kata-initiate` step 2g + S2 gate value #9 + `intent_scaffold.acceptanceCriteria`):
The grill-for-goals polish — an **ADDITIVE optional `acceptanceCriteria`** field in `intent_scaffold` (byte-
identical BC when absent; **NOT required**) plus a `kata-initiate` step that **enumerates + confirms** the run's
acceptance/success criteria up front (start-with-the-end-in-mind). The S2 freeze-gate's value #9 is handled like
conditional value #8: an explicit **"no criteria for this run" PASSES** (no deadlock), while the verbatim
"blanket looks-good **FAILS**" rule is preserved — the gate is **strengthened, not loosened**. _Avoid_: treating
`acceptanceCriteria` as mandatory; reading the explicit-no-criteria path as a gate bypass.

## Install · update · polish — the hybrid update system (D127–D129, 2026-06-29)
**version stamp** (`.kata-version`):
The per-install identity record written at install/update — `{gitSha, suiteSemver, ref, installedAt, linkMode, platform}`
(stdlib `tools/kata_version.py`). The **install-level version surface** that did not exist before D128 (per-skill semver
in frontmatter was the only version data). The source the update/factory-reset/adaptation paths read to know "what is
installed and how." _Avoid_: deriving install version from per-skill frontmatter (that is per-skill, not the install).

**content-hash manifest** (`.kata-manifest.json`):
The companion to the stamp — a content-hash map of the managed slots (`kata_version.py`), the substrate for `is_pristine`
(has this skill been hand-edited since install?) and the orphan-slot sweep. _Avoid_: trusting mtime (content hash only).

**`--update` / `--check` / `--discard-local` / `--factory-reset` (`--reinstall`) / `--hard` / `--git-sha` / `--ref`**:
The D128 engine flags. `--update` re-pulls (via the bootstrap) + re-links/re-copies to the target ref in one step;
`--check` is **no-mutation** (report only); `--factory-reset`/`--reinstall` re-installs pristine (un-shadows forks/overlays,
D129); `--hard` is the confirm-gated destructive variant; `--git-sha`/`--ref` are how the bootstrap feeds the resolved
revision to the engine. **All git lives in the bootstraps** (`update.sh`/`update.ps1`); the engine never runs git — it is
**fed** `--git-sha`. _Avoid_: making the engine run git (the never-git invariant); treating `--check` as a mutation.

**M2 dirty-tree guard**:
The `update.{sh,ps1}` bootstrap safety: a dirty `~/.kata-home` working tree **ABORTS the update by default**; only
`--discard-local` proceeds (discarding local edits). `--check` never mutates. Minor-c non-git-clone homes are detected.
_Avoid_: pulling over uncommitted local work; assuming every home is a git clone.

**orphan-slot sweep** (`_sweep_managed_slots`):
The engine's **fail-closed** removal of host skill slots that are kata-managed but no longer in the suite (a skill renamed
/removed between install and update/uninstall). Closes PART-B Finding 5 (orphaned links surviving). _Avoid_: removing
non-kata-managed slots (scoped to managed only); leaving renamed-away slots behind.

**overlay store** (`<home>/.kata-overlay/overlay.json`):
The D129 parametric-adaptation store (stdlib `tools/kata_overlay.py`) — line-based **M4 frontmatter composer** + a
`materialized.json` record. Holds a user's **overlay** edits to a skill (parametric tweaks) **without mutating the
installed base**. The lightweight half of local adaptation (the heavy half is a fork). _Avoid_: editing the installed
base in place (overlays/forks exist precisely so the base stays pristine).

**overlay materialize + the two markers** (`_materialize_pass`):
The engine pass that **composes an overlaid skill onto a concrete host slot** at install/update, stamping two markers:
`.kata-managed` (kata owns this slot) + `.kata-overlay-materialized` (this slot is an overlay projection, not pristine).
_Avoid_: materializing without both markers (the sweep/shadow logic reads them); treating a materialized slot as pristine.

**M3 fail-soft**:
The overlay-materialize behavior when an overlay's **base skill is missing** — it **fails soft** (skips that overlay,
does not abort the whole materialize pass). _Avoid_: hard-failing the install on one stale overlay.

**local-adaptation mode** (`kata-improve`) + **`improve.allowUpstreamEdit`** + **adaptation_context**:
`kata-improve`'s D129 mode that routes a local edit by category into an **overlay** (parametric) or a **fork** (deep),
never an in-place base edit. **adaptation_context** is read from `.kata-version` (am I a real install or the dev repo?);
the **`improve.allowUpstreamEdit`** config rail gates whether an edit may touch the upstream base at all. _Avoid_:
hand-editing the base when adaptation_context says "install"; treating `allowUpstreamEdit` as on by default.

**supersedes / fork shadow + precedence (fork > overlay > pristine)** (`tools/kata_supersede.py`):
The D129 deep-adaptation layer — a **fork** fully shadows a skill. `kata_supersede.py` (`resolve_shadows`/`validate_shadows`,
stdlib, fail-closed) computes the precedence: a **fork** wins over an **overlay** which wins over the **pristine** base.
**validate STOPS before materialize** (a broken shadow halts the pass); **factory-reset un-shadows** (back to pristine).
`kata-promote` carries the shadow-binding. _Avoid_: materializing past a failed shadow-validate; letting an overlay win
over a fork.

**dormant-overlay NOTE**:
The informational engine NOTE emitted when an **overlay is shadowed by a fork** (so the overlay is present but inert —
the fork wins). Surfaced, never silently dropped. _Avoid_: treating a dormant overlay as an error; hiding the shadowing.

**stdlib-only-install-path invariant**:
The load-bearing rule that **every module on the install / materialize / shadow path must avoid `yaml`** (and avoid
importing `validate_skills`, which imports yaml) — because a real `uv run`/plain-python install runs from the home root
where **pyyaml is absent** (pyproject lives under `tools/`, not root). `kata_overlay.py` + `kata_supersede.py` were made
stdlib-only for exactly this reason; without it, overlays/forks **silently no-op** in a real install. _Avoid_: adding a
yaml import to any install-path module (it restores a silent-no-op deployment bug).

## Freeze/Float — contract edges (M1, spec `freeze-float-m1`, 2026-07-02; **operator-directed Milestone 2, D138**; P0 + P1 BUILT, P2 planned + re-gated)

The Freeze/Float doctrine's first sub-milestone — the **operator-directed Milestone 2** (D138; the doctrine was
ingested into the M1 pass — do NOT re-question its legitimacy). **Principle:** float only **layer C (scheduling)**;
layers A (intent) + B (contracts) stay frozen + human-gated — *drift lives entirely in the WHAT*. The win: a
contract-only dependent dispatches at freeze (parallel) instead of waiting for its provider. Sound only with 3
companions (pin+invalidation, stub lifecycle, edge-honesty). Phased **P0 (engine, done) → P1 (durable substrate,
done) → P2 (wiring + THE FLOAT — the behavior change; its own adversarial freeze-gate before merge)**.

**`builds_against`** (PLAN frontmatter, planned P2): `{ "<task>": [ "<contractId>@<surfaceHash>" ] }` — a **contract
edge** alongside `depends_on`. Treated as **satisfied at freeze** (the contract is pinned), so the dependent dispatches
immediately. Distinct from `depends_on` ("wait for the provider to integrate"). _Avoid_: an edge whose dependent tests
import provider *implementation* — that is really a `depends_on` (the M1-L5 edge-honesty check catches it).

**`contracts/<id>/`** (planned P2): a contract is one subdirectory, **owned by the PROVIDER** (one writer — preserves
disjoint-ownership). The provider authors a stub carrying the sentinel **`# KATA-CONTRACT-STUB`** at freeze and fills
real behavior in its own task, deleting the sentinel. The DEPENDENT only *imports* it. _Avoid_: giving the dependent
write-ownership of the contract (the original design collision the freeze-gate caught).

**surface-hash** (`contract_edges.surface_hash`, BUILT): the pin is the contract's **interface surface** — fn/method
signatures + return annotations + decorators + class headers — **not raw bytes**. Bodies are excluded, so a stub
body-fill does NOT flip the pin (M1-L8); an *interface* edit does. Format-invariant (autoformatter whitespace is a
no-op) and async-aware. **Residual (NOT machine-pinned, review-backstopped):** module constants, type aliases,
`__all__`, re-exports. _Avoid_: claiming a pinned constant is machine-enforced — it is not.

**`Kata-Supersede: <id>@<hash>` / `Kata-Invalidated: <task-id>`** (git commit trailers, **BUILT P1** in
`kata_restore.py` — NOT a new `kata_supersede.py`, that name is the unrelated install-domain skill-fork resolver):
the **git-durable** authorization + invalidation records (symmetric with `Kata-Task:`). A contract surface change is
authorized by a `Kata-Supersede:` trailer (parsed by `parse_supersede_trailers` → `{id: hash}`, hash lowercased to
match `contract_edges._EDGE_RE`; consumed by the P2 final gate). A re-opened integrated dependent gets a
`Kata-Invalidated:` trailer that `collect_integrated_tasks` **subtracts** (set-based, **over-dispatch-safe** per
D138 — a re-integrated invalidated task redundantly re-dispatches, never under-dispatches). A *malformed*
`Kata-Invalidated:` trailer is **surfaced with a loud NOTE, never silently swallowed**; the fail-closed authority for
malformed records is the P2 final-gate re-derivation (M1-L9). `parse_plan_tasks` also unions `builds_against` keys
(M1-L2) so a contract-only dependent is never dropped from restore. _Avoid_: putting invalidation state in `.kata/`
(gitignored, lost on the canonical lost-run — the v2 freeze-gate's headline catch); a new `kata_supersede.py`.

**`tools/contract_edges.py`** (BUILT, P0): the pure engine — `invert`, `invalidation_set` (both raise-on-malformed
`builds_against`, M1-L9), `surface_hash`, `surviving_stubs` (sentinel content scan; the dangling-import half is P2),
`edge_honesty`. Both scans **fail closed** on an unreadable file (D138 — `OSError` propagates, mirrors `surface_hash`).
**Zero wiring today → zero behavioral change (BC).** _Avoid_: wiring it into a run before P2's freeze-gate exists
(P1's durable substrate is now built).

## Context autonomy — the gauge-driven self-handoff loop (D146, 2026-07-04)

**smart zone** — the operating band of an agent's context window: above the *context floor* (enough
grounding loaded — kata-orient's three tiers complete — to produce well-grounded output) and below
the *rot ceiling* (the utilization beyond which quality degrades). All threshold policy in the
context-autonomy design targets keeping agents inside this band. Coined by the operator, 2026-07-04.
_Avoid_: "safe zone," "healthy context" (fuzzy).

**handoff** — a session-boundary durable artifact (`.planning/HANDOFF.md` family, protocol/handoff.md),
produced by kata-handoff in one of three kinds: `manual`, `self`, `boundary`. The ONLY thing called a
handoff. _Avoid_: calling dispatch briefs, worker final reports, or escalation payloads "handoffs" —
those are agent-exchange artifacts with their own contracts.

**startup load** — the conductor-authored dispatch payload (brief + packed orientation attachments)
measured as a fraction of the worker's window, estimated at dispatch time by the conductor. Excludes
worker-side read-ins (those are the worker's own budget consumption). >0.30 ⇒ over-briefing WARN;
>0.40 ⇒ over-briefed dispatch, split/slim mandated at plan time.

**work quantum** — the guaranteed processing budget of a dispatch: ≥40pp of the worker window above
startup load (TUNABLE). A plan-time sizing target — a well-sized task completes inside one quantum
and never rotates. Runtime: a soft budget with completion-awareness (finish chunk → checkpoint →
continue if the remainder fits under the 0.80 hard cap, else return a continuation report).

**continuation report** — a worker's return artifact when its task exceeds the quantum: last
checkpoint anchor + what remains + what was learned (the reasoning that commits don't carry). Input
to the pt-N+1 fresh dispatch (reuses the M4 kill+fresh-dispatch primitive). _Avoid_: "partial
handoff."

**trigger fraction** — the conductor's rot-ceiling threshold: default 0.70 of the HOST-REPORTED
effective window (gauge `total_tokens`, post-cap), one config key, shown in bootstrap's advanced
drawer, never interactively asked. Subagents have NO trigger fraction — theirs is derived
(startup + quantum).

**gauge** — the machine-readable context-utilization signal read by the conductor at wave
boundaries. On Claude: the statusline bridge file (superset schema incl. total_tokens when kata's
chained wrapper writes it). Stale (>300s) or absent ⇒ the deterministic rotation fallback, never
"assume fine."

**backstop** — the host's own compaction mechanism (the sole reset mechanism on Claude), recommended
(never silently set) to fire at trigger + gap. Kata owns the schedule and durability; the host owns
the act. Consent-gated apply path: `kata_install.py --install-hooks --auto-compact-window N` (D154).
_Avoid_: "backup," "the env var" (the settings.json key `autoCompactWindow` is the
recommendation vector).

**premium offer** — the mode==advanced, preflight-approved above-anchor elevation (e.g. Fable above
an Opus anchor) for critical + coding work classes only; recorded in kata.config `models.premium`
with the granting mode; lapses on mode change; failed premium dispatch OMIT-inherits, never re-offers.
_Avoid_: "+1" in prose (write "above-anchor premium").

**auto-context (rotation)** — the whole context-autonomy behavior as a run posture: unconditional
for one-shot delivery shape; ON-by-write-time-default with opt-out for incremental shapes;
absent-at-load ⇒ OFF (BC for pre-v0.2.1 configs).

## Advisor consult — the advisor-executor pattern (2026-07-19)
**Advisor consult** (`kata-advise`):
A **scoped, fresh-context, no-write consult to the Fable-class rung** (fable-target: anchor if already
fable/mythos-class, else the family ladder's FABLE rung via `advisor_rung_of` — never one-rung-above
arithmetic, never mythos by default) — the advisor-executor pattern applied to the loop.
The advisor THINKS on one narrow question; the executor keeps the wheel. Advisory, never authoritative:
advice never changes a gate verdict, is never auto-applied, never expands the frozen goal. Conductor-
dispatched only; workers request via an `advice-requested` escalation. Distinct from **Reason (the decider,
`kata-reason`)** — the deferred second-brain CONSULT decider; the model-consult surface is the Advisor now.
_Avoid_: calling kata-reason "the Advisor" (re-titled 2026-07-19); counsel; mentor.

**Advice payload** (`.kata/advice/<task-id>-<n>.json`, `protocol/advice.md`):
The **machine-ingestible** consult artifact the AGENT consumes (conductor → redispatch brief / requesting
planner) — diagnosis · recommended approach · risks · citations · optional illustrative sketch marked
non-authoritative. Automated within execution; the human sees only an after-action rollup in the report.
_Avoid_: a human-facing advice doc on the hot path; applying a sketch verbatim.

**Advisor grant** (`advisor.approved` — the SOLE advisor legality record):
The recorded consent that makes advisor consults legal — fully DECOUPLED from `models.premium` (which is
byte-untouched by the feature). Advanced mode ⇒ a veto-able consent question at BOOTSTRAP composition
(pre-planning, so planning consults are legal); standard mode ⇒ the ONCE-PER-RUN preflight opt-in ask
(post-freeze, pre-execution; headless ⇒ default OFF + surfaced note, never blocks). Legality = a sibling
gate in `kata_models` (approved ∧ event ∈ ADVISOR_EVENTS ∧ mode-arm ∧ rung-arm; at-fable anchors inherit,
sub-fable anchors elevate to the fable rung via `advisor_rung_of`). NO-FIRE ⇒ unadvised-proceed, surfaced — never a consult
without consent, never a block. _Avoid_: routing advisor legality or spend through `models.premium` /
the premium pool (S-16/S-20); a blanket standard-mode premium unlock.

**Advise-first ordering**:
The failure-threshold contract: 2 gate rejections ⇒ scoped consult FIRST (same worker rung, advice rides
the redispatch brief); a 3rd rejection ⇒ the existing D150 +1 bump WITH the standing advice. Consult and
bump are ordered consequences of one counter. _Avoid_: bump-first; both-at-once (not the default).

**Unadvised-proceed**:
The advisor's fail posture: consult dispatch failure or budget exhaustion ⇒ surfaced board NOTE + the loop
proceeds WITHOUT advice — advisory machinery never blocks and never gates (CA-L30-style loud lapse).
_Avoid_: retry ladders for a failed consult; silent lapse.

## Quota-resilience (v0.4.0 Tier 1+2)
**Park-and-tell**:
The quota-exhaustion response on the primary dispatch path: on a classified provider signal, write the
`human-required` escalation + breakthrough alert + an automatic handoff (`kind: self`, `trigger: quota`),
stop cleanly at the boundary, and let `/kata-resume` pick up. NEVER poll, retry-after, or downgrade the
model (quota resets take wall-clock hours; the R2 anti-retry rule). _Avoid_: retry loop; auto-resume;
fallback-to-cheaper on quota.

**Provider signal (classified)**:
A clean dispatch-result error the `kata_quota` classifier recognizes — reason ∈ `rate-limited` /
`quota-exhausted` / `auth`, read from the RESULT envelope's stderr/error/raw text (dispatch-result
classification is the ONLY signal source; no host surfaces plan quota). Distinct from a generic failure.
_Avoid_: conflating with `budget-exhausted` (that is kata's OWN premium/advisor spend budget, a different
thing — the same-word hazard).

**Lapse (run-wide)**:
Stop using a dispatch lane/subsystem for the run's remainder. Fires on the FIRST classified provider
signal, or 2 consecutive generic dispatch failures (`provider-unavailable`), or an operator `KATA_OFF`
directive (`operator-directed`). Optional subsystems lapse-and-continue (fall back per LD7); the primary
path parks. _Avoid_: per-task-only lapse for a run-wide condition; silent lapse.

**KATA_OFF**:
The operator kill-switch verb — a directive line (`KATA_OFF advisor` / `KATA_OFF provider[:name]`) in the
EXISTING STEERING Active-directives grammar, parsed by `kata_quota.parse_kill_switch` over the
`kata_steer` reader output (`kata_steer` unchanged). A malformed use surfaces loudly, never vanishes.
_Avoid_: per-subsystem bare verbs (`ADVISOR_OFF`); a new steering file.

## Codex host parity (spec `codex-host-parity`, 2026-12-27; verified on macOS in small trials)
**Surface**:
Where a Codex session runs: the **Codex CLI** (interactive and `exec`) or the **Codex app**. Each is verified
separately. _Avoid_: platform (that is `target.platform`); "Codex works" without naming the surface.

**Conducting host**:
The tool whose session runs the conductor: Claude Code or Codex. A run is resumed only on the host that started it.
_Avoid_: driver; platform.

**The Kata command**:
The one installed program that does a Codex-built run's local Git work: worktrees, checks, commits, merges and cleanup.
It has no push. _Avoid_: commit helper; Kata CLI.

**Run record**:
A run's durable account of what it created, checked and committed, kept beside Git's own data and outside every
worktree. Git wins if the two disagree. _Avoid_: run state (`.kata/state.json`, a different file); log.

**Run lock**:
The marker that a run is open in this repository. Age alone never releases it. _Avoid_: claim; semaphore.

**Integration worktree**:
The run's own checkout, where checked task work is merged and evaluated. It is never the operator's main checkout.
_Avoid_: staging branch; main worktree.

**Starting check**:
The run of the project's own tests and hooks before building starts, showing what already fails. _Avoid_: baseline
(the version-up starting commit); pre-flight (dependency provisioning).

**Skipped test**:
A named test the operator chose to leave out of one run. Always reported as "not run", never as passed.
_Avoid_: waived test; ignored test; known failure.

**Expected to fix**:
The operator's optional choice that a named test, already failing at the start, must pass by the end of the run.
_Avoid_: skipped test (never counted as passed); xfail.

**Hook waiver**:
The operator's choice to skip one named commit hook for one run, or for one commit if it fails mid-run.
_Avoid_: bypass; `--no-verify`.

**Confirmed stopped**:
The worker's turn has ended and no program of its own was found still running. Anything less is **unconfirmed**, and no
replacement starts. _Avoid_: interrupted; killed.

**Parked task**:
A task held for an operator answer. Its work is kept, its dependents wait and other work continues. It is not
**Park-and-tell**, which stops the whole run on a quota signal. _Avoid_: blocked; failed.

**Unattended**:
The operator's stated choice, at run start, that nobody will answer questions. Never inferred. _Avoid_: autonomous;
headless.

**Push block**:
The temporary guard, added with the operator's agreement, that refuses pushes while a run is open. It prevents mistakes,
not a determined bypass. _Avoid_: push protection (GitHub's term).

**Safety copy**:
The copy of the operator's uncommitted files taken at run start. _Avoid_: backup; snapshot (recovery snapshots are
separate).

**`UNVERIFIED`**:
The overall result when a criterion was not observed, for example because only a skipped test covers it. Neither pass
nor needs-work; the operator decides. _Avoid_: soft pass.

## Clean-room import (D30)
**Clean-room scrub gate**:
The mandatory work-linkage/AWS-IP scrub every MindBridge→KataHarness feature import passes before merge —
no AWS-internal identifiers, no AWS IP, a fresh-context work-linkage adversarial pass (HOLD on any leak),
and fresh in-repo commits (no grafted fork history). KataHarness stays the independent, public, non-AWS
version. _Avoid_: porting the AWS implementation verbatim; grafting MindBridge branch history; pushing any
private migration branch.

## Architecture principle
**Prose-first, scripts-when-optimal**:
The KataHarness engineering default (operator-set, 2026-07-26 — **supersedes the earlier
"script-where-deterministic" wording, which overstated the default**). Behavior lives in **prose** the
model interprets; a mechanism is converted to a **script** (`tools/*.py`, pure stdlib, tested, gated)
when a script is demonstrably *optimal* for it — not merely because the mechanism happens to be
rule-decidable. Prose is the medium; a script is an optimization with a burden of justification.

**What makes a script optimal** (the test, not a vibe — see `KH-T05`): the mechanism **gates, scores,
orders, hashes, or writes a durable artifact** AND at least one of — it must produce the same bytes
twice to be auditable · it must be able to FAIL a gate rather than advise · it must be verifiable by a
test rather than by re-reading · it runs often enough that the LLM round-trip is a real cost.

**The counter-evidence that keeps this honest** (2026-07-25 verification sweep): every subsystem here
with a real code owner came back working; every invariant that lived only in a `SKILL.md` sentence came
back unverifiable or quietly broken. Prose-first is the default, **not** a licence to leave an
enforcement obligation in prose. Where a rule must be *enforced*, that is a strong signal a script is
optimal.

_Avoid_: assuming a script is required merely because a decision is deterministic; leaving a
gate/score/hash/enforcement obligation as prose because prose is the default.
_See also_: "context-as-code" (behavior in model-interpreted prose — the fork's architecture, adopted
there under host constraint rather than by choice).
