# Codex CLI — recommended context-autonomy config

> **Two subjects on this page.** First the status and limits of the Codex adapter (`adapters/codex/`). Then the recommended
> degradation posture for context autonomy, which is still **docs-only (CA-L39)**: Claude Code is the only platform with shipped
> context-autonomy machinery, and Kata has no gauge on Codex. That part is a *build reference*, sourced verbatim from
> `RESEARCH-CROSS-PLATFORM.md`. Every load-bearing claim there carries its citation and verification verdict; `UNVERIFIABLE` items
> stay flagged and ride the **Re-verify before build** section.

## Status and limits of the Codex adapter

The adapter lets a Codex session conduct a Kata run. Skills are installed to `~/.agents/skills` ([`docs/SETUP.md`](../SETUP.md)). A surface counts as
verified only after a complete Kata run on it. The trials were small, on one Mac and one Windows computer, mostly once each.

| Surface | Status |
|---|---|
| Codex CLI, interactive | verified on macOS in small trials |
| Codex CLI, `codex exec` | verified on macOS in small trials, on Windows in one |
| Codex app | verified on macOS in small trials |

What was seen on each surface is in [`adapters/codex/README.md`](../../adapters/codex/README.md).

**Not verified yet:**

- **Linux, and on Windows the app and the interactive CLI.** On Windows Kata cannot confirm that a stopped Codex worker is gone, so a retry needs a new session, and a Codex that is
  installed as `codex.cmd` is refused as a worker of Claude Code.
- **Jest.** Its report was checked against samples only, not in a real Jest project.
- **`ruff`** was not run on the machine where the adapter was built. It runs in CI.
- **Package installs with a real download**, with npm or `uv`. The tests use stand-ins for both.
- **The hooks.** They were not installed for the trials, and no Kata hook was seen to run in a Codex session. Kata does not depend on them.
- **A large plan.** The trials had four small tasks. A long run, a large repository and a project with real dependencies were not tried.

**Limits:**

- For an unattended run in the app, choose "Approve for me" in the chat itself. The app did not take that setting from the project's
  `.codex/config.toml`. Codex applies a changed permission only from the next message on.
- With Full Access nobody reviews requests and there is no sandbox. Kata takes it only as the operator's own choice for a run, with allowed paths and a budget. It cannot keep a program inside those paths;
  it only refuses to commit files outside them.
- At most 3 workers at a time, all Codex, all on the session's model. Kata has no model ladder for Codex.
- A run starts only from the main checkout. Submodules cannot be edited. A project with Git LFS filters but without `git-lfs` is refused.
- An evaluator's changes are detected, not prevented. Changes inside installed packages are not detected.
- Tests can reach other services on this computer. The push block can be bypassed on purpose.
- In automatic mode Codex can approve requests that Kata does not see, and Kata cannot verify who typed an answer. `confirmed` means that nothing
  was found.
- Project hooks do not run for merges. Hook scripts outside the hook folder run as they are in the worktree.
- A hostile worker could write into the folder that an integration check is testing, or plant a settings file above its worktree that changes a check.
- The import checks for TypeScript do not see names used only in `vi.mock` or `jest.mock`, computed names, workspace packages imported by package
  name, and imports in `.vue` and `.svelte` files. The review looks at those.

## The §5 degradation row (frozen)

| Field | Value |
|---|---|
| **Gauge for kata** | **YES — best-in-class** (rollout JSONL `token_count` tailing; OTel `task.compact`) — reverse-engineered schema, parse defensively |
| **Host knob** | `model_auto_compact_token_limit` (tokens) |
| **Resume primitive** | `codex resume --last/<id>` |
| **v0.2.1 kata policy** | Full ladder: gauge → lowered limit / proactive `/compact` → resume-restart. Must-guard: 402-hang wall-clock watchdog; shared 5-hr quota on ChatGPT-plan auth (prefer API key unattended); non-convergent compaction ⇒ keep deterministic rotation as backstop. |

## The knob to set

**Automatic history/context compaction (pre-turn + server-side).** Codex checks accumulated token usage
before each turn; crossing the threshold calls a proprietary compaction endpoint returning an opaque,
encrypted "compaction item" (summary + up to ~20k tokens of most-recent user messages). Manual `/compact`
also available in the TUI. [official-docs — developers.openai.com/api/docs/guides/compaction +
/codex/cli/features]

- **Primary knob:** `model_auto_compact_token_limit` — integer **tokens**; default **unset → "uses model
  defaults"** (no fixed number published); set in `~/.codex/config.toml` as
  `model_auto_compact_token_limit = <tokens>`, or per-invocation
  `codex --config model_auto_compact_token_limit=<n>`. [official-docs —
  developers.openai.com/codex/config-reference — **CONFIRMED**]
