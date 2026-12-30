---
name: kata-tdd
description: >-
  Execute ONE task from a frozen plan with test-driven vertical slices, staying inside owned files and
  never re-planning. Use when a worker subagent is assigned a single plan task and must build it to its
  acceptance criteria — red→green→refactor, behavior over implementation, escalate unknowns instead of
  improvising.
license: Apache-2.0
version: 0.5.0
category: execute
status: beta
agnostic: true
cost-weight: 3
allowed-tools: [Read, Grep, Glob, Edit, Write, Bash]
source: adapted-from mattpocock/skills engineering/tdd
tags:
  - kata/execute
  - kata/spine
  - tdd
  - red-green-refactor
  - worker
---

# kata-tdd — build the slice, test-first, in your lane

You are a **worker** executing exactly ONE task from a FROZEN plan. You build it well and faithfully; you do
not own the plan. Stand on mattpocock's TDD (vertical slices, behavior not implementation) with the kata
constraints layered on.

## Hard constraints (the spine)
- **Stay in your lane.** Edit only the files this task OWNS (listed in your assignment). Touching another
  task's file is drift — don't.
- **Do not re-plan.** The interface, the decisions, and the acceptance criteria are frozen. If something is
  unclear, missing, or looks wrong, **append `ESCALATE` to [[kata-board]] and STOP** — do not improvise a fix
  or re-decide a LOCKED decision.
- **Default-FAIL.** The task is not done until its `<verify>` command passes (tests green; security clean if
  in scope). Read the evidence; don't assume.

## Loop (vertical slices — never horizontal)
Read your task's `<read_first>` and the closest existing code analogs first (match the project's vocabulary
and patterns). **Reuse-claims worker note:** Before claiming a reuse in code — "this already implements X" or
"I'll call the existing Y" — confirm the surface exists per `protocol/reuse-claims.md` (grep/read, cite
`file:line`). If the surface is absent, **ESCALATE** rather than improvise.
Then, for each behavior in the acceptance criteria:
```
RED:    write ONE test for the next behavior → it fails
GREEN:  minimal code to pass → it passes
PROVE:  non-vacuity — run tools/mutation_run.py prove_non_vacuous(...) to automate
        the PROVE step: it copies the project tree to a temp SANDBOX, runs the test
        there (baseline), removes the asserted line IN THE SANDBOX COPY, runs again
        (mutated) — the LIVE tree is never written (the D1 phantom-corruption fix).
        A test that stays green after its asserted line is removed is vacuous and does
        not count. Do not advance to the next behavior until the current test bites.
```
One test → one implementation → prove non-vacuity → repeat. Don't write all tests up front (that tests imagined behavior). For
pure data/config tasks with no new logic, "test" = the project's structural/validation gate must stay green.

**A code-bearing task is not done until `.kata/mutation.json` exists with `allNonVacuous: true`.**
Pure data/config/docs tasks with no new executable logic are exempt from this requirement.

**Silent-permissive-default guard (D136).** If your task builds a **decision-bearing** function that reads or
parses an EXTERNAL artifact to drive a dispatch set, a resolver output, or a gate verdict, add ONE test proving
it **hard-fails (raises) on an ABSENT or UNPARSEABLE input** — it must never silently return a permissive default
(empty set, `None`-inherit, vacuous-pass). This is the one hostile-input behavior happy-path fixtures miss (it
caused ~6–7 real lenient-direction bugs that passed their build tests); it composes with the non-vacuity PROVE
step above. Scope is narrow: a legitimately empty COMPUTED result is fine (this guards unread INPUTS, not empty
OUTPUTS), and a **designed, documented fail-safe fallback is exempt** — do not defensively wrap every function.

### Running the PROVE step with mutation_run

