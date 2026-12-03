#!/usr/bin/env python3
"""git_guard — refuse direct writes to a repository's default branch (kata-gitops).

The harness's git-ops rule (skill ``kata-gitops``): work lands on the default branch only through a
pull request, after CI is green, a review, and the human's explicit go-ahead. This module is the
**local** enforcement layer for that rule; the server-side branch ruleset is the hard layer.

Three entry points share one decision core:

* :func:`check_shell_command` — classify an agent's shell command (used by the Claude adapter's
  ``PreToolUse`` hook, ``adapters/claude/hooks/kata-git-guard.py``). Handles bash and PowerShell
  shapes: ``&&``/``||``/``;``/``|``/``&``/newline chains, subshells, ``cd``/``Set-Location``/
  ``Push-Location``, ``git -C``, wrapper commands (``sudo``, ``env``, ``xargs``, ``&``, a full path
  to ``git.exe``), and nested ``bash -c "…"`` / ``pwsh -Command "…"`` strings.
* ``python git_guard.py pre-commit`` — a git ``pre-commit`` hook body.
* ``python git_guard.py pre-push`` — a git ``pre-push`` hook body (reads the ref lines git passes on
  stdin).

What is refused:

* creating a commit while the default branch is checked out (``commit``, ``merge``, ``cherry-pick``,
  ``revert``, ``am``; their ``--abort``/``--quit``/``--continue``/``--skip`` forms are allowed) —
  including when an earlier ``git switch``/``git checkout`` in the same command line moves onto it;
* pushing to the default branch, by name, ``HEAD:<default>``, ``refs/heads/<default>``, or a bare
  ``git push`` while on it; ``--mirror``/``--all``; deleting it on the remote;
* force-pushing (``--force``, ``-f``, ``+refspec``) to any branch — only ``--force-with-lease`` on a
  non-default branch is allowed, and never alongside a plain ``--force``;
* moving the default branch's ref directly (``git branch -f|-M|-C <default>``,
  ``git update-ref refs/heads/<default>``).

Not detected (behavioural rules in the skill, backstopped by the ruleset): ``gh pr merge`` without the
human's go-ahead, local ``reset``/``rebase`` on the default branch (harmless until pushed, and the
push is refused), and anything hidden behind aliases, scripts or variables.

It is stdlib-only and best effort.
"""
from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

#: Branch names always treated as default branches, in addition to the remote's HEAD.
ALWAYS_PROTECTED = frozenset({"master", "main"})

#: git subcommands that create a commit on the checked-out branch.
COMMIT_CREATING = frozenset({"commit", "merge", "cherry-pick", "revert", "am"})

#: flags that end or resume an in-progress operation rather than create a new commit.
_SEQUENCER_FLAGS = frozenset({"--abort", "--quit", "--continue", "--skip"})

#: shell control operators and grouping that separate simple commands.
_SEGMENT_SPLIT = re.compile(r"&&|\|\||;|\||&|\n|\$\(|`|\(|\)|\{|\}")

#: git global options that take a separate value argument.
_GLOBAL_OPTS_WITH_VALUE = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace"})

#: directory-changing commands (bash and PowerShell, case-insensitive).
_CD_COMMANDS = frozenset({"cd", "pushd", "set-location", "push-location", "sl", "chdir"})

#: shells whose next string argument is itself a command line.
_SHELLS = frozenset({"bash", "sh", "zsh", "dash", "pwsh", "powershell", "cmd"})
_SHELL_COMMAND_FLAGS = frozenset({"-c", "-command", "/c", "/k", "-encodedcommand"})


@dataclass(frozen=True)
class Verdict:
    """Outcome of a guard check: ``allowed`` False carries a human-readable ``reason``."""

    allowed: bool
    reason: str = ""


ALLOW = Verdict(True)


