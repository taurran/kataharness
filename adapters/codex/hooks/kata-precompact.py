"""Codex PreCompact hook: save the board to ``refs/kata/trail`` before the context is compacted.

Codex starts it from Kata's installed copy, for every session on this machine, with one JSON object on standard
input (``session_id``, ``cwd``). It acts only in a project that Kata uses: the main checkout has a ``.kata`` folder
or a ``kata.config``.

- It writes ``<main>/.kata/hooks-seen/<session-id>.json``. ``krun status`` calls hooks active only for a session that
  has this file.
- It calls ``kata_trail.snapshot_board`` in the environment that the ``krun`` command uses, so Git runs no hook and
  no program of the project.

It prints nothing, because Codex refuses output fields that it does not know. It never fails the session: any error is
one line on standard error, and the exit code is 0. Nothing in Kata depends on this hook; it may never fire (DESIGN L4).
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
    seen = {"at": krun_env.DEFAULT_DEPS.now().isoformat(), "event": "PreCompact", "session": session}
    text = json.dumps(seen, sort_keys=True, indent=2) + "\n"
    krun_env.write_in(main, f".kata/hooks-seen/{session}.json", text.encode("utf-8"))


def _report(error: Exception) -> None:
    print(f"[kata-precompact] {type(error).__name__}: {error}", file=sys.stderr)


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
    except Exception as error:  # noqa: BLE001  the snapshot below is still useful
        _report(error)
    import kata_trail
    import krun_env

    with krun_env.own_environment(main, temp_dirs=krun_env.DEFAULT_DEPS.temp_dirs):
        kata_trail.snapshot_board(str(main))


if __name__ == "__main__":
    try:
        _run()
    except Exception as error:  # noqa: BLE001  never fail the session
        _report(error)
