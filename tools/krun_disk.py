"""krun_disk.py - build output and room on the drive: measuring, deleting and shrinking folders (bounded-disk B5, B6, B10).

It decides nothing about work. Who calls it has made sure that a folder may be shrunk, and only build output goes: folders
that Git ignores and that a build tool makes from the source alone.
"""
from __future__ import annotations

import errno
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import krun_env
import krun_process
from fs_atomic import patiently
from krun_env import Refusal
from krun_git import git
from project_copy import delete_folder, long_path, size

#: Where build output lies while it is deleted. Kata's own folder for copies, so a rest of it is no work and goes with the next clean-up.
_TRASH = ".kata/copies"


def delete_quickly(folder: Path) -> None:
    """Delete a folder in one walk where no link leads to it. Says nothing about what stays; the caller looks."""
    if os.path.realpath(folder.parent) == str(folder.parent):
        delete_folder(folder, waits=(), quiet=True)


def _aside(path: Path) -> Path:
    return path.with_name(f".{path.name}.kata-moved")


def take_back(path: Path) -> None:
    """Give a folder its name again when a stop came between the two steps of ``why_held``."""
    if not os.path.lexists(path) and os.path.lexists(_aside(path)):
        patiently(os.rename, _aside(path), path)


def why_held(path: Path, os_name: str = os.name) -> str:
    """Why Windows would delete only a part of a folder, or "". It renames no folder in which a file is open, so that is tried, and taken back.

    Without this a program that is still ending would leave half a worktree.
    """
    if os_name != "nt" or not os.path.lexists(path):
        return ""
    try:
        patiently(os.rename, path, _aside(path))
        take_back(path)
    except OSError as error:
        return f"still in use: {error.strerror or error}"
    return ""


def _holds_repository(folder: Path) -> bool:
    waiting = [Path(long_path(folder))]
    while waiting:
        with os.scandir(waiting.pop()) as entries:
            for entry in entries:
                if entry.name.casefold() == ".git":
                    return True
                if entry.is_dir(follow_symlinks=False) and not entry.is_junction():
                    waiting.append(Path(entry.path))
    return False


def build_output(repo: Path, worktree: Path) -> list[str]:
    """What build tools made in a worktree: whole folders, or the entries of one in which somebody put something else. Relative to it.

    A folder that holds a repository or cannot be read is not named. Git names a folder as a whole only when it ignores all of it, so none of these holds a file of the commit.
    """
    listing = git(repo, "ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "-z", worktree=worktree).out
    found = []
    for name in listing.split("\0"):
        rel = name.rstrip("/")
        if not name.endswith("/") or rel.split("/")[0] in ("", ".kata"):
            continue
        try:
            place = krun_env.contained(worktree, rel)
            made = None if place.is_symlink() or place.is_junction() else krun_env.made_in(worktree, rel)
            if made and not _holds_repository(place):
                found += [f"{rel}/{one}" for one in made[0]] if made[1] else [rel]
        except (OSError, Refusal):
            continue
    return found


@dataclass(frozen=True)
class Shrunk:
    """What went (``folders``, ``freed`` bytes), and ``why`` something stayed, or ""."""

    folders: tuple[str, ...] = ()
    freed: int = 0
    why: str = ""


def shrink(repo: Path, worktree: Path, *, token: Callable[[int], str], since: str | None = None) -> Shrunk:
    """Delete the build output of a worktree that nobody works in now. Everything else in it stays.

    ``since`` is the start of the run; without it a program that cannot be looked at is taken for one that has nothing to do with this.
    Never raises for a folder that cannot be read or deleted.
    """
    try:
        names = build_output(repo, worktree)
        if names and krun_process.can_inspect():
            users = krun_process.find_users(worktree, krun_process.read_launched(worktree), since=since or datetime.now(UTC).isoformat())
            if users:
                return Shrunk(why=f"in use by {', '.join(f'{user.command or 'a program'} ({user.pid})' for user in users)}")
    except (OSError, Refusal, krun_process.CannotInspect) as error:
        return Shrunk(why=getattr(error, "message", "") or str(error))
    gone, freed, why = [], 0, ""
    trash, full = worktree / _TRASH, False
    try:
        os.makedirs(trash, exist_ok=True)
        if os.path.realpath(trash) != str(trash):
            raise OSError(f"a link leads to {_TRASH}")
    except OSError as error:
        full = error.errno in (errno.ENOSPC, errno.EDQUOT)
        if not full:
            return Shrunk(why=str(error))
    for name in names:
        away = worktree / name if full else trash / f"old-{token(8)}"
        try:
            if not full:
                patiently(os.rename, worktree / name, away)  # all of it or nothing: Windows refuses while a file in it is open
        except OSError as error:
            why = why or f"{name} is still in use: {error.strerror or error}"
            continue
        gone.append(name)
        before = size(away)
        delete_quickly(away)
        freed += before - (size(away) if os.path.lexists(away) else 0)
    return Shrunk(tuple(gone), freed, why)
