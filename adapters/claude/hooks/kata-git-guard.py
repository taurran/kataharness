"""adapters/claude/hooks/kata-git-guard.py — PreToolUse guard for the kata-gitops rule.

Refuses an agent's Bash/PowerShell command when it would write to a repository's default branch:
a commit, merge, cherry-pick, revert or am while ``master``/``main`` (or the remote's HEAD branch) is
checked out; a push to the default branch; deleting it on the remote; or a plain force-push. The
decision logic is :func:`git_guard.check_shell_command` (``tools/git_guard.py``).

Contract:
- Stdin: the PreToolUse hook JSON; fields used are ``tool_name``, ``tool_input.command`` and ``cwd``.
- Only ``Bash`` and ``PowerShell`` tool calls are inspected; everything else passes untouched.
- Refusal: prints ``hookSpecificOutput`` with ``permissionDecision: "deny"`` and the reason, exit 0.
  The agent sees the reason and is pointed at the branch-and-PR route.
- There is deliberately no agent-settable override. A human who must write to the default branch does
  it themselves, outside the agent.
- Fail-open on internal error (exit 0, nothing printed, one line on stderr): a guard bug must not
  wedge every shell call. The server-side branch ruleset is the hard layer behind this one.

Usage:
    Registered by the PreToolUse entry in adapters/claude/settings.snippet.json. Also callable directly:

        python adapters/claude/hooks/kata-git-guard.py < event.json
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

_INSPECTED_TOOLS = frozenset({"Bash", "PowerShell"})


def decide(event: dict) -> dict | None:
    """Return the deny payload for a PreToolUse ``event``, or None to let it through."""
    if event.get("tool_name") not in _INSPECTED_TOOLS:
        return None
    command = (event.get("tool_input") or {}).get("command")
    if not isinstance(command, str) or "git" not in command.lower():
        return None
    tools_dir = Path(__file__).resolve().parents[3] / "tools"
    if str(tools_dir) not in sys.path:
        sys.path.insert(0, str(tools_dir))
    import git_guard  # noqa: PLC0415 — deferred so non-git calls pay nothing

    cwd = event.get("cwd") or os.getcwd()
    verdict = git_guard.check_shell_command(command, cwd)
    if verdict.allowed:
        return None
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": verdict.reason,
        }
    }


def _main() -> None:
    try:
        event = json.loads(sys.stdin.read() or "{}")
        payload = decide(event) if isinstance(event, dict) else None
        if payload is not None:
            print(json.dumps(payload))
    except Exception as exc:  # noqa: BLE001 — fail-open by contract; ruleset is the hard layer
        print(f"kata-git-guard: internal error, allowing: {exc!r}", file=sys.stderr)
    sys.exit(0)


if __name__ == "__main__":
    _main()
