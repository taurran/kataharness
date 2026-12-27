# protocol/handoff.md — durable handoff artifact schema

Canonical shape for the two-way, git-committed handoff produced by [[kata-handoff]]. Unlike the board/state
(machine, `.kata/`), the handoff is a **durable, Obsidian-native** doc (YAML frontmatter + wikilinks +
tags) — it is meant to be read by a human or a fresh agent ([[STANDARDS]] §5).

- **Location:** `.planning/HANDOFF.md` (durable, git-committed BEFORE any compaction/session end), in the checkout that *Where to find the handoff* names.
- **Required sections** (see [[kata-handoff]] for the discipline):
  1. **Read-in order** — exact files, in sequence, to rebuild context (re-anchor on the FROZEN plan).
  2. **State** — branch / commit / green numbers (tests, build, security) with expected values for the
     "confirm green" first action.
  3. **What shipped** — concretely, with paths + commits.
  4. **NEXT STEP — in order** — precise next actions so the resumer starts doing, not deciding.
  5. **Suggested next skills** — which kata-* skills the resumer will likely invoke next.
  6. **Open decisions for the human.**
  7. **Redaction** — confirm no secrets/keys/PII.
- **Frontmatter:** `date`, `branch`, `commit`, `green` (the gate numbers), `tags`, and additive
  `kind: manual|self|boundary` (provenance, CA-L21). A **pre-existing HANDOFF.md without `kind:`**
  reads as **unknown kind; never gates** (§4 row 11) — the field is purely additive. A second
  additive field, **`trigger:`**, names WHAT forced the write when it was not routine (quota-resilience
  G-1: `trigger: quota` for a provider quota/rate-limit park — the kind stays `self`, no enum
  expansion, the L6 no-enum-change precedent). Absent `trigger:` ⇒ unknown trigger; never gates.
- **Self-handoff** (write→compact→resume at a context threshold) uses this same schema; prefer a
  **task-boundary** trigger. The self-handoff *automation* is [[kata-selfhandoff]]; the artifact
  shape is this file either way.

## Boundary handoff (sprint-cadence D79/D81 — the per-sprint variant)
At a **sprint boundary** ([[kata-sprint]]), the handoff is **this same schema plus** the sprint-specific fields,
so the next sprint (or a fresh session) re-enters at the boundary with no loss:
- **State** additionally carries the **sprint gate result** (the green numbers that closed the sprint) and the
  **sprint index** (which sprint just gated, what is next in the roadmap).
- **Open decisions** additionally carries any **drift-labelling** raised at the boundary (G2 — each pending
  course-correction classified by reach: next-sprint-plan / roadmap-reshape / DESIGN-amendment), surfaced for the
  human, never auto-applied.
- **Tier-1 rule (T1):** a sprint boundary **supersedes** a coincident self-handoff — if the prime-frame refresh
  threshold trips exactly at a boundary, write **one** boundary handoff (not two artifacts).
- The boundary handoff is committed to the **tier-2 durable trail** ([[protocol|state]] §sprint-progression);
  it is what `kata-readiness` reads to rebuild progression on resume. Same durable-first discipline as above.

## Handoff taxonomy & provenance (CA-L21)
- **(1) TERMINOLOGY (normative — glossary "handoff"):** a handoff = the session-boundary durable artifact
  (`.planning/HANDOFF.md` family) ONLY; dispatch briefs, worker final reports, and escalation payloads are
  agent-exchange artifacts, never "handoffs".
- **(2) PROVENANCE:** HANDOFF.md frontmatter gains additive `kind: manual|self|boundary` — who wrote it:
  a human-directed [[kata-handoff]] write is `manual`, a [[kata-selfhandoff]] cycle writes `self`, a
  [[kata-sprint]] boundary writes `boundary`.
- **(4) REFRESH:** an over-threshold refresh **overwrites** HANDOFF.md + commits (history lives in git);
  **T1 extended** — any coincident boundary handoff supersedes a same-boundary self-refresh (base rule
  above, this section's Tier-1 rule).
- **(6) NO new artifact formats** — everything is additive to this file + [[kata-handoff]]; there is no
  second schema.

## Staleness rule (CA-L19)
STRICT: any board `DONE`/`DECISION` line **newer** than the HANDOFF.md git commit demotes the handoff from
sole-anchor to context-input; the [[kata-orient]] 3-tier rebuild becomes authoritative. Comparator = newest
board DONE/DECISION ISO-8601-UTC line timestamp ([[protocol|board]] line grammar, `board.md:9`, verified) vs
HANDOFF.md's git commit timestamp, strict `>`; same-second ties favor the handoff. N=1 semantics; **no
tunable**. Trail-ref independent; no reliance on `@sha` presence.

**Clock-skew note (freeze-gate fold #10):** the comparator crosses clock domains — board lines carry writer
PROCESS clocks ([[protocol|board]]'s stated single-host assumption), the handoff carries the git COMMITTER
clock. Acceptable on a single host at this rule's granularity; the strict `>` + ties-favor-the-handoff
convention is also the skew posture (a same-second ambiguity never demotes). Multi-machine runs re-visit this
with the board's own documented revisit item.

## Where to find the handoff (codex-host-parity L17)
A run with a run record (`<common>/kata/runs/<run-id>/record.json`, [[protocol|state]] §The run record) writes and commits
its handoff in its **integration worktree**, not in the operator's main checkout. Take the first of these:

1. **The newest run's integration worktree**, while it exists: `.planning/HANDOFF.md` there.
2. **That run's integration branch**, when the worktree is gone: `git show <branch>:.planning/HANDOFF.md`.
3. **The main checkout**, when there is no run record or neither place has a handoff: `.planning/HANDOFF.md`, as before.

The newest run is the one whose first session started last, then the one with the higher run id. The record names the
worktree and the branch; Git wins if the two disagree. `kata_handoff_break.find_handoff` does this lookup, and the
session-start hooks use it. An older handoff can still lie in the main checkout: do not anchor on it when the lookup names
another one. The final handoff is committed with the closeout report. A decision made after that is in the run record.
