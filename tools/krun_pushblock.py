"""krun_pushblock.py - the hook that stops pushes by mistake while a run is open.

The hook lies in ``<common>/hooks``, where Git finds it only while ``core.hooksPath`` is not set. An existing hook is
never replaced, and only a file that is still exactly Kata's own is removed. It guards against mistakes, not
against intent: Git has an option that skips it.

Contract: DESIGN L34; the state words are those of L5.
"""
from __future__ import annotations

import hashlib
import os
import re
import shlex
from collections.abc import Mapping
from pathlib import Path

import krun_env
import krun_git
from krun_env import Problem, Refusal

NAME = "pre-push"
_REL = f"hooks/{NAME}"
_SETTING = "core.hooksPath"


def _path(repo: str | os.PathLike[str]) -> Path:
    return krun_git.common_dir(repo) / "hooks" / NAME


def _content(run_id: str, path: Path) -> bytes:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,60}", run_id):
        raise Refusal("bad-run-id", f"{run_id!r} is not a run id", (run_id,))
    lines = (
        f"KataHarness: pushing from this repository is blocked while Kata run {run_id} is open.",
        "Closing the run removes this block. To remove it by hand, delete this file:",
        str(path),
    )
    script = ["#!/bin/sh", *(f"printf '%s\\n' {shlex.quote(line)} >&2" for line in lines), "exit 1", ""]
    return "\n".join(script).encode("utf-8", "surrogateescape")


def is_block(repo: str | os.PathLike[str], data: bytes) -> bool:
    """Whether this is a push block that Kata made for some run in this repository."""
    found = re.search(rb"while Kata run ([a-z0-9-]+) is open", data)
    return found is not None and data == _content(found[1].decode(), _path(repo))


def planned(repo: str | os.PathLike[str], run_id: str) -> dict:
    """The ``pushBlock`` entry of an installed block. Also tells a sweep what a crashed ``begin`` may have left."""
    path = _path(repo)
    return {"state": "active", "path": str(path), "sha256": hashlib.sha256(_content(run_id, path)).hexdigest()}


def obstacle(repo: str | os.PathLike[str]) -> Problem | None:
    """Why the block cannot be installed, or None. For asking the operator before anything is made."""
    value = krun_git.setting(repo, _SETTING)
    if value is not None:
        return Problem("hooks-path-set", f"{_SETTING} is set to {value!r}, so Git would not run Kata's hook. No push block is active.", (_SETTING,))
    path = _path(repo)
    if os.path.lexists(path):
        return Problem("push-hook-exists", f"The project has its own {NAME} hook at {path}. Kata does not replace it. No push block is active.", (str(path),))
    if os.path.lexists(path.parent) and os.path.realpath(path.parent) != str(path.parent):
        return Problem("hooks-folder-is-link", f"{path.parent} is a link. Kata writes no hook through it. No push block is active.", (str(path.parent),))
    return None


def install(repo: str | os.PathLike[str], run_id: str) -> dict:
    """Write the hook and return the ``pushBlock`` entry of the run record.

    When ``obstacle`` names a reason, nothing is written, the state is ``unavailable`` and ``sha256`` is None.
    """
    state = planned(repo, run_id)
    if obstacle(repo) is None:
        path = Path(state["path"])
        try:
            krun_env.write_in(path.parents[1], _REL, _content(run_id, path), new=True)
        except Refusal as refusal:
            if refusal.code != "file-exists":  # somebody else's hook came first
                raise
        else:
            path.chmod(0o755)
            return state
    return {**state, "state": "unavailable", "sha256": None}


def prove(repo: str | os.PathLike[str], worktree: str | os.PathLike[str]) -> bool:
    """Run the installed hook with Git, in ``<main>`` and in ``worktree``. True when both refuse with Kata's message.

    Only ``begin`` calls this. Git also fails when it finds no hook, so the exit code alone proves nothing.
    """
    env = krun_env.operator_environ()
    for folder in (repo, worktree):
        if _hooks_path_set(repo, folder):
            return False
        argv = krun_git.hook_argv(repo, folder, _path(repo).parent, NAME, ())
        done = krun_env.run(argv, cwd=folder, env=env, timeout=60)
        if done.timed_out or done.exit != 1 or "KataHarness: pushing" not in done.err:
            return False
    return True


def _hooks_path_set(repo: str | os.PathLike[str], worktree: str | os.PathLike[str]) -> bool:
    """True when any settings file that counts in this worktree sets ``core.hooksPath``. A worktree can have its own."""
    listing = krun_git.git(repo, "config", "--show-scope", "-z", "--get-all", _SETTING, worktree=worktree).out
    return any(scope != "command" for scope in listing.split("\0")[:-1:2])  # "command" is Kata's own option


def _unchanged(repo: str | os.PathLike[str], state: Mapping) -> bool:
    """True when the hook file is exactly what the run recorded. Follows no link."""
    try:
        data = krun_env.read_in(krun_git.common_dir(repo), _REL)
    except (OSError, Refusal):
        return False
    return hashlib.sha256(data).hexdigest() == state.get("sha256")


def verify(repo: str | os.PathLike[str], state: Mapping) -> str:
    """The state word now, from the setting and the file. Starts no hook, changes nothing and refuses nothing."""
    if state["state"] not in ("active", "no longer active"):
        return state["state"]
    usable = os.name == "nt" or os.access(_path(repo), os.X_OK)  # Git skips a hook that is not executable
    if usable and krun_git.setting(repo, _SETTING) is None and _unchanged(repo, state):
        return "active"
    return "no longer active"


def remove(repo: str | os.PathLike[str], state: Mapping) -> str:
    """Remove the hook if it is still exactly what Kata installed. Returns the new state word.

    ``no longer active`` means that a changed file was left in place. The caller makes sure that the block belongs
    to the run that is being closed.
    """
    if state["state"] not in ("active", "no longer active"):
        return state["state"]
    if not os.path.lexists(_path(repo)):
        return "removed"
    if not _unchanged(repo, state):
        return "no longer active"
    krun_env.remove_in(krun_git.common_dir(repo), _REL)
    return "removed"