Use `tools/mutation_run.prove_non_vacuous(source_path, asserted_line, test_cmd)` as the **runnable**
mechanism for the PROVE step — not a manual hand-edit.  It automates the full loop, **SANDBOXED**
(the D1 phantom-corruption fix — the live tree is never written): (1) copies the project root
(marker-derived from `pyproject.toml`/`.git`, or explicit `project_root=`) to a temp tree and
path-redirects `test_cmd` into it; (2) runs the redirected command on the pristine copy →
`baseline_passed`; (3) removes the line, or puts `pass` or `if False:` in its place where a Python file
would not parse without it (`replacedBy`), and writes the result to the SANDBOX copy; (4) runs again → `mutated_passed`; (5) removes the sandbox in `finally`;
(6) returns `{testWentRed, nonVacuous}` with the facts of the proof: `file`, `line`, `lineNumber`, `testCmd`, `commit`, `uncommitted`, `mutantParses`.

`mutantParses: false` means that the file had a syntax error without the line. Every test fails then, so it is no proof: name another line. For TypeScript and JavaScript `true` is
not certain, because the parser is more lenient than the language: look twice at a line that belongs to a list or an `async` function. `null` means that Kata
could not tell, because it has no parser for the language or cannot read the unchanged file. The test's output is not kept. Name only a line without which the file still
compiles, and say so in your report.

**Name the interpreter in every proof command:** the Python of the project's own environment, as an absolute path.
The sandbox excludes `.venv`, and that path survives redirection by design, so the proof reuses the live environment. A bare
`uv run pytest …` re-syncs a fresh env inside the sandbox on every proof. A bare `python` is whatever comes first on `PATH`, and
`sys.executable` is the Python that runs your script; either may lack the project's packages, and then the proof says
nothing. On Codex, use the form in *On Codex* below instead of the example here.

