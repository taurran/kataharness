"""Codex SessionStart hook: note that hooks run, and after a compaction or a resume say how to go on.

Codex starts it from Kata's installed copy, for every session on this machine, with one JSON object on standard
input (``session_id``, ``cwd``, ``source``). It acts only in a project that Kata uses: the main checkout has a
``.kata`` folder or a ``kata.config``.

- It writes ``<main>/.kata/hooks-seen/<session-id>.json``. ``krun status`` calls hooks active only for a session that
  has this file.
- For the sources ``compact`` and ``resume`` it prints
  ``{"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "..."}}``.

It never fails the session: any error is one line on standard error, and the exit code is 0. Nothing in Kata
depends on this hook; it may never fire (DESIGN L4).
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True  # the installed copy must stay as recorded

import json  # noqa: E402
import re  # noqa: E402
from pathlib import Path  # noqa: E402

SET = Path(__file__).resolve().parents[3]


def _main_checkout(payload: dict) -> Path | None:
    """The main checkout of the session's repository, or None when Kata has no business there."""
    import kata_scope
    import krun_env

    start = kata_scope.resolve_start(payload) or Path.cwd()
    for folder in (start, *start.parents):
        if (folder / ".git").exists():
            common = krun_env.common_dir(folder)
            main = common.parent if common.name == ".git" else folder
            return main if kata_scope.is_kata_scope(main, max_levels=1) else None
    return None


def _note_seen(main: Path, payload: dict) -> None:
    import krun_env

    session = payload.get("session_id")
    if not isinstance(session, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", session):
        raise ValueError("the hook input has no usable session_id")
    seen = {"at": krun_env.DEFAULT_DEPS.now().isoformat(), "event": "SessionStart", "session": session}
    text = json.dumps(seen, sort_keys=True, indent=2) + "\n"
    krun_env.write_in(main, f".kata/hooks-seen/{session}.json", text.encode("utf-8"))


def _context(handoff: str | None) -> str:
    """What the session is told. ``handoff`` is a path, ``"<branch>:<path>"`` or None."""
    text = (
        "KataHarness, after a compaction or in a resumed session. Before anything else read "
        f"`{SET / 'adapters' / 'codex' / 'BINDINGS.md'}` and follow its section \"After a compaction or in a new chat\": "
        "`krun status`, then `krun resume`. "
    )
    if handoff is None:
        return text + "There is no `.planning/HANDOFF.md`: rebuild the context with the kata-orient skill."
    how = f"`{handoff}`" if Path(handoff).is_absolute() else f"`git show {handoff}` (if that shows no file, there is none)"
    return text + (
        f"The newest handoff is {how}. Read it and apply the staleness rule of `{SET / 'protocol' / 'handoff.md'}`: "
        "if a DONE or DECISION line of the board is newer than the handoff's commit, the handoff is only context. "
        "Then rebuild the context with the kata-orient skill."
    )


def _report(error: Exception) -> None:
    print(f"[kata-sessionstart] {type(error).__name__}: {error}", file=sys.stderr)


def _run() -> None:
    sys.path.insert(0, str(SET / "tools"))
    payload = json.loads(sys.stdin.buffer.read().decode("utf-8", errors="replace"))
    if not isinstance(payload, dict):
        raise ValueError("the hook input is not a JSON object")
    main = _main_checkout(payload)
    if main is None:
        return
    try:
        _note_seen(main, payload)
    except Exception as error:  # noqa: BLE001  the context below is still useful
        _report(error)
    if payload.get("source") in ("compact", "resume"):
        from kata_handoff_break import find_handoff

        output = {"hookEventName": "SessionStart", "additionalContext": _context(find_handoff(main))}
        print(json.dumps({"hookSpecificOutput": output}))


if __name__ == "__main__":
    try:
        _run()
    except Exception as error:  # noqa: BLE001  never fail the session
        _report(error)
