"""kata_handoff_break.py — the SESSION BREAK notice KataHarness prints at a handoff.

The session boundary is the one place the harness cannot act for the operator: no agent can
trigger ``/clear`` or ``/compact``, or start a successor session. So the boundary is a
handoff to a human, and it gets an official form rather than prose the model may or may not
remember to write.

What this closes: ``kata-precompact.py`` NUDGES the model to write a handoff, while the
``SessionStart`` hook mechanically injects a pointer to it. The read half was code; the
write half was a suggestion. This gives the operator-facing half a deterministic owner
(KH-T01).

Terse by design. The re-entry block carries CONCRETE commands and their expected values so
the successor verifies rather than trusts; everything else is one line or omitted.

Rendering is deterministic: no clock, no environment reads, no I/O. Any timestamp is passed in
by the caller (DETERMINISM-DOCTRINE law 7). Brand/rule/width match ``kata_banner``.

:func:`find_handoff` answers where the handoff is. It only reads files and starts no process, so
the session-start hooks can use it too.

Public API
----------
render_break(*, handoff_path, repo, branch, head, master, gates, owed=(), next_step=None,
             stamp=None, width=None) -> str
render_reentry(*, handoff_path, repo, branch, master) -> str
find_handoff(base, *, need_run=False) -> str | None
"""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import UTC, datetime
from pathlib import Path

HANDOFF_REL = ".planning/HANDOFF.md"

#: Branch names that Kata makes. No part can be empty or start with a dot, so a name from a run
#: record cannot lead out of the folder with the references.
_BRANCH_RE = re.compile(r"[\w-][\w.-]*(/[\w-][\w.-]*)*")

BRAND = "KATAHARNESS 改善型"
_WIDTH = 74
_RULE = "━"

#: The successor-session orientation. Deliberately short: a large, prescriptive handoff
#: makes a large orientation redundant. Its jobs are to name the authoritative artifact,
#: give the verification commands WITH their expected values, and forbid acting on a mismatch.
_REENTRY_TEMPLATE = """\
Read {handoff} in full — it is the authoritative state.

Verify before acting. STOP and report on any mismatch:
  git status --porcelain                          -> empty
  git stash list                                  -> empty
  git rev-parse --short origin/master             -> {master}
  git rev-parse --abbrev-ref HEAD                 -> {branch}
  cd tools && uv run python scripts/gauntlet.py   -> 4/4 PASS
  (use `uv run` — the .venv python false-reds 2 integration tests offline)

§3 DECISIONS are settled; do not re-litigate. Continue from §5 NEXT STEP."""


def _dwidth(s: str) -> int:
    """Display width in terminal columns (CJK wide/fullwidth glyphs count as 2)."""
    return sum(2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in s)


