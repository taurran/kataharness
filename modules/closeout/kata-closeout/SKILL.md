---
name: kata-closeout
description: >-
  Back-half closeout that tracks a completed run's machine artifacts, composes a goal-anchored human-reviewable
  report (plain-language what-changed-and-why, by goal-aspect, before any path or gate number), offers the
  understand-map (opt-in), runs the human decision gate (satisfied / commit-push-merge / run-again or
  build-new / undo by leaving the run's branch unmerged), and hands the decision to the conductor's loop-back — never gates
  correctness.
license: Apache-2.0
version: 0.3.1
category: handoff
status: beta
agnostic: true
cost-weight: 2
allowed-tools: [Read, Grep, Glob, Bash, Write]
source: new (KataHarness original — Phase 2 Kata Loop back-half, D89/DESIGN §3)
tags:
  - kata/handoff
  - kata/module/closeout
  - closeout
  - human-gate
  - never-gates
---

# kata-closeout — the back-half closeout skill

`kata-closeout` owns the **back half of the Kata Loop**: it runs **after** the [[kata-evaluate]]
default-FAIL gate, tracks the run's machine artifacts, delivers a goal-anchored report (§5 skeleton,
plain-language-first), offers the comprehension map, runs the human decision gate, and hands the
decision to the conductor's loop-back. It **never gates** — gating stays with [[kata-evaluate]]
(spine principle #4, DESIGN §3). Voice: `protocol/persona.md`.

## Hard boundary — it reports, it never gates

The default-FAIL gate is and stays [[kata-evaluate]]. `kata-closeout`:
- Reads the gate's verdict — verbatim, not re-derived — from the kept answer of `krun verdict` ([[kata-evaluate]]), or from the evaluator's own report on a run
  without a run record. `.kata/RESULT.json` holds the numbers and no verdict.
- Surfaces a NEEDS_WORK verdict to the human as a clear finding; it does not override it.
- Never confers a pass/fail verdict of its own.
- Carries out git actions (commit/push/merge) **only on explicit human approval** — never
  autonomously. The one commit it makes by itself is the closeout commit on the run's own branch.

## End order
On a run with a run record, everything below happens in this order. `<run>` is the run record's folder, `<common>/kata/runs/<run-id>/` (`protocol/state.md`, *The run record*).
`<integration worktree>` is `integration.path` in `<run>/record.json`. On a run without a run record, do Steps 1 to 5 as they stand; there is nothing for `krun` to do.

Write nothing in the integration worktree while a fingerprint of the evaluator or the red team is open, except the evaluator's result and `evaluator.md` in `.kata/reports/evaluation/`.

1. **Save the evidence**, once the overall result is there: `krun save --name RESULT.json --from "<integration worktree>/.kata/RESULT.json"`. If the run has one, also
   `krun save --name concurrency.json --from "<integration worktree>/.kata/concurrency.json"`. The next run reads these copies.
2. **Telemetry row**, only if the run built one: `krun save --name telemetry-row.json --from "<file with the row>"`. Attended, ask whether it may go into the repository:
   `krun question --scope run --text "May this run add its row to .planning/telemetry-ledger.md? Answer approve or no." --option approve --option no`, then
   `krun answer --id <id> --answer "<the operator's own words>"`. Only the answer `approve` opens the ledger. Then append exactly that row as the last line of the ledger in the integration
   worktree. After any other answer, and in an unattended run, the row stays in the record; say so in the report.
3. **Write** the report (Steps 1 to 2b) and the handoff (Step 5) in the integration worktree. Then `krun save --name closeout.html --from "<integration worktree>/.kata/closeout.html"`.
4. **Commit** the documents. Read *What a committed file may hold* first.
   - When Codex conducts, or Codex workers built something:
     `krun commit --kind closeout --file .planning/specs/<run-id>/CLOSEOUT.md --file .planning/HANDOFF.md --message "<message>"`. Give each other document that changed its own
     `--file`, such as `DEFERRED.md`. Only after the answer `approve`, add `--file .planning/telemetry-ledger.md`.
   - When Claude Code conducts Claude workers only: commit the same files with ordinary Git in the integration worktree. The message ends with the two lines below. Then
     `krun record-commit --kind closeout --commit <full commit id>`. If that is refused, correct the files, amend the commit and register it again.

     ```text
     Kata-Run: <run-id>
     Kata-Kind: closeout
     ```
   - Exit 2: nothing was committed. Read the refusal, and never go around it. `private-content` names each file and line that holds a path of this machine or a session id: correct the text.
   - Exit 3, `main-changed`: ask the operator, record the answer with `krun choice`, repeat the call. `hook-not-passed`: a hook cannot be skipped for this commit. Correct what it
     complains about and repeat. If that is not possible, the commit is missing: say so in the closing message, leave the files where they are, and go on.
5. `krun sweep`. It removes finished task worktrees and temporary copies, and says what it kept.
6. **Tell the operator**: the summary (Step 2c) with what the sweep kept, the offer of the map (Step 3), the decisions (Step 4). If a map was made:
   `krun save --name understand.md --from "<integration worktree>/.kata/understand.md"`. The handoff is committed already, so record each decision in the run:
   `krun question --scope run --text "<question>" --option "<first>" --option "<second>"`, then `krun answer --id <id> --answer "<the operator's own words>"`. If the operator wants something
   corrected in this run, go back to [[kata-orchestrate]] before the next step, and start again at 1 afterwards. Unattended, the decisions stay open in the handoff.
7. `krun close`. It sweeps once more, then removes the run's packages, the integration worktree and the push block, and releases the lock. No branch is deleted.
   - Work is parked or unfinished: `krun close --incomplete`. The integration worktree, the parked work, the push block and the lock stay, and the run can go on later.
   - Exit 2, `still-running`: a worker may still work. Stop it first.
   - Exit 5: something is left that nobody can explain. The run is closed all the same, and its quality result stays as it was, but the closeout is not clean. Name each entry
     of `unexplained`, and delete nothing.
   - In a sprint series run only `krun sweep` between sprints. `krun close` comes after the last one.
8. **Closing message** in the chat, from the answer of the last call (table below) and `<run>/sweep.json`: what was removed, what was kept and why, the branches, the changed references.
9. **Publish** only now, and only if the operator asked for it (Decision 2): `git push -u origin kata/<run-id>/integration`.

### What `krun close` answers
`krun sweep` answers the first four. Kata appends each answer to the list in `<run>/sweep.json`, with `at` and `op`.

| Field | What to tell the operator |
|---|---|
| `removed` | Each with `type`, `name`, `why` and `size` in bytes. `undeclared` names `dist`, `build`, `coverage` or `.next` folders that went with it although no plan declares them: name each one. `saved` names small ignored files that nobody knew: copies are in the archive of the run |
| `kept` | The same fields. Name each one with its reason and size. Kept with a reason is a clean end. Has `freed` and `deleted` when its build output went |
| `unexplained` | The same fields. Name each one. Only these make exit 5 |
| `branches` | `name`, `commit` and `merged`: whether the integration branch contains it. Kata deletes none |
| `references` | `name`, `before`, `after` and `why`: each branch, tag or remote-tracking reference that changed since the start without a logged command. It can be the operator's own work. Ask; do not judge |
| `pushBlock` | `removed`; `active` after `--incomplete`; `declined` or `unavailable`: there was none; `no longer active`: somebody changed the hook, so it was left in place, and the operator has to look at it before a push |
| `safetyCopy` | `removed`, `none`, or `kept`: files in the main checkout changed during the run, so the copy from the start stays in `<run>/safety/` |
| `lock`, `incomplete` | `released`, or `kept` after `--incomplete`: then this run is still open |

## What a committed file may hold
This holds for every file of a closeout commit: the report, the handoff, `DEFERRED.md`, `ASSUMPTIONS.md` and the others. The repository may be public.

- Only paths relative to the repository, no session id, no home folder. Kata refuses the commit otherwise. The recorded command, the end of its output and the entries of `sweep.json` hold full paths, so do not
  copy them in as they are.
- Quote the operator only where the quote belongs to a listed skip (a test), waiver (a hook), test that is expected to be fixed, or accepted change. **Kata does not check quotes, so you have to.** No other answer
  goes in: not those in `beginAnswers`, not those to ordinary questions, not one that names a person. Say what was decided, in your own words.
- For the full log and the sweep result, name the place: `<run>/` as `kata/runs/<run-id>/` in the common Git folder. Say that it is on the operator's machine and not in the repository.

## Copies left in the main checkout
`freeze` copied documents from the operator's checkout into the run's branch and left the originals there. Kata never deletes them. For each one (`--from-main` in the `commit` lines of `actions.jsonl`, or, on
Claude Code, the files of the freeze commit that are untracked or changed in the main checkout):

1. Compare, in the main checkout: `git hash-object <file>` with `git rev-parse kata/<run-id>/integration:<file>`. Equal ids mean equal content.
2. Tell the operator by name: "matches" or "differs". Git refuses a pull that would overwrite an untracked file. So before pulling the merged branch, the operator moves a matching copy away or deletes it, and keeps
   a copy that differs under another name.

`INTENT.md` and `kata.config` also stay there. They are never committed, so they need nothing.

## Step 1 — Track everything

Consume the three F1 machine artifacts written to `.kata/` by `tools/gate_emit.py`:

| Artifact | Path | What it contains |
|---|---|---|
| Gate result | `.kata/RESULT.json` | `gateName`, `exitCode`, `passed`/`failed`/`skipped`, `stdoutTail`, `baselineSha`, `resultSha`, `utc` |
| Footprint manifest | `.kata/footprint.json` | `footprint`, `changed`, `inFootprint`, `outOfFootprint`, `withinFootprint`, `diffstat` |
| Mutation proof | `.kata/mutation.json` | `records`, `allNonVacuous` — **required for a code-bearing run** (its absence makes [[kata-evaluate]] rubric item 1 NEEDS_WORK); legitimately absent only for a pure data/config/docs run |

Read all three with `Read` (or `Bash` for `cat` / `jq` formatting). They lie in the integration worktree. `.kata/RESULT.json.baselineSha`
is the commit the run started from. Then go through `<run>/record.json`, `<run>/actions.jsonl` and `<run>/results/` with the table in [[kata-report]],
*What every report must list*. Do **not** reconstruct counts from
prose — the artifacts are the record. If any artifact is absent, note it explicitly as a gap in the
report; the "reports, never gates" principle still applies.

Also read the frozen `INTENT.md` to retrieve the plain-language goal statement for Step 2.

## Step 2 — Report (§5 skeleton — in order, always)

Compose `kata-report` over the consumed artifacts, passing the three artifact paths. `kata-report`
produces **both tiers** (defined in `skills/evaluate/kata-report/SKILL.md`):

1. **The concise CLI summary** (Tier 1) — persona voice, goal-anchored essentials.
2. **The full report content** (Tier 2) — the complete M5 skeleton keyed to the `{{TOKEN}}` contract.

After composing report content via `kata-report`, carry out the following emit/render/link sequence
**before** presenting anything to the human.

### Step 2a — Emit `CLOSEOUT.md` (source-of-truth)

Write the full Markdown report to `.planning/specs/<run-id>/CLOSEOUT.md` in the integration worktree. This is the durable source-of-truth artifact.
It carries the complete M5 skeleton in plain text: goal restated · what-changed-by-aspect · did-it-hit ·
risks/uncertainties · evidence links + diffstat + gate numbers + SHAs · offered undo. After it come the complete list from [[kata-report]]
(*What every report must list*) and the limits that apply (*Honest limits*). It is committed with the run (*End order*, 4).

At the end of a segment without a run record the two files are `.kata/CLOSEOUT.md` and `.kata/closeout.html`, and nothing commits them.

### Step 2b — Render `closeout.html` (in-context token fill — no Python)

Load the committed HTML template at `modules/closeout/resources/closeout-report.template.html` (from this skill's folder, with its link
resolved: `../resources/closeout-report.template.html`) by
reading it in-context with the `Read` tool. Then **substitute every `{{TOKEN}}`** from the report
content assembled in Tier 2:

1. Read `modules/closeout/resources/closeout-report.template.html` in full.
2. For each token listed in the template's leading HTML comment (reproduced here for reference):
   - `{{RUN_TITLE}}` — short human-readable title (goal phrase + run date; from `INTENT.md` + `RESULT.json`).
   - `{{VERDICT_BADGE}}` — the full `<span class="badge badge--{STATE}">{LABEL}</span>` element, where
     STATE is one of `pass` / `unverified` / `needs-work` / `partial` and LABEL is the overall result as it
     stands. [[kata-report]] says which goes with which. Never re-derived.
   - `{{GOAL}}` — the restated goal in 1–2 plain-language sentences (from frozen `INTENT.md`), persona
     voice (`protocol/persona.md`): "You wanted X."
   - `{{CHANGED_BY_ASPECT}}` — **repeatable block**: one `<div class="aspect-block">…</div>` per
     goal-aspect. Each block contains an `<h3 class="aspect-heading">` heading and a `<p>` body in
     plain language (no file paths, no gate numbers). Concatenate all aspect blocks and substitute the
     full concatenation for this single token. The template's HTML comment documents the repeatable-block
     pattern; follow it exactly.
   - `{{HIT_ASSESSMENT}}` — honest 1–3 sentence assessment; quotes the `kata-evaluate` verdict verbatim.
   - `{{RISKS}}` — warning tiles (or an HTML `<ul>…</ul>`) of risks and exercised-not-proven caveats (≥1 item), and one for each
     skipped test, skipped hook, test expected to be fixed, accepted change and unverified criterion.
   - `{{EVIDENCE}}` — an HTML linked list of evidence artifacts (gate result path, diffstat, footprint
     manifest, mutation-proof if present, findings files). Linked-not-dumped.
   - `{{BACKOUT}}` — plain-language undo: leave the branch `kata/<run-id>/integration` unmerged. No command.
   - `{{GATE_NUMBERS}}` — pytest result + validator result quoted verbatim from `.kata/RESULT.json`.
   - `{{SHAS}}` — `<baselineSha> → <resultSha>` pair from `.kata/RESULT.json`.
   - `{{TIMESTAMP}}` — UTC ISO-8601 timestamp of the closeout moment (system clock at emit time).
3. Perform the substitutions **in-context** — the agent holds the template text and replaces each
   `{{TOKEN}}` with its resolved value. No Python, no shell script, no external rendering tool.
4. Write the fully-substituted HTML to `.kata/closeout.html` in the integration worktree with the `Write` tool, without the
   template's leading comment. Every `{{TOKEN}}` must be replaced; none may remain in the final rendered artifact.
5. Save it to the run record (*End order*, 3). `<run>/closeout.html` is the copy that stays.

The `Write` tool (added to `allowed-tools` in the frontmatter) is used only for the files of a closeout commit and for
`.kata/` run artifacts, all in the integration worktree. Never write into the operator's checkout or into `<run>/`.

### Step 2c — Present the concise CLI summary (Tier 1), ending with the link

Present the **Tier 1 concise CLI summary** in-conversation, in the persona voice defined in
`protocol/persona.md`. The summary covers the §5 skeleton essentials (goal · what-changed-by-aspect
in 1–2 lines · did-it-hit · top risks · everything skipped, waived or not seen · undo) and **must end with a clear link line**:

```
Full report: <run>/closeout.html
Markdown:    .planning/specs/<run-id>/CLOSEOUT.md on branch kata/<run-id>/integration
```

Write `<run>` out as the full path here. What the sweep kept stands above the links.

This ending link line is a hard requirement (PLAN M1). It makes the durable artifact discoverable to
any operator or tool that can open a file path. Do not omit it.

### Step 2d — Carry forward to §5 order (below)

The §5 sections below remain in order for the full in-conversation report when the operator asks for
detail. In a two-tier run, the concise summary (Step 2c) is the default in-conversation account;
the §5 detail is available on request and is fully captured in `CLOSEOUT.md`.

### §5.1 — Goal, restated

Open with the goal in plain language, taken directly from the frozen `INTENT.md`:

> "You wanted [goal statement from INTENT.md]."

No preamble. One or two sentences.

### §5.2 — What changed and why it matters to you (lead section — before any path or gate number)

Present the change story in **plain language**, organized **by goal-aspect** — the dimension of the goal
each change served. Each parallel worker's result folds into the goal-aspect it served.

- Group changes under headings like "To give you X, I…" or "To handle Y, I changed…"
- No file paths in this section. No gate numbers. No internal stage names (GRILL/FREEZE/…).
- If `kata-evaluate` returned NEEDS_WORK, report plainly what did not land: "I attempted X but it did
  not pass the check — here is what the check found." Never minimize or reframe a NEEDS_WORK.

This is the WS-5 hard requirement: plain-language what-changed-and-why leads every closeout.

### §5.3 — Did it hit the goal?

Honest assessment against the restated goal: fully / partially / here is the gap. One paragraph.
Quote the overall result verbatim (*Hard boundary* says where it is) — do not paraphrase it or confer
your own pass/fail. A NEEDS_WORK is reported plainly, never overridden. `UNVERIFIED` is reported as "not a pass, not a failure", with
each criterion that nobody saw.

### §5.4 — Risks and uncertainties

Name what is not fully certain, what is *exercised-not-proven* (run once end-to-end but no automated
regression), and what could bite. Follow the `protocol/persona.md` honesty norms: do not upgrade
"exercised" to "proven"; do not claim gated-off capabilities are live.

### §5.5 — Evidence, linked not dumped

For whoever wants to dig — list by path, do not re-transcribe:
- `<run>/RESULT.json` (gate result) and `<run>/evidence/<N>/` (all gate evidence, `<N>` is the evaluator's fingerprint)
- `CLOSEOUT.md` (the full Markdown report — source-of-truth) and `<run>/closeout.html` (the rendered HTML report)
- `<run>/actions.jsonl` (every command) and `<run>/sweep.json` (what was removed and kept)
- `<run>/understand.md` — **only if** the understand-map was generated (Step 3 is opt-in)
- Any findings files (DEFERRED.md, ASSUMPTIONS.md, etc.)

### §5.6 — Your options (offered choices)

Present the options in plain language as explicit choices:

1. **Keep it** — commit / push / merge (the existing human-gated git actions; see Decision 2 below).
2. **Iterate** — run again (version-up) or build something new.
3. **Undo the whole run** — "Leave the branch `kata/<run-id>/integration` unmerged. Your own checkout holds no commit of this run."
   (See Decision 4, below.)

**Foreground option 3 when the human is not satisfied** with the result.

### Note on richer native rendering (M8 — deferred adapter work)

The CLI summary names the clickable `closeout.html` path; terminals and GUI shells make file
paths openable. Richer native rendering — a Claude `Stop`/`SessionEnd` hook that surfaces the report
automatically, a statusline verdict line, or per-tool equivalents for Codex/Kiro/Quick via their
adapters — is **out of scope here** and captured as a follow-up (PLAN M8).

## Step 3 — Offer the understand-map (opt-in)

**Offer** [[kata-understand]] to the human after the report is presented. This step is opt-in per run —
the human may skip it. When accepted:
- `kata-understand` produces a structured comprehension map of what changed + what was built, backed by
  the `kata-graph` runtime (graph-backed primary path; git/diff light fallback when the graph is
  unavailable).
- It is a comprehension aid, not a re-evaluation. It never blocks or gates.
- When run, it writes the map to `.kata/understand.md` in the integration worktree and saves it to the run record. That copy
  outlives `krun close`, and [[kata-loop]]'s loop-back carries it forward.

## Step 3b — debug-run confidence report (ADDITIVE — debug run only; BC: absent `kata/module/debug` ⇒ silent no-op)

**If `kata/module/debug` is in the run's `modules`**, after the standard report (Step 2) and the opt-in
understand-map (Step 3), **offer/compose** [[kata-debrief]] to produce the **LD12 debug-run confidence
section** and fold it into the closeout deliverables alongside the standard report. When `kata/module/debug`
is absent this is a **silent no-op** (the module degrades gracefully, like every optional module); the general
closeout is **byte-for-byte unchanged** — this section fires **IFF `kata/module/debug` ∈ modules, NEVER off
`runShape` and NEVER off `target.kind=="existing"` alone** (those fields are also set by version-up; keying on
them would break BC for version-up/greenfield/one-shot closeouts).

[[kata-debrief]] is the LLM-judgment author/renderer for the LD12 report. It renders the four LD12 elements —
the per-module **confidence map** (assessed / low-confidence / skipped, labeled "heuristic (v1, uncalibrated)"),
the **deviation → fix → pinning-test** traceability rows, the **regression + security proof** (drift PASS +
characterization suite green + new pinning tests + mutation non-vacuous + real Snyk before/after), and the
**recommendations list + offered follow-on version-up/sprint** handoff — and states the §5 behavioral-only,
LD5 heuristic-confidence, and n=0-live honesty in every output. It produces both tiers in the `kata-report`
shape, so its debug section is folded into **`CLOSEOUT.md`** (Step 2a source-of-truth) and
**`closeout.html`** (Step 2b render) next to the standard §5 report content. Where [[kata-debrief]] names the old places
in `.kata/`, these two files are meant. `[[kata-debrief]]` is a
**forward reference** resolved at integration (built by Slice B in the same wave — expected not to exist during
this slice's editing; no broken-wikilink concern at this stage, the same convention P2b used for
`[[kata-characterize]]`).

**It still never gates** — gating stays with [[kata-evaluate]] (Hard boundary above; spine principle #4). This
section only adds a report section and an **offered** follow-on; it confers no verdict and overrides no
NEEDS_WORK. The two debug follow-ons reuse the **existing** decision gate below — **no new git path, no new
decision**:
- The **offered version-up/sprint** follow-on is surfaced in the existing **Decision 3** (loop disposition) —
  handed to the [[kata-loop]] conductor's loop-back, never auto-started.
- Committing the **left-behind characterization suite** (authored into the target repo by `kata-characterize`)
  is surfaced via the existing **human-gated Decision 2** git actions — under the same behavioral guard
  (diff-first / explicit approval), never autonomous.

## Step 4 — Human decision gate

Present the four decisions in sequence. Carry out only what the human explicitly approves.

### Decision 1 — Satisfaction

> *Are you satisfied with this run's output?*

- **The result is `UNVERIFIED`** → before you ask, name each criterion that nobody saw, by name, and say why. It is not a pass. The operator decides whether to
  look at it, to accept the open point, or to stop. Never decide it for them, and never go on to the next sprint by yourself.
- **Satisfied** → proceed to Decision 2.
- **Not satisfied** → surface the specific NEEDS_WORK items from the evaluator's report + the `kata-report`
  drift ledger; foreground the undo (Decision 4) as a first-class plain choice: "Leave the branch
  `kata/<run-id>/integration` unmerged." Let the human decide whether to undo (Decision 4),
  loop (Decision 3), or stop.

### Decision 2 — Git actions (only if satisfied or explicitly requested)

> *Commit / push / merge?*

Ask now, act after `krun close`: until then the push block refuses every push. After `krun close --incomplete` the push block stays, so nothing is published yet. If
`pushBlock` is `no longer active`, look at that hook with the operator first, and never skip it. `krun` never pushes. Use ordinary Git, with its own approval.

Present the available git actions based on the current branch state (read via `Bash git status`):
- **Commit** — on a run with a run record the work is committed already. This is only for files that no commit of the run holds, for example the
  suite that Step 3b names: show them, stage them by name in the integration worktree, and commit with a conventional commit message. `krun close` keeps that worktree as long as
  it holds uncommitted files.
- **Push** — push the branch `kata/<run-id>/integration` to the remote (only after explicit approval).
- **Merge** — merge to the target branch (only after explicit approval; present a dry-run diff first).
  When the target is the default branch (`master`/`main`), the route is [[kata-gitops]]: push the run's
  branch, open a pull request, wait for CI and review, and merge on the platform only on the human's yes —
  never a local merge into the default branch followed by a push.

Carry out **only the actions the human selects**. Never auto-push or auto-merge. The git actions are
**human-gated** (spine principle #2 — no plan drift; no autonomous git actions beyond commit).

### Decision 3 — Loop disposition

> *Run again (version-up) or build something else?*

- **Run again (version-up)** — the next cycle re-enters the initiation module with this run's context as
  baseline: the understand-map (`<run>/understand.md`), the report, and any lessons. The [[kata-loop]]
  conductor carries this context into the next cycle's [[kata-initiate]] (see kata-loop's loop-back
  Path A).
- **Build something else** — a fresh initiation. The conductor starts a new loop cold.

Hand the human's decision to the conductor's loop-back as a durable artifact (written via [[kata-handoff]]).

### Decision 4 — Undo (human-gated, never autonomous)

> *Undo this run?*

Offer this in plain language:

> "Leave the branch `kata/<run-id>/integration` unmerged. Kata made no commit in your own checkout, so nothing has to be taken back there."

- Nothing has to be run. Say which documents are still in the main checkout (*Copies left in the main checkout*).
- Kata deletes no branch. If the operator wants the run's branches gone, name them (`branches`), and delete only what the operator names, after a clear yes.
- For a segment without a run record, name the branch that really holds the commits. If that is the operator's own branch, say so: then the way back is a revert too.
- If the branch was merged in the meantime, the way back is a revert through a pull request ([[kata-gitops]]). It needs the same explicit approval as a push.
- Never reset a checkout to an earlier commit. That could destroy work of the operator that is not part of the run.

**Foreground Decision 4 when the human is not satisfied** with the result (§5.6 / Decision 1 not-satisfied
path). It is a first-class option, not a footnote.

## Step 5 — Compose the two-way handoff

Compose [[kata-handoff]] for the session boundary. On a run with a run record it is written before the closeout commit and goes into it (*End order*, 3 and 4), with the operator's
decisions still open. What the operator decides after that goes into the run record. The handoff MUST include:
1. **Read-in order** — the canonical files to load to rebuild context.
2. **State** — branch / commit SHA / the gate result (`exitCode`, `passed`/`failed`/`skipped`).
3. **What shipped** — concretely, with paths from `.kata/footprint.json`.
4. **NEXT STEP** — the conductor's loop-back disposition (run-again or build-new) with enough context for
   the next session to start doing, not deciding.
5. **Open decisions for the human** — anything deferred or unresolved.

## Backward-compatibility and spine

- Closeout is **additive**. Absent the closeout module, the harness completes with `kata-evaluate` as today.
- The default-FAIL gate is **never weakened**: closeout never converts a NEEDS_WORK to a pass.
- The [[kata-loop]] conductor (Phase 3) sequences this skill and owns the loop-back; closeout hands it the
  human decision and the loop-back context payload.
- `allowed-tools` includes `Bash` only to read run artifacts, to call `krun`, to make the closeout commit and to carry out human-approved git actions.
  It never executes target code. `Write` is included only for the files that Step 2b names. **Note (known limitation):** `Bash` cannot be restricted to specific git subcommands in
  frontmatter, so the "never auto-push/merge" rule is a **behavioral** guard (human-gated
  above), not a structural one. Treat any push/merge/reset without explicit human approval as a
  conformance violation.