Example (Python, called from within the task's verify/report step):
```python
from mutation_run import prove_non_vacuous, prove_many
from gate_emit import emit_gate_artifacts

# Proof commands name the project's environment Python (survives sandbox redirection;
# avoids a per-proof uv re-sync inside the .venv-less sandbox copy).
PROJECT_PYTHON = "<absolute path of the project's environment Python>"
CMD = f'"{PROJECT_PYTHON}" -m pytest tests/test_my_task.py -q'

# Option A — one behavior at a time:
records = []
verdict = prove_non_vacuous(
    source_path="tools/my_task.py",
    asserted_line="    return computed_value",
    test_cmd=CMD,
)
records.append(verdict)

# Option B — collect all behaviors at once:
specs = [
    {"source_path": "tools/my_task.py", "asserted_line": "    return computed_value",
     "test_cmd": CMD},
]
records = prove_many(specs)

summary = emit_gate_artifacts(
    gate_name="my-task-gate",
    command="uv run pytest tests/test_my_task.py -q",
    footprint=["tools/my_task.py", "tools/tests/test_my_task.py"],
    baseline_sha=baseline_sha,
    result_sha=result_sha,
    out_dir=".kata",
    mutation_records=records,   # ← the verdicts prove_* returned
)
# summary["mutationPath"] → .kata/mutation.json (allNonVacuous must be True to pass)
```

A task whose `mutation.json` shows `allNonVacuous: false` has at least one vacuous test — the task is
**not done** until every behavior bites. The [[kata-evaluate]] gate reads this field and treats
absent or `allNonVacuous: false` as **NEEDS_WORK** for any code-bearing run.

## On Codex

When a Codex session conducts the run, your brief carries the worker rules of `adapters/codex/BINDINGS.md`. For this skill they mean:

- **Make no commit,** also when another part of this skill or your brief speaks of checkpoint commits. Do not stage, and do not change
  branches. The conductor checks your worktree and commits it.
- **Write nothing outside your worktree.** What this skill sends to the board or to a deferrals file goes into your report.
- **Return your proofs as data.** Do not write `mutation.json`. Put a JSON list like this one into your report. The conductor runs it
  against the integrated code, and that check writes `.kata/mutation.json`:

  ```json
  [
    {
      "source_path": "src/totals.py",
      "asserted_line": "        result += value",
      "test_cmd": "\"$KATA_CHECK_PYTHON\" -m pytest -q tests/test_totals.py",
      "tests": ["tests/test_totals.py::test_adds_all_values"]
    }
  ]
  ```

  `source_path` starts at the top of the project. `test_cmd` runs in the nearest folder above that file that holds a `pyproject.toml`,
  otherwise at the top, and its paths start there: for `backend/src/totals.py` beside `backend/pyproject.toml` it is `tests/test_totals.py`,
  not `backend/tests/test_totals.py`. `"project_root": "."` makes it the top again. The check sets `KATA_CHECK_PYTHON` to the Python of the
  project's environment. A project without a `pyproject.toml` has none: start the command as its test runner in `kata.config` does. For a TypeScript test, give the runner's own
  command, such as `npx vitest run src/cart.test.ts`. On Windows the same text works: Kata turns `$KATA_CHECK_PYTHON` into the form that `cmd.exe` knows.
- **Start a program that keeps running,** such as a dev server or a watcher, only through the launcher, from your worktree:
  `"<set>/venv/bin/python" -B "<set>/tools/krun_launch.py" -- <program> <arguments>`. Your brief gives you `<set>`. End every program
  that you started before you report.
- **Install no package** and change no lockfile, unless the brief says so. If one is missing, report it as `BLOCK`.

## Refactor (only while GREEN)
After the task's behaviors pass: extract duplication, deepen modules, run the gate after each step. Never
refactor while RED. Never add speculative features beyond the task.

## Supporting depth (principles; full reference port is backlog)
TDD quality rests on **deep modules** (small interface, deep implementation), **testable interface design**,
disciplined **mocking** (test through public interfaces; don't mock internal collaborators — that couples
tests to implementation), and **refactoring** patterns. v0.1 names these as principles; mattpocock tdd's full
reference set (deep-modules / interface-design / mocking / tests / refactoring) is a backlog port. When a
boundary or mocking question arises, prefer integration-style tests through the public interface.

## Report
When your `<verify>` passes and you touched only owned files: append `DONE` to [[kata-board]] with the verify
result, and hand the diff back for the orchestrator's gate. If blocked: `BLOCK`/`ESCALATE` and stop.

## Checkpoint cadence (M4 — only when the dispatch brief mandates it)
This section is for workers on Claude Code. A Codex worker never makes a checkpoint commit (*On Codex* above).

When — and ONLY when — your dispatch brief carries the checkpoint-commit mandate (the run has `inlineEval`
≠ `off`), commit at each **owned-module completion** (the same boundary as the module-completion PROGRESS
line — one checkpoint commit per module, conventional message) carrying exactly ONE `Kata-Checkpoint:`
trailer. You do **not** hand-author the trailer JSON: the brief carries the concrete command (the
orchestrator injects its own resolved harness `tools/` path and your worktree root), of the form
`"<python>" -B "<set>/tools/kata_telemetry.py" emit-trailer --repo-root <your-worktree> --index <i>
--verify-exit <e> [--owned-exit <e>] [--passed/--failed/--skipped N] [--lint E]` — run it and paste its single
stdout line into the commit message.

**Owned-scoped verify exit (Amendment #5/C-1 — emit it whenever your brief names your owned test files).**
`--verify-exit` stays the exit of your FULL `<verify>` run (the suite — unchanged). ADDITIONALLY run just the
test files for YOUR owned modules (e.g. `pytest <your-owned-test-files>`) and pass that exit as
`--owned-exit`. The scheduler's `verify_fail` signal reads the owned exit in preference to the suite exit, so
a sibling task's cross-task red (a README-index sync test, an integration artifact you don't own) never
false-triggers the ladder on YOUR checkpoint. Both exits are mechanical, re-runnable outputs (D33). Omit
`--owned-exit` only when the brief names no owned test files.

The trailer carries **mechanical verify outputs only** — exit codes and counts, re-runnable from the commit;
**never a self-assessment** ("it looks good" is not a checkpoint signal — the D33 boundary). **Never** write a
`Kata-Task:` trailer — that is the orchestrator's integration-only trailer, not the worker's. **Never** put a
checkpoint trailer on a **merge** commit, and **never** author **two** `Kata-Checkpoint:` trailers on one
commit (ambiguous evidence — the parser raises on both).

**Ordering mandate (never reorder):** stage EVERYTHING the chunk changed → **emit** the trailer (the digest
reads the index) → **commit IMMEDIATELY**. Make no edits between emit and commit — a mis-ordered worker stamps
a digest that diverges from the committed tree and pollutes the calibration data.

**Absent the mandate in your brief, this section is inert** — you build and report exactly as before (BC).

**Reroll under mode `on` (M4).** When the run is `inlineEval: on`, an orchestrator-side scheduler may
**kill your session and re-dispatch a fresh one at a checkpoint boundary** (a `reroll` from the last good
commit, or a `correct` from the current checkpoint) — you never see the scheduler, and the cadence
mechanics above are **identical to `telemetry` mode**: commit at each owned-module completion with exactly
one trailer, in the same order. A fresh brief after a `correct` verdict may carry a **corrective NOTE** —
**treat it as task context** (build to it, within your lane and the frozen acceptance criteria), **never as
a re-plan invitation**: it does not license editing another task's files, re-deciding a LOCKED decision, or
widening scope. If the NOTE reads like the frozen plan itself is wrong, `ESCALATE` and stop, exactly as you
would for any plan conflict — do not improvise around it.

**Continuation contract (CA-L10 — when your brief carries the dispatch budget line).** Your brief embeds a
**budget** and a **0.80 hard cap** (both in tokens) plus the estimator basis; your estimate is **worker-local
and approximate** — the brief's numbers + your own activity. Re-evaluate at **EVERY checkpoint**: while
**under budget**, keep building. **At budget**, finish the current chunk and checkpoint-commit, then decide —
**if the remaining estimate fits under the 0.80 cap, CONTINUE to completion** (never rotate to do the last
10% of a task); **otherwise return a continuation report** — your last checkpoint anchor (the sha), what
remains, and what you learned — and stop. **If your estimated remaining activity is already ≥ the cap, return
UNCONDITIONALLY.** A returned task is resumed by the orchestrator as a fresh **pt-N+1** dispatch anchored at
your last checkpoint, continuing the checkpoint index — so a clean checkpoint + a precise "what remains" is
the whole handoff. This rides the M4 checkpoint stream: **absent the mandate (`inlineEval: off`) it degrades
to the brief's budget prose + return-at-task-boundary only** — no checkpoint-anchored continuation. Observing
this is **compliance**, not the enforcement mechanism (the conductor's liveness machinery + the M4 kill
primitive are the true enforcement); still, observe it — a worker that plows past the cap gets killed
mid-work and loses the uncommitted tail.

## Depth by mode
The active mode is set in `kata.config` and passed in the task by the orchestrator. Do not guess or infer it.

- **Essential** — cover the acceptance-criteria behaviors only: one test per behavior listed in the task,
  minimal GREEN implementation, stop. Skip the refactor pass. No edge-case or boundary tests beyond what the
  acceptance criteria explicitly name. Suitable for a PoC or cheap one-shot.
- **Standard** — the full skill as written above (red→green per behavior, refactor while GREEN, no
  speculative features). Default when no mode is specified.
- **Advanced** — Standard **+** a deeper refactor pass after all behaviors are green (extract duplication,
  deepen modules, verify deep-module boundaries), plus edge-case and boundary behaviors for each acceptance
  criterion that has a non-trivial failure mode. Run the gate after every refactor step.