# --------------------------------------------------------------------------- #
# Repository facts
# --------------------------------------------------------------------------- #
def _git(args: list[str], cwd: str | os.PathLike[str]) -> str | None:
    """Run a read-only git command; return stripped stdout or None on failure."""
    try:
        proc = subprocess.run(
            ["git", *args], cwd=str(cwd), capture_output=True, text=True, timeout=10, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()


def protected_branches(cwd: str | os.PathLike[str]) -> frozenset[str]:
    """Return the default-branch names for the repo at ``cwd``.

    ``master`` and ``main`` are always included; the remote ``origin``'s HEAD branch is added when
    git knows it.
    """
    names = set(ALWAYS_PROTECTED)
    head = _git(["symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"], cwd)
    if head and "/" in head:
        names.add(head.split("/", 1)[1])
    return frozenset(names)


def current_branch(cwd: str | os.PathLike[str]) -> str | None:
    """Return the checked-out branch name at ``cwd`` (None when detached or not a repo)."""
    name = _git(["symbolic-ref", "--quiet", "--short", "HEAD"], cwd)
    return name or None


# --------------------------------------------------------------------------- #
# Pure decision core
# --------------------------------------------------------------------------- #
def _strip_ref(ref: str) -> str:
    """Normalize a destination ref to a short branch name."""
    return ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ref


def check_commit(
    branch: str | None, protected: frozenset[str], subcommand: str = "commit", args: list[str] | None = None
) -> Verdict:
    """Refuse a commit-creating ``subcommand`` while a protected branch is checked out."""
    if args and any(a in _SEQUENCER_FLAGS for a in args):
        return ALLOW
    if branch is not None and branch in protected:
        return Verdict(
            False,
            f"kata-gitops: `git {subcommand}` on default branch '{branch}' is refused. "
            "Create a branch (git switch -c <type>/<topic>), commit there, and open a pull request.",
        )
    return ALLOW


def check_push_args(args: list[str], branch: str | None, protected: frozenset[str]) -> Verdict:
    """Decide a ``git push`` from its arguments (everything after ``push``)."""
    plain_force = False
    delete = False
    mirror_or_all = False
    positionals: list[str] = []
    skip_next = False
    for arg in args:
        if skip_next:
            skip_next = False
            continue
        if arg == "--force" or (arg.startswith("-") and not arg.startswith("--") and "f" in arg[1:]):
            plain_force = True
        elif arg in ("--delete", "-d"):
            delete = True
        elif arg in ("--mirror", "--all"):
            mirror_or_all = True
        elif arg in ("--repo", "--receive-pack", "--exec", "-o", "--push-option"):
            skip_next = True
        elif arg.startswith("-"):
            continue
        else:
            positionals.append(arg)

    if mirror_or_all:
        return Verdict(False, "kata-gitops: `git push --mirror/--all` would push the default branch; push one branch.")

    refspecs = positionals[1:]  # positionals[0] is the remote
    targets: list[str] = []
    for spec in refspecs:
        if spec.startswith("+"):
            plain_force = True
            spec = spec[1:]
        if ":" in spec:
            src, dst = spec.split(":", 1)
            if src == "":
                delete = True  # ":branch" deletes
        else:
            dst = spec
        if dst in ("HEAD", "@"):
            dst = branch or dst
        targets.append(_strip_ref(dst))
    if not refspecs and branch is not None:
        targets.append(branch)  # bare `git push [remote]` pushes the current branch

    hits = sorted({t for t in targets if t in protected})
    if hits and delete:
        return Verdict(False, f"kata-gitops: deleting default branch {hits} on the remote is refused.")
    if hits:
        return Verdict(
            False,
            f"kata-gitops: pushing to default branch {hits} is refused. Push your feature branch and "
            "open a pull request; the human merges after CI and review.",
        )
    if plain_force:
        return Verdict(
            False,
            "kata-gitops: plain force-push is refused. On your own unshared branch use "
            "--force-with-lease (alone); never rewrite a shared or default branch.",
        )
    return ALLOW  # --force-with-lease / --force-if-includes alone are the permitted forms


def check_ref_move(sub: str, args: list[str], protected: frozenset[str]) -> Verdict:
    """Refuse ``git branch -f|-M|-C <default>`` and ``git update-ref refs/heads/<default>``."""
    positionals = [a for a in args if not a.startswith("-")]
    if sub == "update-ref":
        if positionals and _strip_ref(positionals[0]) in protected and positionals[0].startswith("refs/heads/"):
            return Verdict(False, f"kata-gitops: moving default branch '{_strip_ref(positionals[0])}' with update-ref is refused.")
        return ALLOW
    forcing = any(a in ("-f", "--force", "-M", "-C") for a in args)
    renaming_onto = any(a in ("-m", "-M", "-c", "-C") for a in args) and len(positionals) >= 1
    if (forcing or renaming_onto) and positionals:
        target = positionals[-1] if renaming_onto else positionals[0]
        if target in protected:
            return Verdict(False, f"kata-gitops: rewriting default branch '{target}' with `git branch` is refused.")
    return ALLOW


def _switch_target(sub: str, args: list[str]) -> str | None:
    """Return the branch a ``git switch``/``git checkout`` moves onto, or None (path checkout etc.)."""
    if "--" in args:
        return None
    for i, arg in enumerate(args):
        if arg in ("-b", "-B", "-c", "-C", "--orphan") and i + 1 < len(args):
            return args[i + 1]
    positionals = [a for a in args if not a.startswith("-")]
    if sub == "switch" and positionals:
        return positionals[0]
    if sub == "checkout" and len(positionals) == 1:
        return positionals[0]
    return None


def _git_invocation(tokens: list[str]) -> tuple[str | None, list[str], str | None] | None:
    """Find ``git`` anywhere in a token list: return (``-C`` dir, args after subcommand, subcommand)."""
    start = None
    for idx, tok in enumerate(tokens):
        base = re.split(r"[\\/]", tok)[-1].lower()
        if base in ("git", "git.exe"):
            start = idx
            break
    if start is None:
        return None
    workdir: str | None = None
    i = start + 1
    while i < len(tokens):
        tok = tokens[i]
        if tok in _GLOBAL_OPTS_WITH_VALUE:
            if tok == "-C" and i + 1 < len(tokens):
                workdir = tokens[i + 1] if workdir is None else os.path.join(workdir, tokens[i + 1])
            i += 2
            continue
        if tok.startswith("-"):
            i += 1
            continue
        return workdir, tokens[i + 1:], tok
    return workdir, [], None


def _unquote(token: str) -> str:
    """Strip one layer of matching outer quotes from a token."""
    if len(token) >= 2 and token[0] == token[-1] and token[0] in "'\"":
        return token[1:-1]
    return token


def _tokens(segment: str) -> list[str]:
    """Tokenize one simple command, keeping Windows backslash paths intact."""
    try:
        return [_unquote(t) for t in shlex.split(segment, posix=False)]
    except ValueError:
        # unbalanced quotes, e.g. a `bash -c "a && b"` string cut by the segment split
        return [t.strip("'\"") for t in segment.split() if t.strip("'\"")]


def _native_path(path: str) -> str:
    """Map a Git-Bash style ``/c/dir`` path to ``C:/dir`` on Windows; other paths are unchanged."""
    m = re.match(r"^/([A-Za-z])(/.*)?$", path)
    if sys.platform == "win32" and m:
        return f"{m.group(1).upper()}:{m.group(2) or '/'}"
    return path


def _resolve(here: Path, target: str) -> Path:
    target = _native_path(os.path.expanduser(target))
    return Path(target) if os.path.isabs(target) else here / target


@dataclass
class _ShellState:
    """Simulated shell state across the segments of one command line."""

    here: Path
    branch_override: dict[str, str] = field(default_factory=dict)


def _check_segment(tokens: list[str], state: _ShellState, depth: int) -> Verdict:
    head = tokens[0].lower()
    if head in _CD_COMMANDS:
        args = [t for t in tokens[1:] if not t.startswith("-")]
        if args:
            state.here = _resolve(state.here, args[0])
        return ALLOW

    # nested command strings: bash -c "…", pwsh -Command "…", cmd /c "…"
    for i, tok in enumerate(tokens[:-1]):
        base = re.split(r"[\\/]", tok)[-1].lower().removesuffix(".exe")
        if base in _SHELLS:
            for j in range(i + 1, len(tokens) - 1):
                if tokens[j].lower() in _SHELL_COMMAND_FLAGS:
                    inner = _walk(tokens[j + 1], state, depth + 1)
                    if not inner.allowed:
                        return inner
                    break

    parsed = _git_invocation(tokens)
    if parsed is None:
        return ALLOW
    workdir, args, sub = parsed
    if sub is None:
        return ALLOW
    repo = _resolve(state.here, workdir) if workdir else state.here
    key = str(repo.resolve()) if repo.exists() else str(repo)

    if sub in ("switch", "checkout"):
        target = _switch_target(sub, args)
        if target:
            state.branch_override[key] = target
        return ALLOW
    if sub not in COMMIT_CREATING and sub not in ("push", "branch", "update-ref"):
        return ALLOW

    protected = protected_branches(repo)
    branch = state.branch_override.get(key) or current_branch(repo)
    if sub == "push":
        return check_push_args(args, branch, protected)
    if sub in ("branch", "update-ref"):
        return check_ref_move(sub, args, protected)
    return check_commit(branch, protected, sub, args)


def _walk(command: str, state: _ShellState, depth: int) -> Verdict:
    if depth > 3:
        return ALLOW
    for part in _SEGMENT_SPLIT.split(command):
        part = part.strip()
        if not part:
            continue
        tokens = _tokens(part)
        if not tokens:
            continue
        verdict = _check_segment(tokens, state, depth)
        if not verdict.allowed:
            return verdict
    return ALLOW


def check_shell_command(command: str, cwd: str | os.PathLike[str]) -> Verdict:
    """Classify an agent shell command; refuse the first git write to a default branch.

    ``cwd`` is the directory the command starts in; ``cd``-style segments and ``git -C`` move it, and
    an earlier ``git switch``/``git checkout`` in the same line changes the branch later segments see.
    """
    return _walk(command, _ShellState(here=Path(cwd)), 0)


def check_pre_push_lines(lines: list[str], protected: frozenset[str]) -> Verdict:
    """Decide a git ``pre-push`` hook from its stdin lines (``<lref> <lsha> <rref> <rsha>``)."""
    for line in lines:
        parts = line.split()
        if len(parts) != 4:
            continue
        local_ref, _local_sha, remote_ref, _remote_sha = parts
        target = _strip_ref(remote_ref)
        if target in protected:
            action = "deleting" if local_ref == "(delete)" else "pushing to"
            return Verdict(False, f"kata-gitops: {action} default branch '{target}' is refused; open a pull request.")
    return ALLOW


# --------------------------------------------------------------------------- #
# CLI (git hook bodies)
# --------------------------------------------------------------------------- #
def main(argv: list[str] | None = None) -> int:
    """Entry point: ``pre-commit`` or ``pre-push``. Exit 1 refuses the git operation."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] not in ("pre-commit", "pre-push"):
        print("usage: git_guard.py pre-commit | pre-push", file=sys.stderr)
        return 2
    cwd = os.getcwd()
    protected = protected_branches(cwd)
    if argv[0] == "pre-commit":
        verdict = check_commit(current_branch(cwd), protected)
    else:
        verdict = check_pre_push_lines(sys.stdin.read().splitlines(), protected)
    if not verdict.allowed:
        print(verdict.reason, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