- **Supporting knobs:**
  - `model_context_window` — integer tokens; the denominator for "% context left." Needed for
    custom/non-default models. **Known bug:** very large values (~1M) can be silently overridden
    (issue #19185, community-reported). [official-docs + github.com/openai/codex/issues/19185]
  - `compact_prompt` / `experimental_compact_prompt_file` — string / path; overrides the built-in
    compaction prompt to bias what survives (task state, decisions, file paths). Default: built-in
    prompt. [official-docs — config-reference]
  - `history.max_bytes` (bytes, default unset/no cap) + `history.persistence` (`save-all` default |
    `none`) — bounds on-disk `history.jsonl`, relevant to 8-hr log growth. [official-docs —
    config-advanced + config-reference]
- **FLAG (UNVERIFIABLE / community):** community sources report an effective auto-compact trigger around
  **~95%** of the window when the limit is unset, and that raising the threshold much above **~90%** is
  silently clamped. Neither the numeric default nor the ~90% clamp is in official docs. **Re-verify
  against current `codex-rs` source before hard-coding.** [community]

## The gauge channel (if any)

**Three channels, ascending automatability — the strongest observability story of the five platforms.**
[**CONFIRMED**]

1. **TUI status line** — `tui.status_line = ["model","context","limits",...]` (or `/statusline`) renders
   a live `CTX <bar> N%` indicator from `token_count` vs `model_context_window`. Human-facing.
   [official-docs — config-reference]
2. **Session rollout JSONL** — `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl` persists periodic
   `token_count` events (input/cached/output/reasoning/total) + active `model_context_window`, tool
   calls, compaction events, approvals. On by default (`history.persistence=save-all`); skip with
   `codex exec --ephemeral`. **An external orchestrator CAN tail/parse this to compute live
   utilization** — the best bet for kata. **Caveat:** community-reverse-engineered format, **not a
   documented stable API contract.** [community — verified against issue #17618, discussions/3827;
   path/`--ephemeral`/`save-all` confirmed by official docs — **CONFIRMED**]
3. **OpenTelemetry export** — `otel.metrics_exporter` (`none|statsig|otlp-http|otlp-grpc`, default
   `statsig`) emits a `task.compact` counter ("number of compactions per type — remote/local,
   manual/auto") to an external collector for dashboard-level compaction-frequency observability.
   [official-docs — config-advanced — **CONFIRMED** verbatim]

**No push hook fires on "context nearing threshold."** The generic `notify` command officially fires only
on `agent-turn-complete` (`turn-id`/`input-messages`/`last-assistant-message`), no context-usage fields.
[official-docs — **CONFIRMED**]

## The resume primitive

**Session resume/handoff is first-class:** `codex resume --last | --all | <SESSION_ID>` reloads "the
original transcript, plan history, and approvals" — kata's checkpoint-restart mechanism after
crash/compaction failure. [official-docs — **CONFIRMED**]

Automation entry point: `codex exec` (alias `codex e`) with `--json`/`--experimental-json` (NDJSON
events), `--output-last-message out.txt`, `--ephemeral`. Compaction is **not disabled** headless — the
pre-turn check + `model_auto_compact_token_limit` still fire. ("Not disabled by exec" is an inference from
absence of an exec override — flagged, but consistent with docs.) [official-docs — cli/features +
cli/reference — **CONFIRMED**]

## Must-guard risks

Full degradation ladder is available (live gauge → proactive `/compact` or lowered
`model_auto_compact_token_limit` → `codex resume` checkpoint-restart on hard failure). kata should still
encode:

- **Hang-on-402, no exit code.** Quota/insufficient-credit (HTTP 402) errors are **not surfaced** — the
  TUI hangs on "Processing request…" indefinitely with **no non-zero exit**. kata needs a **wall-clock
  watchdog**, not just exit-code monitoring. [github.com/openai/codex/issues/6512 — **CONFIRMED**]
- **Shared 5-hr quota window.** ChatGPT-plan auth (vs API key) shares **one 5-hour rolling usage window**
  across interactive + headless `exec` → a long unattended loop can silently exhaust quota. Prefer
  **API-key auth** for unattended runs or budget accordingly. [help.openai.com/en/articles/11369540 —
  **CONFIRMED**]
- **Non-convergent compaction on tool-heavy threads.** Compaction does **not always converge** on very
  long, tool-call-heavy threads — "runs out of context instead of compacting/resuming." Keep
  **deterministic rotation as a backstop** even with a gauge present.
  [github.com/openai/codex/issues/19842 — **CONFIRMED**]
- **Rollout schema is reverse-engineered** — kata should **defensively parse and tolerate format churn**.

## Re-verify before build

The RESEARCH doc's Confidence-Gap items for Codex ride here as re-verify-before-build flags. Do **not**
hard-code any of these into kata logic without first confirming against the running version:

4. **Codex auto-compact default value + ~90% clamp.** Official docs say only "uses model defaults"; the
   ~95% effective trigger and ~90% silent clamp are community-sourced. → Re-verify against current
   `codex-rs` source / running-version behavior before hard-coding into kata logic. [community]
5. **Codex rollout-JSONL schema stability.** kata's best gauge relies on a reverse-engineered file format
   that is not a documented API contract. → Pin behavior to a Codex version and add defensive parsing;
   watch for format churn. [community]
6. **Codex `model_context_window` ~1M silent override (#19185).** Community-reported, not confirmed
   fixed. → Verify the effective window when configuring large-context models. [issue-tracker]

---

**Portable-architecture conclusion (SR-6):** even though Codex has the best gauge and a full knob, 3 of 5
non-Claude platforms have no host knob and/or no gauge, so **internal-threshold-primary is the only
portable architecture** — kata's own threshold tracking, not the host's compaction, is the load-bearing
mechanism, with Codex's gauge and ladder as a favorable overlay.
