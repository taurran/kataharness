# protocol/board.md — append-only coordination board schema

Canonical schema for the machine-coordination board consumed by [[kata-board]] and [[kata-orchestrate]].
Machine state — kept separate from durable Obsidian docs ([[STANDARDS]] §5).

- **Location:** `<main>/.kata/board.md`, where `<main>` is the operator's main checkout of the target repo. `krun integrate` reads it there.
- **Append-only:** agents append lines; no agent edits or deletes a prior line (no last-writer clobber —
  [[LESSONS-LEARNED]] L3).
- **Line format:** `<ISO-8601-UTC> | <agent-id> | <TYPE> | <task-id> | <one-line message>`
- **TYPE vocabulary:**
  | TYPE | Author | Meaning |
  |---|---|---|
  | `CLAIM` | worker | worker self-stamped start of a task — appended by the worker, with the worker's own process clock, to the shared `<main>/.kata/board.md` (not the per-task worktree's `.kata/`) |
  | `DONE` | worker | worker self-stamped end of a task — appended by the worker, with the worker's own process clock, to the shared `<main>/.kata/board.md`, after task `<verify>` passes; signals ready for the orchestrator gate |
  | `BLOCK` | worker | cannot proceed (environment/dependency) |
  | `ESCALATE` | worker | the frozen plan is unclear/wrong — needs an orchestrator decision (never re-plan) |
  | `NOTE` | worker | lateral info for peers |
  | `DECISION` | orchestrator only | a deliberate ruling resolving a BLOCK/ESCALATE |
  | `PROGRESS` | worker | mandated liveness heartbeat (F3); `msg` carries `<modulesDone>/<modulesOwned> <label>` (e.g. `3/5 writing tests`) — the structured progress signal the liveness monitor and Freeze/Float M4 slack-timing read |

`CLAIM`/`DONE` are the worker-self-stamped start/end of a task; because the worker authors them with its own process clock, the board is the artifact-of-record for concurrency (it does not depend on orchestrator-written timestamps).

- **PROGRESS is a mandated liveness heartbeat (F3)** — the worker emits one per owned-module completed
  AND at least once per `livenessDeadline`/2 of wall-clock (a long single module must not read as dark);
  a task with no countable modules heartbeats as `0/1 <label>`. Staleness is measured from the **most
  recent** CLAIM/PROGRESS line (a worker that heartbeats once then hangs is still detected). PROGRESS
  remains **excluded from the coordination logic and from concurrency evidence**: it is read by the
  dashboard, the orchestrator's **liveness monitor**, and (later) the Freeze/Float M4 slack-timing
  estimator. The DECISION/BLOCK/ESCALATE invariants are unchanged; a **missing** PROGRESS never gates a
  task — it only triggers the liveness monitor's staleness path (nudge → escalate → human-gated
  re-dispatch; never a blind kill).
- **Invariants:** workers never author `DECISION`; every `BLOCK`/`ESCALATE` is answered by a `DECISION`
  before the task resumes; the board is the countable audit trail for the drift ledger.

## Concurrency evidence (`.kata/concurrency.json`)

**Purpose.** Because board timestamps were historically written by the orchestrator, they correctly recorded
concurrency but could not, on their own, distinguish live concurrent execution from a faithful sequential
replay. Worker self-stamped `CLAIM`/`DONE` entries (K4) close this gap: each timestamp is authored by the
worker's own process clock, making concurrency provable from artifacts alone. After every run the orchestrator
runs the canonical snippet below against the shared `.kata/board.md` to emit `.kata/concurrency.json` — a
machine-readable concurrency evidence artifact the evaluator can read independently. (See
`.planning/specs/ws2-loop-autonomy/AUDIT.md` §7.)

**Per-run board (run-isolation — required for the artifact to be honest).** The snippet computes over the
whole board, so `.kata/board.md` MUST contain **only the current run's events**. The orchestrator therefore
**rotates any pre-existing board at run start** — move `.kata/board.md` to `.kata/board.<utc>.archive.md` (or
truncate it) before the first `CLAIM` — so prior-run `CLAIM`/`DONE` pairs cannot contaminate this run's
`maxInFlight`/`overlaps`. Without this, stale rows (including older orchestrator-stamped ones) would be folded
in and the `worker-clock` provenance claim would be false for those rows.

**Clock-trust assumption.** The proof rests on worker process clocks. It assumes all workers **share a
synchronized clock** (true for same-host subagents today). Cross-host clock skew — the multi-machine /
multi-model direction of Phase 5 — invalidates `overlaps` and can yield negative `sec`; **revisit this snippet
before any multi-machine run** (a skew-tolerant or orchestrator-issued monotonic stamp).

**Schema (K5):**

```json
{
  "maxInFlight": 3,
  "genuinelyParallel": true,
  "workerCount": 4,
  "workers": { "<task-id>": { "agent": "<id>", "start": "<iso>", "end": "<iso>", "sec": 39.0,
                              "intervals": [ { "agent": "<id>", "start": "<iso>", "end": "<iso>", "sec": 39.0 } ] } },
  "overlaps": [ ["<iso-start>", "<iso-end>"] ],
  "unfinished": [ { "task": "<task-id>", "agent": "<id>", "start": "<iso>" } ],
  "source": "board.md CLAIM/DONE self-stamps (worker-clock); per-run board + synchronized clocks assumed"
}
```

