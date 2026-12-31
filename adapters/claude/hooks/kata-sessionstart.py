"""adapters/claude/hooks/kata-sessionstart.py — SessionStart re-anchor hook (CA-L18).

On a post-compaction (``source == "compact"``) or respawned (``source == "resume"``)
SessionStart, this hook injects a re-anchor instruction into the fresh model context via
``hookSpecificOutput.additionalContext`` (GROUNDING-CLAUDE.md G2 — CONFIRMED mechanism).

Contract (DESIGN CA-L18; protocol/handoff.md:7):
- The re-anchor instruction points at the newest ``.planning/HANDOFF.md`` (the canonical
  durable handoff path — NOT the brief's "SELFHANDOFF.md"; SR-9). Orientation tiers
  consume it 1:1.
- When the repository has a run record, the handoff is looked up through it
  (``kata_handoff_break.find_handoff``) and named by its path, or by its branch when the
  integration worktree is gone. Without a run record, or when the lookup fails, the session's
  own ``.planning/HANDOFF.md`` is used and the output is the same as before.
- A session's folder can be below the project's top folder. The closest handoff at or above it in the
  same checkout is then named by its path (AM-88).
- The instruction carries the CA-L19 staleness rule pointer (defined in protocol/handoff.md
  + kata-orient; this hook only references it) and the kata-orient 3-tier rebuild.
- A project with neither a handoff nor a ``.kata`` folder or ``kata.config`` at or above the session's
  folder does not use Kata: nothing is printed (AM-87). The hook runs in every session on the machine.
- Absent ``.planning/HANDOFF.md`` in a Kata project ⇒ the injected context says so and points at a kata-orient
  full 3-tier rebuild (degradation §4 row 8).
- The matcher set (which SessionStart sources fire this hook) lives in the settings snippet;
  this hook additionally guards on ``source`` so a non-anchor source (startup/clear) is a
  clean no-op.
- FAIL-SOFT: any exception ⇒ silent exit 0. A hook must NEVER break the user's session
  (mirrors adapters/claude/hooks/kata-precompact.py). Never raises, never hangs.

The hook reads the SessionStart stdin JSON (fields ``source`` and ``cwd``). ``cwd`` is the
session's working directory (the target repo) and is used to find the handoff. Without a run
record the injected instruction references the relative ``.planning/HANDOFF.md`` path, resolved
by the resumed agent in its own cwd. The hook prints where the handoff is, never its content.

Usage:
    Invoked by Claude Code via the SessionStart hook entry in
    adapters/claude/settings.snippet.json. Also callable directly for testing:

        python adapters/claude/hooks/kata-sessionstart.py < event.json
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

# SessionStart sources that re-anchor a session (G2 matcher set). A respawned
# ("resume") session re-anchors identically to a post-compaction one.
_ANCHOR_SOURCES = frozenset({"compact", "resume"})

_HANDOFF_REL = Path(".planning") / "HANDOFF.md"


def _should_anchor(source: object) -> bool:
    """True only for the compact/resume SessionStart sources (defence-in-depth guard)."""
    return isinstance(source, str) and source in _ANCHOR_SOURCES


def _resolve_base(payload: object) -> Path:
    """Resolve the session's working dir from the payload ``cwd``, else the process cwd."""
    if isinstance(payload, dict):
        cwd = payload.get("cwd")
        if isinstance(cwd, str) and cwd:
            return Path(cwd)
    return Path(os.getcwd())


def _run_handoff(base: Path) -> str | None:
    """The handoff of the newest run record, or one above the session's folder; None for the session's own path."""
    try:
        tools_dir = str(Path(__file__).resolve().parents[3] / "tools")
        if tools_dir not in sys.path:
            sys.path.insert(0, tools_dir)
        from kata_handoff_break import find_handoff, nearest_file  # noqa: PLC0415  (path must be set first)

        found = find_handoff(base, need_run=True)
        if found is None and not (base / _HANDOFF_REL).is_file():
            above = nearest_file(base, _HANDOFF_REL.as_posix())
            found = str(above) if above is not None else None
        return found
    except Exception as exc:  # noqa: BLE001  (fail-soft: the session's own path still works)
        print(f"[kata-sessionstart] handoff lookup: {type(exc).__name__}: {exc}", file=sys.stderr)
        return None


def _uses_kata(base: Path) -> bool:
    """True when the session's folder, or one above it, shows that Kata is used there."""
    tools_dir = str(Path(__file__).resolve().parents[3] / "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    import kata_scope  # noqa: PLC0415  (path must be set first)

    return kata_scope.is_kata_scope(base.resolve())


def _describe(location: str) -> str:
    """How the agent reaches a handoff that ``find_handoff`` returned."""
    if os.path.isabs(location):
        return f"the newest handoff, `{location}`"
    return (
        f"the newest handoff, on the run's integration branch: `git show {location}` (if that shows no file, "
        "there is no handoff: rebuild via kata-orient)"
    )


def _build_context(*, handoff_exists: bool, location: str | None = None) -> str:
    """The additionalContext re-anchor instruction (CA-L18), tailored to HANDOFF presence.

    *location* is what the lookup gave; without it the relative path is named.
    """
    if handoff_exists:
        handoff = _describe(location) if location else "the newest `.planning/HANDOFF.md`"
        return (
            "KataHarness re-anchor (post-compaction / resumed session): before doing "
            f"anything else, re-anchor on {handoff} — read it in the "
            "Read-in order it prescribes and confirm the green numbers. Then apply the handoff "
            "staleness rule (protocol/handoff.md): if any board DONE/DECISION line is newer "
            "than the HANDOFF.md git commit, the handoff is demoted from sole-anchor to "
            "context-input and the kata-orient 3-tier rebuild is authoritative. Rebuild full "
            "context via kata-orient (3-tier). Orientation tiers consume it 1:1."
        )
    return (
        "KataHarness re-anchor (post-compaction / resumed session): no `.planning/HANDOFF.md` "
        "was found in this repo — there is no durable handoff to anchor on. Before doing "
        "anything else, rebuild full context via a kata-orient full 3-tier rebuild."
    )


def _main() -> None:
    """Read the SessionStart event and, for anchor sources, inject the re-anchor context."""
    # Bytes-read + explicit UTF-8: Windows text-mode stdin defaults to the ANSI
    # codepage, so a non-ASCII cwd would UnicodeDecodeError into a silent no-op (F7).
    raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    payload = json.loads(raw) if raw.strip() else {}
    source = payload.get("source") if isinstance(payload, dict) else None
    if not _should_anchor(source):
        return  # startup/clear (or unknown) — clean no-op, no injection

    base = _resolve_base(payload)
    location = _run_handoff(base)
    handoff_exists = location is not None or (base / _HANDOFF_REL).is_file()
    if not handoff_exists and not _uses_kata(base):
        return
    context = _build_context(handoff_exists=handoff_exists, location=location)

    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "SessionStart",
                    "additionalContext": context,
                }
            }
        )
    )


if __name__ == "__main__":
    try:
        _main()
    except Exception as exc:  # noqa: BLE001  (fail-soft: never break the user's session)
        # One stderr breadcrumb so a broken install is distinguishable from a
        # clean no-op (F8); still exit 0, never block the session.
        try:
            print(f"[kata-sessionstart] fail-soft: {type(exc).__name__}: {exc}", file=sys.stderr)
        except Exception:  # noqa: BLE001
            pass