def _center(text: str, width: int) -> str:
    pad = width - _dwidth(text)
    return (" " * (pad // 2) + text) if pad > 0 else text


def _bullet(label: str, value: str) -> str:
    return f"  {label:<10}{value}"


def render_reentry(*, handoff_path: str, branch: str, master: str) -> str:
    """Return the AGENT PROMPT for the successor session — this IS the orientation.

    Deliberately contains **no shell command**. The `cd` is a terminal action taken before
    the agent exists; mixing it in makes the block unpasteable anywhere — half belongs in a
    shell, half in a chat box. ``render_break`` presents them as two numbered steps.
    """
    return _REENTRY_TEMPLATE.format(
        handoff=handoff_path, branch=branch, master=master)


def render_break(
    *,
    handoff_path: str,
    repo: str,
    branch: str,
    head: str,
    master: str,
    gates: str,
    owed: tuple[str, ...] = (),
    next_step: str | None = None,
    stamp: str | None = None,
    width: int | None = None,
) -> str:
    """Render the SESSION BREAK notice. Reads nothing; byte-stable for given inputs."""
    w = width or _WIDTH
    rule = _RULE * w
    out: list[str] = [rule, _center(f"{BRAND}  ·  SESSION BREAK", w), rule, ""]

    out.append(_bullet("handoff", handoff_path))
    out.append(_bullet("branch", f"{branch} @ {head}"))
    out.append(_bullet("master", master))
    out.append(_bullet("gates", gates))
    if stamp:
        out.append(_bullet("written", stamp))
    out.append("")
    out.append("  ▶ RUN /clear — not /compact, which keeps a lossy summary of a window")
    out.append("                 this handoff already replaces.")
    out.append("")
    out.append(rule)
    out.append("  ①  SHELL — only when launching a NEW terminal.")
    out.append("     Staying in this window and running /clear? Skip to ②.")
    out.append(rule)
    out.append("")
    out.append(f"  cd {repo}")
    out.append("")
    out.append(rule)
    out.append("  ②  AGENT PROMPT — paste INTO the session, after /clear")
    out.append(rule)
    out.append("")
    out.append(render_reentry(handoff_path=handoff_path, branch=branch, master=master))
    out.append("")

    if owed:
        out.append(rule)
        out.append("  OWED TO YOU")
        out.append(rule)
        out.extend(f"  · {item}" for item in owed)
        out.append("")

    if next_step:
        out.append(f"  NEXT: {next_step}")
        out.append("")

    out.append(rule)
    return "\n".join(out)


def _read(path: Path) -> str:
    """The file's text, or "" when it cannot be read."""
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return ""


def _repository(base: Path) -> tuple[Path | None, Path]:
    """The common Git folder and the main checkout; ``(None, base)`` outside a repository."""
    for folder in (base, *base.parents):
        dot_git = folder / ".git"
        if dot_git.is_dir():
            return dot_git, folder
        if dot_git.is_file():  # a linked worktree, or a submodule
            git_dir = folder / _read(dot_git).removeprefix("gitdir:").strip()
            shared = _read(git_dir / "commondir").strip()
            if not shared:
                return git_dir, folder
            common = (git_dir / shared).resolve()
            return common, common.parent if common.name == ".git" else folder
    return None, base


def nearest_file(base: str | Path, relative: str) -> Path | None:
    """The file *relative* in *base* or in the closest folder above it, up to the top of the checkout.

    A session's folder follows its shell, so a hook is often started below the project's top folder.
    Outside a repository only *base* counts.
    """
    start = Path(base).resolve()
    top = next((folder for folder in (start, *start.parents) if (folder / ".git").exists()), start)
    for folder in (start, *start.parents):
        if (folder / relative).is_file():
            return folder / relative
        if folder == top:
            return None
    return None


def _newest_run(common: Path) -> dict | None:
    """The record of the run with the latest first session, then the higher run id."""
    newest: tuple[datetime, str] | None = None
    result = None
    for path in (common / "kata" / "runs").glob("*/record.json"):
        try:
            record = json.loads(_read(path))
            started = datetime.fromisoformat(record["sessions"][0]["from"])
        except (ValueError, TypeError, LookupError):
            continue  # not a run yet, or not readable as one
        if started.tzinfo is None:
            started = started.replace(tzinfo=UTC)
        key = (started, path.parent.name)
        if newest is None or key > newest:
            newest, result = key, record
    return result


def _branch_exists(common: Path, branch: object) -> bool:
    if not isinstance(branch, str) or not _BRANCH_RE.fullmatch(branch):
        return False
    ref = f"refs/heads/{branch}"
    return (common / ref).is_file() or any(
        line.endswith(f" {ref}") for line in _read(common / "packed-refs").splitlines()
    )


def _run_handoff(common: Path, record: dict) -> str | None:
    integration = record.get("integration")
    if not isinstance(integration, dict):
        return None
    path, branch = integration.get("path"), integration.get("branch")
    if isinstance(path, str) and Path(path).is_absolute() and Path(path).is_dir():
        handoff = Path(path) / HANDOFF_REL
        return str(handoff) if handoff.is_file() else None
    return f"{branch}:{HANDOFF_REL}" if _branch_exists(common, branch) else None


def find_handoff(base: str | Path, *, need_run: bool = False) -> str | None:
    """Where the current handoff is: an absolute path, or ``"<branch>:<path>"``, or ``None``.

    The newest run's integration worktree if it exists, otherwise that run's branch, otherwise
    the main checkout. Whether a branch holds the file is not checked, because that needs Git.
    *base* is any folder of the repository; outside a repository it stands for the main checkout.

    With *need_run*, the answer is ``None`` when the repository has no run record, so that a
    caller can keep its own path for a project that never had a run.
    """
    common, main = _repository(Path(base).resolve())
    record = _newest_run(common) if common is not None else None
    if record is not None and common is not None:
        found = _run_handoff(common, record)
        if found is not None:
            return found
    elif need_run:
        return None
    handoff = main / HANDOFF_REL
    return str(handoff) if handoff.is_file() else None


def _main(argv: list[str] | None = None) -> int:
    """CLI so the conductor emits the break instead of re-authoring it in prose.

    Windows: the notice renders `━` and `改善型`. On a cp1252 console or redirected stdout
    this would crash, so stdout is reconfigured to UTF-8 with ``errors="replace"`` — glyphs
    degrade, the break still prints. Same mitigation `kata_dash` uses, same reason.
    """
    import argparse
    import sys

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except (AttributeError, ValueError, OSError):
        pass

    p = argparse.ArgumentParser(description="Emit the KataHarness SESSION BREAK notice.")
    p.add_argument("--handoff", default=None,
                   help="Default: the handoff of the newest run of --repo, else .planning/HANDOFF.md")
    p.add_argument("--repo", required=True)
    p.add_argument("--branch", required=True)
    p.add_argument("--head", required=True)
    p.add_argument("--master", required=True)
    p.add_argument("--gates", required=True)
    p.add_argument("--owed", action="append", default=[])
    p.add_argument("--next-step", default=None)
    p.add_argument("--stamp", default=None, help="Display-only; never derived here (law 7).")
    a = p.parse_args(argv)

    handoff = a.handoff or find_handoff(a.repo, need_run=True) or HANDOFF_REL
    print(render_break(
        handoff_path=handoff, repo=a.repo, branch=a.branch, head=a.head,
        master=a.master, gates=a.gates, owed=tuple(a.owed),
        next_step=a.next_step, stamp=a.stamp,
    ))
    return 0


if __name__ == "__main__":  # pragma: no cover - thin CLI wrapper
    raise SystemExit(_main())
