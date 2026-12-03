#!/usr/bin/env python3
"""git_guard — refuse direct writes to a repository's default branch (kata-gitops).

The harness's git-ops rule (skill ``kata-gitops``): work lands on the default branch only through a
pull request, after CI is green, a review, and the human's explicit go-ahead. This module is the
**local** enforcement layer for that rule; the server-side branch ruleset is the hard layer.

Three entry points share one decision core:

* :func:`check_shell_command` — classify an agent's shell command (used by the Claude adapter's
  ``PreToolUse`` hook, ``adapters/claude/hooks/kata-git-guard.py``).
* ``python git_guard.py pre-commit`` — a git ``pre-commit`` hook body.
* ``python git_guard.py pre-push`` — a git ``pre-push`` hook body (reads the ref lines git passes on
  stdin).

What is refused:

* creating a commit while the default branch is checked out (``commit``, ``merge``, ``cherry-pick``,
  ``revert``, ``am``);
* pushing to the default branch, by name, by ``HEAD:<default>``, by ``refs/heads/<default>``, or by a
  bare ``git push`` while the default branch is checked out;
* deleting the default branch on the remote;
* force-pushing (``--force``, ``-f``, ``+refspec``, ``--mirror``) to any branch — only
  ``--force-with-lease`` on a non-default branch is allowed.

It is stdlib-only. Shell parsing is best-effort (``shlex`` over ``&&``/``||``/``;``/``|``/newline
segments); the server-side ruleset backstops anything a creative command line slips past.
"""
from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

#: Branch names always treated as default branches, in addition to the remote's HEAD.
ALWAYS_PROTECTED = frozenset({"master", "main"})

#: git subcommands that create a commit on the checked-out branch.
COMMIT_CREATING = frozenset({"commit", "merge", "cherry-pick", "revert", "am"})

_SEGMENT_SPLIT = re.compile(r"&&|\|\||;|\||\n")

#: git global options that take a separate value argument.
_GLOBAL_OPTS_WITH_VALUE = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace"})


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
    """Normalize a push destination ref to a short branch name."""
    for prefix in ("refs/heads/",):
        if ref.startswith(prefix):
            return ref[len(prefix):]
    return ref


def check_commit(branch: str | None, protected: frozenset[str], subcommand: str = "commit") -> Verdict:
    """Refuse a commit-creating ``subcommand`` while a protected branch is checked out."""
    if branch is not None and branch in protected:
        return Verdict(
            False,
            f"kata-gitops: `git {subcommand}` on default branch '{branch}' is refused. "
            "Create a branch (git switch -c <type>/<topic>), commit there, and open a pull request.",
        )
    return ALLOW


def check_push_args(args: list[str], branch: str | None, protected: frozenset[str]) -> Verdict:
    """Decide a ``git push`` from its arguments (everything after ``push``)."""
    force = False
    lease = False
    delete = False
    mirror_or_all = False
    positionals: list[str] = []
    skip_next = False
    for arg in args:
        if skip_next:
            skip_next = False
            continue
        if arg in ("--force", "-f") or (arg.startswith("-") and not arg.startswith("--") and "f" in arg[1:]):
            force = True
        elif arg.startswith("--force-with-lease") or arg.startswith("--force-if-includes"):
            lease = True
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
            force = True
            spec = spec[1:]
        dst = spec.split(":", 1)[1] if ":" in spec else spec
        if ":" in spec and spec.split(":", 1)[0] == "":
            delete = True  # ":branch" deletes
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
    if force and not lease:
        return Verdict(
            False,
            "kata-gitops: plain force-push is refused. On your own unshared branch use "
            "--force-with-lease; never rewrite a shared or default branch.",
        )
    return ALLOW


def _git_invocation(tokens: list[str]) -> tuple[str | None, list[str], str | None] | None:
    """Parse a token list that starts with ``git``: return (``-C`` dir, args after subcommand, subcommand)."""
    if not tokens or os.path.basename(tokens[0]).lower() not in ("git", "git.exe"):
        return None
    workdir: str | None = None
    i = 1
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


def _segments(command: str) -> list[list[str]]:
    """Split a shell command line into token lists, one per simple command (best effort)."""
    out: list[list[str]] = []
    for part in _SEGMENT_SPLIT.split(command):
        part = part.strip()
        if not part:
            continue
        try:
            tokens = shlex.split(part, posix=True)
        except ValueError:
            tokens = part.split()
        # drop leading env assignments and `cd x` style wrappers we cannot follow
        while tokens and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[0]):
            tokens = tokens[1:]
        if tokens:
            out.append(tokens)
    return out


def _native_path(path: str) -> str:
    """Map a Git-Bash style ``/c/dir`` path to ``C:/dir`` on Windows; other paths are unchanged."""
    m = re.match(r"^/([A-Za-z])(/.*)?$", path)
    if sys.platform == "win32" and m:
        return f"{m.group(1).upper()}:{m.group(2) or '/'}"
    return path


def check_shell_command(command: str, cwd: str | os.PathLike[str]) -> Verdict:
    """Classify an agent shell command; refuse the first git write to a default branch.

    ``cwd`` is the directory the command runs in; a ``git -C <dir>`` is resolved against it, and a
    leading ``cd <dir>`` segment moves the directory used for later segments.
    """
    here = Path(cwd)
    for tokens in _segments(command):
        if tokens[0] == "cd" and len(tokens) > 1:
            target = _native_path(os.path.expanduser(tokens[1]))
            here = Path(target) if os.path.isabs(target) else (here / target)
            continue
        parsed = _git_invocation(tokens)
        if parsed is None:
            continue
        workdir, args, sub = parsed
        if sub is None:
            continue
        if workdir:
            workdir = _native_path(workdir)
            repo = Path(workdir) if os.path.isabs(workdir) else here / workdir
        else:
            repo = here
        if sub in COMMIT_CREATING or sub == "push":
            protected = protected_branches(repo)
            branch = current_branch(repo)
            verdict = (
                check_push_args(args, branch, protected)
                if sub == "push"
                else check_commit(branch, protected, sub)
            )
            if not verdict.allowed:
                return verdict
    return ALLOW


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