A task that was repaired or dispatched again has one entry in `intervals` for each attempt that wrote `DONE`. Its `start` is
that of the first, its `end` the latest, and `sec` is the time of all attempts together, without the pauses between them.
`maxInFlight`, `overlaps` and `genuinelyParallel` come from the intervals alone. `workerCount` counts tasks. `unfinished` names every
`CLAIM` without a `DONE`, for example of a worker that died: nobody knows when it ended, so the overlap may be larger than shown, never smaller, as long as every worker wrote its own `CLAIM`.

**Canonical snippet (single source of truth — K3; orchestrator runs this in-context at the gate):**

```python
import json, sys
from datetime import datetime
from pathlib import Path

kata = Path(sys.argv[1])                       # <main>/.kata, where the board lies
board = (kata / "board.md").read_text(encoding="utf-8")

# Each CLAIM is paired with the next DONE of the same task, as an interval of its own.
# - A repair is a further interval, so the time between two attempts is nobody's work.
# - A DONE ends the open CLAIM of its own agent, else the newest CLAIM of the task. Without an open one it is ignored.
# - Nobody knows when a worker that never wrote DONE ended. Its CLAIM is listed in `unfinished` and proves no overlap.
# - A row whose timestamp is not ISO-8601 is skipped, never crashes the emit.
# Assumes a per-run board (the orchestrator rotates .kata/board.md at run start) and a
# synchronized worker clock (see the run-isolation + clock-trust notes above).
opened, newest, done, unfinished = {}, {}, {}, []   # opened: task -> {agent: start}; done: task -> [(start, end, agent)]
for raw in board.splitlines():
    parts = [p.strip() for p in raw.split("|")]
    if len(parts) < 5:
        continue
    ts, agent, typ, task, _msg = parts[:5]
    try:
        when = datetime.fromisoformat(ts)
    except ValueError:
        continue                               # non-ISO / corrupted row — skip, don't abort
    mine = opened.setdefault(task, {})
    if typ == "CLAIM":
        if agent in mine:                      # its earlier attempt ended without DONE
            unfinished.append((task, mine[agent], agent))
        mine[agent] = when
        newest[task] = agent
    elif typ == "DONE":
        who = agent if agent in mine else newest.get(task)
        if who in mine:
            done.setdefault(task, []).append((mine.pop(who), when, who))
unfinished += [(task, s, agent) for task, mine in opened.items() for agent, s in mine.items()]

def entry(s, e, agent):
    return {"agent": agent, "start": s.isoformat(), "end": e.isoformat(),
            "sec": round((e - s).total_seconds(), 1)}  # negative => clock skew (see note)

workers, intervals = {}, []
for task in sorted(done):
    spans = sorted(done[task])
    parts = [entry(*span) for span in spans]
    workers[task] = {**entry(spans[0][0], max(e for _s, e, _a in spans), spans[0][2]),
                     "sec": round(sum(part["sec"] for part in parts), 1), "intervals": parts}
    intervals += [(s, e, task) for s, e, _a in spans]

# Sweep interval endpoints for max concurrent in-flight + overlap windows (>=2).
events = sorted([(s, +1) for s, _e, _t in intervals] + [(e, -1) for _s, e, _t in intervals])
active = max_in_flight = 0
overlaps, win_start = [], None
for ts, delta in events:
    prev = active; active += delta
    if prev < 2 <= active: win_start = ts
    if prev >= 2 > active and win_start is not None:
        overlaps.append([win_start.isoformat(), ts.isoformat()]); win_start = None
    max_in_flight = max(max_in_flight, active)

out = {"maxInFlight": max_in_flight, "genuinelyParallel": max_in_flight >= 2,
       "workerCount": len(workers), "workers": workers, "overlaps": overlaps,
       "unfinished": [{"task": task, "agent": agent, "start": s.isoformat()} for task, s, agent in sorted(unfinished)],
       "source": "board.md CLAIM/DONE self-stamps (worker-clock); per-run board + synchronized clocks assumed"}
(kata / "concurrency.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
print(json.dumps(out, indent=2))
```

Run form: save the snippet as a file outside `<set>`, for example `<main>/.kata/concurrency.py`, then `"<python>" -B <that file> "<main>/.kata"`. `<set>` and `<python>` are `path` and
`python` of your host's entry in `~/.kata-install/current.json`. Never use `uv run` in the installed copy: it would change files there, and `krun` would then refuse.

**Evidence, not a gate trigger (K6).** `concurrency.json` is parallelism evidence. A single-worker run
legitimately has `maxInFlight:1`/`genuinelyParallel:false` — that is **not** a failure. `kata-evaluate`
reads this artifact to corroborate rubric item 4 (ownership / conflict-free concurrent merges) when a run
claims parallel work; it is **never** a stand-alone default-FAIL trigger and is never tiered.
