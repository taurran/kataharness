# DESIGN: continuous runs and Full Access on Codex

Status: requested by the operator on 2027-01-01. The rule for stops, in the operator's words: "critical stops and important stops should persist. But for
regular informational stops it should largely only stop in planning/grill and prior to execution. Execution should be full execution unless they specified
a wave or sprint approach. By default we should run more of a burn continuous run until closeout."

It amends L24, L32 and L35 of `.planning/specs/codex-host-parity/DESIGN.md` (AM-117 there) and D82 (the default of `delivery.boundary`).

## 1. What was wrong

| Fact | Where |
|---|---|
| A Codex session with Full Access has the approval policy `never`. `begin` takes only `on-request`, so it refuses every choice | `codex_session.approval_status` |
| The question about Full Access comes after that refusal, so answering it cannot help | `krun.begin` |
| `preflight` prints the same settings and succeeds, without a word that no run can start | `krun.preflight` |
| Before a run the operator is asked up to ten things one at a time: commit, approval, attended, push block, `/goal`, `.gitignore`, sandbox, hook, size, files that are left out | `kata-orchestrate`, `BINDINGS.md`, `begin` |
| Between sprints a green run stops by default | `delivery.boundary` = `always-stop` |
| A run that writes only documents must declare a test command, and has the project's own tests run | `krun_checks._declared` |

## 2. Decisions

**C1. When Kata stops.** In planning and grill, and once before execution. From then on it works through every ready task, check, repair, evaluation and sprint
until closeout. It stops in between only for: a failed gate at the fix limit, a decision that only the operator can make, a changed permission, a used-up
budget, a security gate, a new dependency, or an operator who asked for stops. `delivery.boundary` is `auto-continue-while-green` unless the operator asked to stop after
each wave or sprint; then it is `always-stop`. How careful a run is (`mode`) no longer decides that. `UNVERIFIED` still stops a series. Publishing always needs the operator.

**C2. One place judges the session.** `codex_session.approval_status` decides for every way to approve. `preflight` shows its answer for each way, attended and
unattended, as `permissions`, and `begin`, `task-start`, `resume` and `status` use the same function. `preflight` also has `stages`: `installed`, `repoReady`, `compatible`,
`authorized`, `started`, `completed`. It never says more than it knows: `authorized` is false until the operator has answered.

**C3. `full-access` is a third way to approve.** Nobody reviews and nothing confines. It is allowed only when all of this was *read*, never assumed:
- the session's approval policy is `never` and its sandbox is `danger-full-access`;
- Codex itself says that no limit of the organization forbids either (`configRequirements/read` of its app server; about 0.1 seconds, no network needed by Kata);
- `preflight.sandbox_required` is not set in `kata.config`.

Anything unread or different is a refusal that names the setting and the nearest way that works. Kata never changes a setting of the host and never goes on with another
way by itself. Full Access is never recorded as automatic review. The older ways are unchanged, also Full Access with `on-request`.

**C4. One question before execution.** `begin --ask-once` puts every run-start question into one text and exits 3 with the code `launch` and a hash. The operator answers once, and
`begin` is called again with `--accept launch="<words>" --shown <hash>`. The hash covers every line, `kata.config` and the runs that exist, so a change of the session, the commit, a hook, a test command or the scope
in between asks again and says so, and one answer starts one run. Only an answer that begins
with a clear yes starts a run; one that is unclear asks again. Commands that only the plan names are not known yet at that time, and the text says so. Full Access always uses this way. The separate questions stay for callers that do not use it.

**C5. The scope of a run.** `--path`, `--workers`, `--max-tasks`, `--max-hours` and `--work` are stored in the record as `scope`. Full Access needs `--path` and one of the two budgets.

| Part | Held by |
|---|---|
| Allowed paths | Enforced for what reaches a commit: a plan or task that owns a file outside is refused, `task-commit` takes only owned files, and contracts (also a changed one) and package seeds must lie inside. Kata's own plan, design and report files are free. Advisory for the disk: with Full Access a program can write anywhere |
| Workers, tasks, hours | Enforced by `task-start`. Each start counts, also a repeat and `--continue`. Kata cannot read what a session costs |
| No push | Enforced by the push block if it is active, otherwise advisory |
| Network, credentials, other folders | Advisory. The brief of each worker says it |

The summary shows which is which. A larger budget needs the operator: `choice --kind budget`. Unattended nobody can raise it, so the run is closed with what it has.

**C6. The permission is looked at again** before work starts or project code runs, and in `resume` and `status`. When it no longer fits, or the sandbox or the network was opened since `begin`, new
work is refused with `permission-changed`; stopping, saving, sweeping and closing still work. The operator switches back, or accepts another way with `choice --kind permission`. A
run never changes *to* `full-access`; that needs a new launch. Unattended nobody can accept, so the run waits.

**C7. Document runs.** `--work documents` (Codex): every task owns only documents and has a `documents` entry in `verify`. No project test, build or mutation proof runs, and the
summary says so. Kata reads the documents itself and starts no program for that. A document needs text, a section `Sources` in which every cited `[id]` is defined, and a section
`Uncertainty`. An uncertainty with an id must be carried on, or marked as resolved, in the section `Uncertainty` of each task that depends on it. Instruction files (`AGENTS.md`,
`CLAUDE.md`, `SKILL.md`, folders that begin with a dot) and build files are not documents. Worktrees, hooks, scan, evaluation and closeout stay as they are. Whether a source says what the text claims is for the evaluator.

**C8. What does not change.** Worktrees, ownership, provenance, review, one run at a time on Codex, no retry on Windows while a worker may still run, foreign hooks.

## 3. Migration

A run that an older Kata began has no `scope` and goes on as it was begun. A `kata.config` that names a boundary keeps it; only an absent one has the new default.
