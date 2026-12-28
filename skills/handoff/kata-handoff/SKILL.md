---
name: kata-handoff
description: >-
  Write a durable, two-way, git-committed handoff so work survives session/agent/tool boundaries and
  compaction with zero loss. Use at the end of a session, when handing between agents/tools, or before a
  context reset — anchored on the frozen plan so the resumer re-enters mid-stream without re-deriving.
license: Apache-2.0
version: 0.2.1
category: handoff
status: beta
agnostic: true
cost-weight: 1
allowed-tools: [Read, Grep, Glob, Write, Bash]
source: adapted-from mattpocock/skills {handoff} + Anthropic reset-with-handoff / compaction guidance
tags:
  - kata/handoff
  - kata/spine
  - handoff
  - context
  - durability
---

# kata-handoff — durable, two-way, plan-anchored

Handoffs flow every direction — session↔session, agent↔agent, tool↔tool. They are **durable artifacts**
(git-committed, Obsidian-readable), not chat scrollback, so compaction or a fresh session can't lose them
([[LESSONS-LEARNED]]: durable-to-git before any compaction).

## A handoff MUST contain
1. **Read-in order** — the exact files to load, in sequence, to rebuild context (canonical instructions →
   DESIGN → STANDARDS → STATE → this file). Re-anchor on the **frozen plan**, not a vague summary.
2. **State** — branch / commit / green numbers (tests, build, security). The first action on resume is
   usually "confirm green," so give the expected numbers.
3. **What shipped** — concretely, with paths; what is committed where.
4. **NEXT STEP — in order** — the precise next actions, so the resumer starts *doing*, not deciding.
5. **Suggested next skills** — which kata-* the resumer will likely invoke next (orients them fast).
6. **Open decisions for the human** — anything genuinely blocked on a person.
7. **Redaction** — confirm no secrets/keys/PII (and redact if any). On a run with a run record also no path of this machine and no session id: name the run by its run id.

## Where the handoff lies on a run with a run record
`.planning/HANDOFF.md` **in the integration worktree**, not in the operator's checkout. A session that resumes finds it through the run record, in the order that `protocol/handoff.md` gives
(*Where to find the handoff*).

- Commit it at once: `krun commit --kind closeout --file .planning/HANDOFF.md --message "<message>"`. When Claude Code conducts Claude workers only, use ordinary Git and register the commit
  ([[kata-closeout]], *End order*, 4).
- Do not write or commit it while a fingerprint of the evaluator or the red team is open. That would void their result. Write it before, or after `krun verdict`.
- At the end of a run it goes into the closeout commit, before the operator decides. A decision made after that is in the run record, so look there too when you resume.
- Claude Code's pre-compact hook looks only at `.planning/HANDOFF.md` of the checkout that the session was started in. During such a run its "found" or "missing" can be wrong. Go by the file in the
  integration worktree, and do not copy it to the operator's checkout to satisfy the hook.

## Discipline
- **Durable first, compact second.** Write + git-commit the handoff BEFORE any `/compact` or session end.
  *(Deliberate inversion of mattpocock handoff, which saves to OS temp — this harness goes durable / in-workspace
  / git so handoffs survive as audit artifacts and cross sessions, agents, and tools.)*
- **Point to paths; don't re-derive.** List artifacts by path so the resumer reads, not re-discovers.
- **Anchor on the plan.** A resumer must be able to re-enter the loop at the exact task boundary.
- Keep it dense (caveman-style compression is fine) but lossless on the NEXT STEP and the green numbers.

## Orientation tie-in — author for the read side ([[kata-orient]], `protocol/orientation.md`)
A handoff is the **write** half; [[kata-orient]] is the **read** half that loads it into a fresh subagent. Author
the handoff so it maps **directly** into the orientation tiers — no re-derivation at load time:
- **Read-in order** → orientation **context** pointers (the files to roll up).
- **State** (branch/commit/green numbers) + **NEXT STEP** → orientation **volatile** (assignment + current state).
- **Suggested next skills** → the **task-type** hint kata-orient classifies on.
- **Open decisions for the human** → kata-orient's **human-required** questions (surfaced, not auto-resolved).
Keep these sections present and labelled so the mapping is mechanical. A handoff that follows this shape is
**directly loadable** by kata-orient; the two compose without loss (the two-way handoff, spine #5).

Self-handoff at a context threshold (write → compact → resume) is a related capability; prefer a
**task-boundary** trigger over an arbitrary % so no mid-task state is lost. (Automated by [[kata-selfhandoff]].)

## Boundary handoff — the sprint-cadence variant ([[kata-sprint]], `protocol/handoff.md`)
At a **sprint boundary**, [[kata-sprint]] composes a handoff that is **this same artifact plus** the sprint
fields defined in the [[protocol|handoff]] schema's *Boundary handoff* section — do not re-derive the shape,
point to it:
- **State** also carries the **sprint gate result** (the green numbers that closed the sprint) + the **sprint
  index** (what just gated, what is next on the roadmap).
- **Open decisions** also carries the boundary **drift-labelling** (G2 — each pending course-correction
  classified by reach), surfaced for the human, never auto-applied.
- A boundary handoff **supersedes** a coincident self-handoff (T1): at a boundary, write **one** artifact.
The one-shot/session handoff above is unchanged; this is purely additive for incremental runs.

## Provenance `kind:` + refresh discipline ([[protocol|handoff]] CA-L21)
Every HANDOFF.md carries an additive `kind: manual|self|boundary` frontmatter field recording **who wrote
it** — author it at the write site:
- **kata-handoff** (this skill, a human-directed write) writes `kind: manual`.
- The **self-handoff cycle** ([[kata-selfhandoff]], a threshold refresh) writes `kind: self`.
- The **sprint boundary** ([[kata-sprint]]) writes `kind: boundary`.

A pre-existing handoff without `kind:` reads as unknown kind and never gates — the field is purely additive.

**Refresh (CA-L21(4)):** an over-threshold refresh **overwrites** HANDOFF.md and commits — history lives in
git, not in a second file (**NO new artifact formats**). **T1 extended:** any coincident boundary handoff
supersedes a same-boundary self-refresh — at a shared boundary, write **one** artifact.

**Staleness (read side — CA-L19, [[protocol|handoff]] "Staleness rule"):** the resumer demotes this handoff
from sole-anchor to context-input whenever a board `DONE`/`DECISION` line is **newer** than the HANDOFF.md
git commit (strict `>`; same-second ties favor the handoff), and the [[kata-orient]] 3-tier rebuild becomes
authoritative. The read-side machinery lives in `protocol/handoff.md` + [[kata-orient]]; author this handoff
committed-and-current so it stays the sole anchor.
