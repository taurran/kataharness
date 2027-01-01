"""krun_worktree.py - the run's worktrees: making, starting, stopping, merging, restoring and removing them.

Two kinds of worktree exist. A *kept* one belongs to a task or to the integration branch and can hold the only
copy of someone's work, so every doubt keeps it and names the reason. A *throwaway* one is made for a check,
holds nobody's work and is always deleted. Nothing is ever forced and no branch is ever deleted.

Each thing is recorded as ``planned`` before it is made, ``created`` afterwards and ``removing`` before it goes.
``task-start`` also records the new attempt as ``running`` first. So a crash leaves a ``running`` attempt whose
items say how far it got, and its retry gets a name that is free. An ordinary error undoes all of it.

For ``resume`` and ``sweep`` (krun_sweep, krun_resume): ``remove``, ``remove_throwaway``, ``is_throwaway``,
``abort_merge`` and ``record_merge`` work from the record and from Git alone, also after a crash.

Contract: DESIGN L7, L8, L10, L13, L14, L19, L20, L28, L33, L36.
"""
from __future__ import annotations

import copy
import json
import os
import re
import stat
import time
from argparse import Namespace
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import disk_space
import krun_disk
import krun_env
import krun_permission
import krun_plan
import krun_process
import krun_record
import package_links
from fs_atomic import WAITS
from kata_trail import snapshot_board
from krun_env import OpResult, Refusal, read_in, remove_in, write_in
from krun_git import (
    commits_only_here,
    git,
    match_worktree,
    moved_to,
    refs,
    scan_nested,
    submodule_files,
    worktrees,
)
from krun_plan import Plan
from krun_record import BadMove, Run, move, plan_item, set_item

#: So many Codex workers run at once (L10).
CODEX_SLOTS = 3
#: An ``unconfirmed`` stop check is repeated so often, with so many seconds in between.
STOP_REPEATS, STOP_PAUSE = 2, 2.0
#: While one of these judges, nothing is merged (L14, L18).
JUDGES = ("evaluator", "red-team")
#: Ignored files that nobody knows are saved in the record up to this size in all. More of them keeps the worktree.
SAVED_AT_MOST = 10_000_000

#: A task that owns one of these runs alone (L8).
_PACKAGE_FILES = frozenset({
    "package.json", "package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "yarn.lock", "bun.lock", "bun.lockb",
    "uv.lock", "poetry.lock", "pdm.lock", "pipfile.lock",
})
#: What Kata itself writes in a worktree. It is saved to the record before the worktree goes.
_OWN_FOLDER, _OWN_GRAPH = ".kata", "kata.graph.json"
#: Parts of ``.kata`` that are copies or caches and are not saved (L23).
_NOT_SAVED = frozenset({"uv-cache", "copies"})

_COMMIT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


@dataclass(frozen=True)
class Removal:
    """What came of removing one worktree.

    ``removed`` is true only when both the folder and Git's record of it are gone. ``why`` is one text for the
    operator: with ``removed`` false every reason that was found, otherwise what allowed it. ``size`` is the
    folder's size in bytes before the call, 0 when it was gone. ``undeclared`` names the ``dist``, ``build``,
    ``coverage`` and ``.next`` folders that went with it although no plan declared them; closeout lists them (L20).
    ``saved`` names the ignored files that nobody knew and that lie in ``<run>/diffs/worktree-<item id>/`` now.
    """

    removed: bool
    why: str
    size: int
    undeclared: tuple[str, ...] = ()
    saved: tuple[str, ...] = ()


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #


def _names(listing: str) -> list[str]:
    return [name for name in listing.split("\0") if name]


def _tree(repo: Path, commit: str) -> dict[str, str]:
    """Every path of a commit with its mode. Mode ``160000`` is a submodule."""
    if not isinstance(commit, str) or not _COMMIT.fullmatch(commit):
        raise Refusal("bad-commit", f"{commit!r} is not a full commit id", (str(commit),))
    found = {}
    for line in _names(git(repo, "ls-tree", "-r", "-z", "--full-tree", commit).out):
        facts, _, path = line.partition("\t")
        found[path] = facts.split(" ")[0]
    return found


def _submodules(tree: Mapping[str, str]) -> list[str]:
    return [path for path, mode in tree.items() if mode == "160000"]


def _tip(repo: Path, branch: str) -> str | None:
    return refs(repo).get(f"refs/heads/{branch}")


def _is_ancestor(repo: Path, old: str, new: str) -> bool:
    """True only when Git says so. A commit that it does not know contains nothing."""
    return git(repo, "merge-base", "--is-ancestor", old, new, check=False).exit == 0


def _integration(run: Run) -> tuple[Path, str]:
    """The integration worktree and its recorded commit. Refused when the branch is not at that commit."""
    known = run.record["integration"]
    if not known["path"]:
        raise Refusal("no-integration", "this run has no integration worktree")
    tip = _tip(run.repo, known["branch"])
    if tip != known["commit"]:
        raise Refusal("integration-moved", f"{known['branch']} is at {tip}, but the record says {known['commit']}",
                      (str(tip), str(known["commit"])))
    return Path(known["path"]), known["commit"]


def _plans(run: Run) -> list[Plan]:
    """The plan of every sprint of the run, the current one last. A run without sprints has one."""
    known = run.record["plan"]
    if not known["commit"]:
        raise Refusal("plan-not-committed", "the frozen plan is not committed yet. Make the freeze commit first")
    return krun_plan.load_all(run.repo, [*run.record["earlierPlans"], known], codex_builds=run.record["codexBuilds"])


def _plan(run: Run) -> Plan:
    """The current plan, with the tasks of earlier sprints. Its path, commit and hash are the current plan's alone."""
    *earlier, current = _plans(run)
    return krun_plan.join(earlier, current) if earlier else current


def _entry(run: Run, task: str) -> dict:
    return run.record["tasks"].get(task) or {"state": "not-started", "attempts": []}


def _overlap(one: str, other: str) -> bool:
    """True when two paths are the same or one is a folder above the other. Letter case does not count."""
    first, second = (tuple(path.strip("/").casefold().split("/")) for path in (one, other))
    shorter = min(len(first), len(second))
    return first[:shorter] == second[:shorter]


def _is_real_folder(path: Path) -> bool:
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode) and not path.is_junction()
    except OSError:
        return False


def _files_below(top: Path, rel: str, skip: Iterable[str] = ()) -> Iterator[str]:
    """Every entry below ``top/rel`` that is not a folder, relative to ``top``. A link is given, never followed.

    ``skip`` names folders, or links in their place, that are left out. A plain file with such a name is given.
    """
    for entry in sorted(os.scandir(top / rel), key=lambda entry: entry.name):
        name = f"{rel}/{entry.name}"
        if entry.name in skip and not entry.is_file(follow_symlinks=False):
            continue
        if _is_real_folder(Path(entry.path)):
            yield from _files_below(top, name)
        else:
            yield name


_size = krun_disk.size


# --------------------------------------------------------------------------- #
# Making a worktree (L10, L28)
# --------------------------------------------------------------------------- #


def _taken(run: Run, path: Path, branch: str | None) -> str | None:
    """The name that is already in use, or None."""
    if branch is not None and _tip(run.repo, branch) is not None:
        return branch
    return str(path) if os.path.lexists(path) or str(path) in worktrees(run.repo) else None


def _make_worktree(run: Run, path: Path, commit: str, why: str, branch: str | None = None) -> None:
    """Make one worktree of ``commit`` with package links, on a new branch or on none, and record it.

    The branch comes last, because Kata deletes no branch: an error before that leaves nothing behind, so the
    same name can be used again.
    """
    if taken := _taken(run, path, branch):
        raise Refusal("name-exists", f"{taken} already exists", (taken,))
    if os.path.realpath(path) != str(path):
        raise Refusal("link-in-path", f"the path of the new worktree contains a link: {path}", (str(path),))
    tree = _tree(run.repo, commit)
    branch_item = plan_item(run, "branch", branch, why) if branch else None
    item = plan_item(run, "worktree", str(path), why)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        git(run.repo, "worktree", "add", "--detach", str(path), commit)
        if run.deps.os_name == "nt":
            _open_cache(path)
        if any(PurePosixPath(name).name == "package.json" for name in tree):
            _link_packages(run, path)
        scan_nested(path, _submodules(tree))
        if branch:
            git(run.repo, "switch", "-q", "-c", branch, worktree=path)
    except Exception:
        _undo(run, path, item, branch, branch_item)
        raise
    set_item(run, item, "created")
    if branch_item is not None:
        set_item(run, branch_item, "created")


def _open_cache(path: Path) -> None:
    """Make pytest's cache folder before pytest does (AM-99).

    On Windows pytest makes one that belongs to its own user alone. In the sandbox that is another user, and Kata could
    then neither look into the folder nor delete it. pytest uses a folder that is already there.
    """
    if not os.path.lexists(path / ".pytest_cache"):
        write_in(path, ".pytest_cache/.gitignore", b"*\n")


def _undo(run: Run, path: Path, item: int, branch: str | None, branch_item: int | None) -> None:
    """Take back a worktree that this very call could not finish. No worker has seen it.

    A folder that Git does not list was made by someone else in the meantime, and stays.
    """
    why = "it could not be finished"
    if str(path) in worktrees(run.repo):
        set_item(run, item, "created", why)
        _delete_worktree(run, _item(run, item))
    else:
        set_item(run, item, "removed", why)
    if branch_item is not None:
        set_item(run, branch_item, "removed" if _tip(run.repo, branch) is None else "created", why)


def _item(run: Run, number: int) -> dict:
    return next(item for item in run.record["items"] if item["id"] == number)


def _recorded(run: Run, item: Mapping) -> dict | None:
    """The record's own entry for ``item``, which may be an older copy. None when the record does not name it."""
    same = ("id", "type", "name")
    return next((known for known in run.record["items"] if all(known[key] == item[key] for key in same)), None)


def _link_packages(run: Run, path: Path) -> None:
    """Link the installed packages into a worktree: those of the run's own set, otherwise those of ``<main>``."""
    item = plan_item(run, "links", str(path), "package links")
    try:
        links = package_links.link_tree(run.record["packages"]["set"] or run.repo, path)
    except package_links.LinkError as error:  # it has made nothing, or taken it back
        set_item(run, item, "removed", "they could not be made")
        raise Refusal("packages-not-linked", str(error), error.items) from error
    if links:
        run.record["packages"]["links"][str(path)] = links
        set_item(run, item, "created")
    else:
        set_item(run, item, "removed", "there was nothing to link")


def _unlink_packages(run: Run, path: Path) -> None:
    """Take the package links away one by one. Their targets are not touched.

    A recorded name that now holds something else stays here. What follows decides about it: it lies in a
    ``node_modules`` folder, which is rebuildable when Git ignores it, and otherwise Git refuses the removal.
    """
    items = [item["id"] for item in run.record["items"]
             if item["type"] == "links" and item["name"] == str(path) and item["state"] != "removed"]
    for number in items:
        if _item(run, number)["state"] == "planned":  # a crash while they were made
            set_item(run, number, "created")
        set_item(run, number, "removing")
    links = run.record["packages"]["links"].get(str(path))
    if links and os.path.lexists(path):
        try:
            package_links.unlink_tree(path, links)
        except package_links.LinkError:
            pass
    run.record["packages"]["links"].pop(str(path), None)
    for number in items:
        set_item(run, number, "removed")


def create_integration(run: Run, *, worktree_root: str | os.PathLike[str] | None = None) -> Path:
    """Make the integration branch at the run's starting commit, and its worktree. Returns the worktree's path.

    ``worktree_root`` is the folder for all worktrees of this run, with its links resolved. Without it, it is
    ``<main>/.kata/worktrees/<run-id>``. Task worktrees are made beside this one.
    """
    root = Path(worktree_root) if worktree_root else run.repo / ".kata" / "worktrees" / run.dir.name
    if not root.is_absolute():
        raise Refusal("bad-path", f"the folder for worktrees must be an absolute path: {root}", (str(root),))
    known, commit, path = run.record["integration"], run.record["start"]["commit"], root / "integration"
    before, items = dict(known), len(run.record["items"])
    known.update(path=str(path), commit=commit, check="none", checkResult=None)
    try:
        make_room(run, root, commit, copies=0)
        _make_worktree(run, path, commit, "integration", known["branch"])
    except Exception:
        run.record["integration"] = before
        if len(run.record["items"]) > items:  # the new values were saved with them
            run.save()
        raise
    return path


# --------------------------------------------------------------------------- #
# Throwaway worktrees (L19)
# --------------------------------------------------------------------------- #


def is_throwaway(run: Run, item: Mapping) -> bool:
    """True for a worktree at ``<install-root>/checks/<repo-key>/<run-id>/<n>`` of this run."""
    path = Path(item["name"])
    try:
        folder = krun_env.outside_folder(run.repo, run.dir.name, "checks", run.deps)
    except Refusal:
        return False
    return item["type"] == "worktree" and path.parent == folder and path.name.isdecimal()


def leftover_throwaway(run: Run) -> dict | None:
    """The item of a throwaway worktree that is not gone, or None. Right after a check it is None."""
    return next((item for item in run.record["items"] if item["state"] != "removed" and is_throwaway(run, item)), None)


@contextmanager
def throwaway(run: Run, name: str, commit: str, *, copies: int = 0) -> Iterator[Path]:
    """A new worktree of ``commit`` outside the project, on no branch, with package links. For one check.

    ``name`` says in the record what it is for, and ``copies`` how many mutation copies will be made in it. Refused with ``disk-low`` when the
    drive has no room (``make_room``), and with ``throwaway-exists`` while another one of this run is
    recorded, in whatever state; ``sweep`` and ``resume`` remove a leftover. One that could only not be deleted yet is
    deleted here first.

    At the end it is removed with everything in it, whatever happened in the block, so read results before. The
    block's own exception is never replaced. If something cannot be deleted, nothing is raised: the item stays
    ``removing`` with the reason, ``leftover_throwaway`` gives it, and the next call here is refused.
    Making and removing it save the record, with whatever the caller has changed in it by then.
    """
    if (left := leftover_throwaway(run)) and left["state"] == "removing":
        remove_throwaway(run, left)
        left = leftover_throwaway(run)
    if left:
        raise Refusal("throwaway-exists", f"an earlier check left {left['name']} behind. Use sweep to remove it", (left["name"],))
    folder = krun_env.outside_folder(run.repo, run.dir.name, "checks", run.deps)
    used = [int(Path(item["name"]).name) for item in run.record["items"] if is_throwaway(run, item)]
    path = folder / str(max(used, default=0) + 1)
    make_room(run, folder, commit, copies=copies)
    _make_worktree(run, path, commit, f"throwaway: {name}")
    item = next(item for item in reversed(run.record["items"]) if item["type"] == "worktree" and item["name"] == str(path))
    try:
        yield path
    except BaseException:
        with suppress(Exception):
            remove_throwaway(run, item)
        raise
    remove_throwaway(run, item)


def remove_throwaway(run: Run, item: Mapping) -> Removal:
    """Remove a throwaway worktree and everything in it, in whatever state a crash left it.

    ``item`` is its entry in ``record["items"]``. It holds nobody's work, so changed, new and ignored files, a
    nested repository and unreadable folders do not keep it. No link in it is followed and package links lose no
    target. Anything that is not a throwaway worktree of this run is kept. Never raises for a file that cannot be
    deleted: ``removed`` is then false, the item stays ``removing``, and another call goes on from there.
    """
    known = _recorded(run, item)
    if known is None or not is_throwaway(run, known):
        return Removal(False, f"{item['name']} is not a recorded throwaway worktree of this run", 0)
    item, path = known, Path(known["name"])
    if item["state"] == "removed":
        return Removal(True, "it was removed before", 0)
    if item["state"] == "planned":
        if not os.path.lexists(path) and str(path) not in worktrees(run.repo):
            set_item(run, item["id"], "removed", "it was never made")
            return Removal(True, "it was never made", 0)
        set_item(run, item["id"], "created")
    return _delete_worktree(run, item)


def _delete_worktree(run: Run, item: Mapping) -> Removal:
    """Delete a worktree that holds nobody's work, then Git's record of it. The folder goes first, so nothing is forced."""
    path = Path(item["name"])
    size = _size(path)
    set_item(run, item["id"], "removing")
    _unlink_packages(run, path)
    left = _delete_all(path.parent, path.name) if os.path.lexists(path) else []
    if left:
        return _still_there(run, item, f"still in use: {left[0]} could not be deleted", size)
    if str(path) in worktrees(run.repo) and git(run.repo, "worktree", "remove", str(path), check=False).exit != 0:
        git(run.repo, "worktree", "unlock", str(path), check=False)  # Git locks a worktree while it makes it
        done = git(run.repo, "worktree", "remove", str(path), check=False)
        if done.exit != 0:
            return _still_there(run, item, _reason(done), size)
    why = "a throwaway worktree holds nobody's work"
    note_size(run, size)
    set_item(run, item["id"], "removed")
    return Removal(True, why, size)


def _still_there(run: Run, item: Mapping, why: str, size: int) -> Removal:
    set_item(run, item["id"], "removing", why)
    return Removal(False, why, size)


def _reason(done: krun_env.Completed) -> str:
    """Git's own reason, without other output."""
    lines = [line.split(": ", 1)[1] for line in done.err.splitlines() if line.startswith(("fatal: ", "error: "))]
    return f"Git refused: {'; '.join(lines[:3]) or f'exit code {done.exit}'}"


def _delete_all(root: Path, rel: str, os_name: str = os.name) -> list[str]:
    """Delete ``root/rel`` with everything in it, following no link. Returns what could not be deleted.

    On Windows a program that looks at a file keeps it for a moment, so there it is tried again for about two seconds (AM-98).
    """
    if os_name == os.name and _is_real_folder(root / rel):
        krun_disk.delete_quickly(root / rel)  # each file by itself takes four times as long; that is for what stays
        if not os.path.lexists(root / rel):
            return []
    left = _delete_once(root, rel, os_name)
    for wait in WAITS if os_name == "nt" else ():
        if not left:
            break
        time.sleep(wait)
        left = _delete_once(root, rel, os_name)
    return left


def _delete_once(root: Path, rel: str, os_name: str) -> list[str]:
    path, left = root / rel, []
    try:
        info = os.lstat(path)
        if os_name == "nt" and stat.S_ISREG(info.st_mode) and not info.st_mode & stat.S_IWUSR:
            os.chmod(path, 0o600)  # Windows deletes no read-only file, and Git's own objects are read-only
        if _is_real_folder(path):
            if os.lstat(path).st_mode & 0o700 != 0o700:  # a test may have closed one of its folders
                os.chmod(path, 0o700)
            for name in sorted(os.listdir(path)):
                left += _delete_once(root, f"{rel}/{name}", os_name)
        if not left:
            remove_in(root, rel)
    except (OSError, Refusal):
        left.append(rel)
    return left


# --------------------------------------------------------------------------- #
# Removing a worktree that can hold work (L19, L20)
# --------------------------------------------------------------------------- #


def remove(run: Run, item: Mapping, *, measure_kept: bool = True) -> Removal:
    """Remove one worktree of the run if every condition of L19 holds. Otherwise keep it and say why.

    ``item`` is its entry in ``record["items"]``, of type ``worktree`` (a throwaway one goes to
    ``remove_throwaway``). A task's worktree goes only when its attempt was merged, its branch is where the record
    says, the integration branch contains it, an integration check passed after the merge, nothing in it is
    changed, untracked, hidden or in a submodule folder, little is unknown among the ignored files, and no program
    uses it. The integration worktree goes when it is at its recorded commit and the same holds for its files.

    A kept worktree is untouched and its item keeps its state, so the caller decides whether to mark it ``kept``.
    Kata's own files go to ``<run>/diffs/worktree-<item id>/`` first. When the deletion fails partway the item
    stays ``removing``, and another call goes on while Git still knows the worktree. When Git has
    already dropped its record, only ``sweep`` can finish the folder. A folder that is gone only loses Git's record.
    """
    if item["type"] != "worktree":
        raise ValueError(f"not a worktree: {item['type']} {item['name']}")
    if is_throwaway(run, item):
        return remove_throwaway(run, item)
    known = _recorded(run, item)
    if known is None:
        return Removal(False, "the record does not name it", 0)
    item, path = known, Path(known["name"])
    if item["state"] == "removed":
        return Removal(True, "it was removed before", 0)
    size = 0
    try:
        krun_disk.take_back(path)
        if measure_kept:
            size = _size(path)
        if item["state"] == "planned":
            return Removal(False, "the record does not say that it was made. Use resume", size)
        known = str(path) in worktrees(run.repo)
        if not known and not os.path.lexists(path):
            _finish(run, item)
            return Removal(True, "it was already gone", 0)
        if not known and item["state"] == "removing":
            return Removal(False, "still in use: an earlier removal deleted only a part of it", size)
        reasons, undeclared, unknown = _reasons_to_keep(run, item, path)
        if reasons:
            return Removal(False, "; ".join(reasons), size)
        saved: tuple[str, ...] = ()
        size = size or _size(path)
        if os.path.lexists(path):
            _save_own_files(run, item, path)
            saved = _save_unknown(run, item, path, unknown)
    except (Refusal, OSError) as error:  # what cannot be looked at is kept
        return Removal(False, error.message if isinstance(error, Refusal) else str(error), size)
    if held := krun_disk.why_held(path, run.deps.os_name):
        return Removal(False, held, size)
    set_item(run, item["id"], "removing")
    _unlink_packages(run, path)
    if left := _remove_own_files(run, item, path):
        return _still_there(run, item, f"still in use: {left}", size)
    owner = _attempt_at(run, path)
    if changed := _written_since(run, item, owner[0] if owner else None, path, saved):
        return _still_there(run, item, f"still in use: {changed}", size)
    done = git(run.repo, "worktree", "remove", str(path), check=False)
    if os.path.lexists(path) or str(path) in worktrees(run.repo):
        return _still_there(run, item, f"still in use. {_reason(done)}", size)
    _finish(run, item)
    why = "it is clean and at its recorded commit" if owner is None else (
        "its work is merged and checked" if owner[1]["mergedAs"] else "it held no work, and a later attempt is merged and checked")
    note_size(run, size)
    return Removal(True, why, size, undeclared, saved)


def _finish(run: Run, item: Mapping) -> None:
    if item["state"] != "removing":
        set_item(run, item["id"], "removing")
    _unlink_packages(run, Path(item["name"]))
    set_item(run, item["id"], "removed")


def _attempt_at(run: Run, path: Path) -> tuple[str, dict] | None:
    """The task and attempt whose worktree this is."""
    return next(((task, attempt) for task, entry in run.record["tasks"].items() for attempt in entry["attempts"]
                 if attempt["path"] == str(path)), None)


def _head(run: Run, path: Path) -> str:
    """The recorded commit of a worktree that belongs to a task or to the integration branch."""
    owner = _attempt_at(run, path)
    return owner[1]["tip"] or owner[1]["base"] if owner else run.record["integration"]["commit"]


def _reasons_to_keep(run: Run, item: Mapping, path: Path) -> tuple[list[str], tuple[str, ...], list[str]]:
    """Every reason that speaks against removing a worktree, the build output that no plan declared, and the ignored files nobody knows."""
    owner = _attempt_at(run, path)
    if owner:
        task, attempt = owner
        branch, reasons = attempt["branch"], _unmerged(run, attempt)
    elif str(path) == run.record["integration"]["path"]:
        task, branch = None, run.record["integration"]["branch"]
        tip = _tip(run.repo, branch)
        reasons = [] if tip == run.record["integration"]["commit"] else [f"{branch} is not at its recorded commit"]
    else:
        return ["the record names no task for it"], (), []
    entry = next((run.common / "worktrees" / name for name, place in krun_env.worktree_entries(run.common).items() if place == path), None)
    if entry and not os.path.lexists(path) and (moved := moved_to(path, entry)):
        reasons.append(f"its folder seems to have another name now: {moved}. To use it there: git worktree repair")
    if reasons or not os.path.lexists(path):
        return reasons, (), []
    tree = _tree(run.repo, _head(run, path))
    if item["state"] == "removing":
        _complete(run, path)
    match_worktree(run.repo, path, branch)
    scan_nested(path, _submodules(tree))
    links = _right_links(run, path)
    changed = [name for code, name in _status(run.repo, path) if name not in links and not (code == "??" and _is_own(name))]
    if changed:
        reasons.append(f"uncommitted or untracked files: {_listed(changed)}")
    if hidden := _hidden(run.repo, path):
        reasons.append(f"Git was told not to look at: {_listed(hidden)}")
    if inside := submodule_files(path, _submodules(tree)):
        reasons.append(f"files in a submodule folder: {_listed(inside)}")
    if entry and (lost := commits_only_here(run.repo, entry)):
        reasons.append(f"commits that no branch has, only its own history (git reflog): {_listed(lost)}")
    unknown, undeclared = _ignored(run, task, path)
    if unknown and (too_much := _too_much(run, path, unknown)):
        reasons.append(f"ignored files that may be the only copy, {too_much}: {_listed(unknown)}")
    if not reasons and krun_process.can_inspect():
        since = run.record["sessions"][0]["from"] if run.record["sessions"] else None
        users = krun_process.find_users(path, krun_process.read_launched(path), since=since)
        reasons += [f"in use by {user.command or 'a program'} ({user.pid}): {user.why}" for user in users]
    return reasons, undeclared, unknown


def _listed(names: list[str]) -> str:
    return ", ".join(names[:20]) + (f" and {len(names) - 20} more" if len(names) > 20 else "")


def _unmerged(run: Run, attempt: Mapping) -> list[str]:
    """Why an attempt does not count as merged and checked. Git's own list of merged branches is not used."""
    if not attempt["mergedAs"]:
        return [] if _replaced(run, attempt) else ["its work is not merged"]
    known = refs(run.repo)
    tip, top = known.get(f"refs/heads/{attempt['branch']}"), known.get(f"refs/heads/{run.record['integration']['branch']}")
    if tip is None or tip != attempt["tip"]:
        return [f"{attempt['branch']} is at {tip}, but the record says {attempt['tip']}"]
    if top is None or not all(_is_ancestor(run.repo, commit, top) for commit in (tip, attempt["mergedAs"])):
        return ["the integration branch does not contain its work"]
    return [] if _checked(run, attempt) else ["no integration check has passed since its merge"]


def _replaced(run: Run, attempt: Mapping) -> bool:
    """True for a stopped attempt without a commit of its own, when a later attempt of its task is merged and checked."""
    if attempt["tip"] or attempt["stop"] not in krun_record.SETTLED:
        return False
    if refs(run.repo).get(f"refs/heads/{attempt['branch']}") != attempt["base"]:
        return False
    later = next((entry["attempts"][index + 1:] for entry in run.record["tasks"].values()
                  for index, known in enumerate(entry["attempts"]) if known["path"] == attempt["path"]), [])
    return any(known["mergedAs"] and not _unmerged(run, known) for known in later)


def _checked(run: Run, attempt: Mapping) -> bool:
    """True when an integration check passed for a commit that contains the attempt's merge."""
    passed = {result["commit"] for result in krun_record.results(run)
              if result.get("level") == "integration" and result.get("verdict") == "PASS" and not result.get("partial")
              and result.get("commit")}
    return bool(attempt["mergedAs"]) and any(_is_ancestor(run.repo, attempt["mergedAs"], commit) for commit in passed)


def _complete(run: Run, path: Path) -> None:
    """Put back the tracked files that a stopped removal had already deleted, so that it can start over.

    Only what is missing is written; ``checkout-index`` without its option to overwrite keeps every file there.
    """
    if not os.path.lexists(path / ".git"):
        common = run.common / "worktrees"
        entry = next(name for name, place in krun_env.worktree_entries(run.common).items() if place == path)
        write_in(path, ".git", f"gitdir: {common / entry}\n".encode("utf-8", "surrogateescape"), new=True)
    git(run.repo, "checkout-index", "-q", "--all", worktree=path, check=False)


def _status(repo: Path, path: Path) -> list[tuple[str, str]]:
    listing = git(repo, "status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all", worktree=path).out
    return [(line[:2], line[3:]) for line in _names(listing)]


def _is_own(name: str) -> bool:
    """A file of Kata in a worktree. Where Git does not ignore ``.kata``, it names each of them as untracked (AM-108)."""
    return name == _OWN_GRAPH or name.startswith(f"{_OWN_FOLDER}/")


def _hidden(repo: Path, path: Path) -> list[str]:
    """Files whose changes ``git status`` does not show, because the index says not to look."""
    marked = (line.partition(" ") for line in _names(git(repo, "ls-files", "-v", "-z", worktree=path).out))
    return [name for tag, _, name in marked if tag != "H" and os.path.lexists(path / name)]


def _right_links(run: Run, path: Path) -> set[str]:
    """Kata's own package links in a worktree that still lead where the record says."""
    links = run.record["packages"]["links"].get(str(path)) or {}
    return {name for name, target in links.items() if _leads_to(path / name, target)}


def _leads_to(link: Path, target: str) -> bool:
    return (link.is_symlink() or link.is_junction()) and os.path.realpath(link) == os.path.realpath(target)


def _ignored(run: Run, task: str | None, path: Path) -> tuple[list[str], tuple[str, ...]]:
    """The ignored files that keep a worktree, and the build output that would go without being declared (L20)."""
    listing = git(run.repo, "ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "-z", worktree=path).out
    ignored = _names(listing)
    # Git also names a folder that holds only ignored files, together with each of them. Those are judged one by one.
    above = {f"{parent}/" for name in ignored for parent in PurePosixPath(name).parents}
    single = [name for name in ignored if name not in above]
    extra = krun_record.config(run).get("rebuildable", [])
    plan = _plan(run) if run.record["plan"]["commit"] else None
    owned = plan.ownership.get(task, []) if plan else []
    outputs = plan.build_outputs.get(task, []) if plan else []
    everywhere = [output for entries in plan.build_outputs.values() for output in entries] if plan else []
    known_task = task is None or (plan is not None and task in plan.tasks)
    links = _right_links(run, path)
    unknown, undeclared = [], []
    for name in single:
        if name.split("/")[0] == _OWN_FOLDER or name == _OWN_GRAPH or name in links:
            continue
        # Without its plan entry nobody knows what a task owned, so everything counts as owned and undeclared.
        inside = not known_task or any(_overlap(name, entry) for entry in owned)
        if not krun_env.is_rebuildable(name, path, ignored=ignored, declared=outputs if inside else None, extra=extra):
            made = krun_env.made_in(path, name.rstrip("/")) if name.endswith("/") else None
            unknown += [f"{name}{other}" for other in made[1]] if made else [name]  # what a person put into a build folder keeps only itself
        elif (folder := _build_folder(name)) and not any(_overlap(folder, output) for output in everywhere):
            undeclared.append(folder)
    return unknown, tuple(dict.fromkeys(undeclared))


def _build_folder(name: str) -> str | None:
    """The ``dist``, ``build``, ``coverage`` or ``.next`` folder that ``name`` is or lies in, outside installed packages."""
    parts = PurePosixPath(name).parts
    for count, part in enumerate(parts, start=1):
        if part in krun_env.REBUILDABLE_DIRS:
            return None
        if part in krun_env.REBUILDABLE_IF_IGNORED:
            return "/".join(parts[:count])
    return None


def _unknown_files(path: Path, unknown: Iterable[str]) -> list[str]:
    """Every file of the ignored entries that nobody knows. A link or a nested folder that cannot be read is refused by the caller's reads."""
    return [name for entry in unknown for name in (_files_below(path, entry.rstrip("/")) if _is_real_folder(path / entry.rstrip("/")) else [entry])]


def _too_much(run: Run, path: Path, unknown: list[str]) -> str:
    """Why these files are not simply saved in the record, or ""."""
    files = _unknown_files(path, unknown)
    if links := [name for name in files if not stat.S_ISREG(os.lstat(path / name).st_mode)]:
        return f"among them {_listed(links)}, which is no plain file"
    total = sum(os.lstat(path / name).st_size for name in files if not _is_in_main(run, path, name))
    return f"more than {disk_space.shown(SAVED_AT_MOST)}" if total > SAVED_AT_MOST else ""


def _is_in_main(run: Run, path: Path, name: str) -> bool:
    """True when ``<main>`` has the same file, so nothing is lost with this one."""
    try:
        return os.lstat(path / name).st_size == os.lstat(run.repo / name).st_size and read_in(path, name) == read_in(run.repo, name)
    except (OSError, Refusal):
        return False


def _save_unknown(run: Run, item: Mapping, path: Path, unknown: list[str]) -> tuple[str, ...]:
    """Copy ignored files that nobody knows to the record, so that one stray log does not keep a whole worktree (bounded-disk B2)."""
    saved = [name for name in _unknown_files(path, unknown) if not _is_in_main(run, path, name)]
    for name in saved:
        write_in(run.dir, f"diffs/worktree-{item['id']}/{name}", read_in(path, name))
    return tuple(saved)


def _written_since(run: Run, item: Mapping, task: str | None, path: Path, saved: tuple[str, ...]) -> str:
    """Why an ignored file is not as it was saved, or "". Git does not refuse a removal because of one."""
    if not os.path.lexists(path):
        return ""
    try:
        for name in _unknown_files(path, _ignored(run, task, path)[0]):
            if not _is_in_main(run, path, name) and (name not in saved or read_in(run.dir, f"diffs/worktree-{item['id']}/{name}") != read_in(path, name)):
                return f"{name} was written while the worktree was being removed"
    except (Refusal, OSError) as error:
        return error.message if isinstance(error, Refusal) else str(error)
    return ""


def _save_own_files(run: Run, item: Mapping, path: Path) -> None:
    """Copy Kata's own files from a worktree to the record. A link among them is refused, never followed."""
    names = []
    if os.path.lexists(path / _OWN_FOLDER):
        if not _is_real_folder(path / _OWN_FOLDER):
            raise Refusal("link-in-path", f"{_OWN_FOLDER} in this worktree is not a folder", (_OWN_FOLDER,))
        names += _files_below(path, _OWN_FOLDER, _NOT_SAVED)
    if os.path.lexists(path / _OWN_GRAPH):
        names.append(_OWN_GRAPH)
    for name in names:
        write_in(run.dir, f"diffs/worktree-{item['id']}/{name}", read_in(path, name))


def _remove_own_files(run: Run, item: Mapping, path: Path) -> str:
    """Remove the files of Kata that Git calls untracked, because it would refuse the removal for them (AM-108). Returns why one stays.

    Only a file that lies in the record as it is now goes, or one in the two folders that Kata can make again.
    """
    try:
        own = [name for code, name in _status(run.repo, path) if code == "??" and _is_own(name)] if os.path.lexists(path) else []
        for name in own:
            parts = PurePosixPath(name).parts
            if len(parts) < 2 or parts[1] not in _NOT_SAVED or (len(parts) == 2 and not (path / name).is_symlink()):
                try:
                    now = read_in(path, name)
                except FileNotFoundError:
                    continue
                kept = run.dir / "diffs" / f"worktree-{item['id']}" / name
                if not os.path.lexists(kept) or read_in(run.dir, f"diffs/worktree-{item['id']}/{name}") != now:
                    return f"{name} was written while the worktree was being removed"
            if left := _delete_all(path, name):
                return f"{_listed(left)} cannot be deleted"
    except (Refusal, OSError) as error:
        return error.message if isinstance(error, Refusal) else str(error)
    return ""


def remove_finished(run: Run) -> dict:
    """Remove the worktree of each attempt that is merged and checked, or empty and replaced by a merged one (bounded-disk B2).

    Every request that can finish a task or needs room calls it. ``removed`` and ``kept`` are lists of ``{path, why}``; a removed
    one also has ``size``, ``undeclared`` and ``saved``. Nothing is raised, because the request has done its own work by then.
    """
    import krun_sweep  # here, because it needs this module

    removed, kept = [], []
    for item in list(run.record["items"]):
        owner = _attempt_at(run, Path(item["name"])) if item["type"] == "worktree" else None
        if owner is None or item["state"] in ("planned", "removed"):
            continue
        try:
            if not (_checked(run, owner[1]) or _replaced(run, owner[1])):
                continue
            outcome = krun_sweep.finish(run, item) if krun_sweep.is_half_removed(item, worktrees(run.repo)) else remove(run, item, measure_kept=False)
        except (Refusal, OSError) as error:
            outcome = Removal(False, error.message if isinstance(error, Refusal) else str(error), 0)
        facts = {"path": item["name"], "why": outcome.why}
        if outcome.removed:
            removed.append({**facts, "size": outcome.size, "undeclared": list(outcome.undeclared), "saved": list(outcome.saved)})
        else:
            kept.append(facts)
    return {"removed": removed, "kept": kept}


# --------------------------------------------------------------------------- #
# Room on the drive (bounded-disk B5, B6)
# --------------------------------------------------------------------------- #

_EXPECTED = "expected-size.json"


#: With this much free space a request does not measure anything first.
_PLENTY = 250 * disk_space.GB


def note_size(run: Run, size: int) -> None:
    """Remember the largest worktree of this run. The next one can become as large."""
    if size > _noted(run):
        with suppress(OSError):
            write_in(run.dir, _EXPECTED, json.dumps({"bytes": size}).encode())


def _noted(run: Run) -> int:
    try:
        size = json.loads(read_in(run.dir, _EXPECTED))["bytes"]
    except (OSError, ValueError, KeyError, TypeError):
        return 0
    return size if type(size) is int else 0


def expected_size(run: Run, commit: str) -> int:
    """How large a worktree of this run becomes: as the largest removed so far, or as the source and the build output in ``<main>``.

    Only a measured size is remembered, so the estimate follows what the operator deletes.
    """
    if known := _noted(run):
        return known
    listing = _names(git(run.repo, "ls-tree", "-r", "-l", "-z", "--full-tree", commit).out)
    source = sum(int(size) for size in (line.partition("\t")[0].split()[3] for line in listing) if size.isdigit())
    built = sum(_size(run.repo / name) for name in krun_disk.build_output(run.repo, run.repo))
    return source + built


def make_room(run: Run, place: Path, commit: str, *, copies: int = 1) -> dict:
    """Refuse with ``disk-low`` when the drive has no room for one more worktree with ``copies`` mutation copies.

    What the running tasks will still build counts too, because they are admitted before anything is built. Before it refuses, Kata removes finished
    worktrees and shrinks those of stopped workers. Returns what ``remove_finished`` returned.
    """
    done: dict = {"removed": [], "kept": []}
    named = krun_record.config(run).get("min_free_gb")
    if named == 0 or disk_space.usage(place)[0] > max(_PLENTY, 10 * _noted(run)):  # measuring takes time, so only when it can matter
        return done
    running = [Path(entry["attempts"][-1]["path"]) for entry in run.record["tasks"].values() if entry["state"] == "running" and entry["attempts"]]
    sizes = {path: _size(path) for path in running}
    size = max(expected_size(run, commit), *sizes.values(), 0)
    coming = sum(max(0, 2 * size - now) for path, now in sizes.items() if disk_space.same_drive(path, place))

    def short() -> int:
        return disk_space.missing(place, (1 + copies) * size + coming, named, size)

    if not short():
        return done
    done = remove_finished(run)
    freed = _shrink_stopped(run)
    missing = short()
    if not missing:
        return done
    free, _ = disk_space.usage(place)
    waits = f"It can go on when one of the running tasks ends ({len(running)} now)." if running else "No task is running that could make room."
    raise Refusal("disk-low", f"the drive of {place} has {disk_space.shown(free)} free, and {disk_space.shown(missing)} more are needed for the next worktree, what the running "
                  f"tasks will still build, and a reserve. Kata has already removed {len(done['removed'])} finished worktrees and {disk_space.shown(freed)} of old build output. {waits} "
                  "krun reclaim shows what old worktrees of this repository take. min_free_gb in kata.config changes the reserve (0 turns this check off); in an open run it "
                  "counts after krun choice --kind accept-inputs", (disk_space.shown(free), disk_space.shown(missing)))


def shrink(run: Run, attempt: Mapping) -> krun_disk.Shrunk:
    """Delete the build output of an attempt that stays. Refused quietly on a wrong branch, for a nested repository or an unreadable folder."""
    path = Path(attempt["path"])
    try:
        match_worktree(run.repo, path, attempt["branch"])
        links = _right_links(run, path)
        changed = [name for code, name in _status(run.repo, path) if name not in links and not (code == "??" and _is_own(name))]
        if changed := changed + _hidden(run.repo, path) + submodule_files(path, _submodules(_tree(run.repo, _head(run, path)))):
            return krun_disk.Shrunk(why=f"it has uncommitted or untracked files: {_listed(changed)}")  # nothing in it is touched
    except (Refusal, OSError) as error:
        return krun_disk.Shrunk(why=getattr(error, "message", "") or str(error))
    since = run.record["sessions"][0]["from"] if run.record["sessions"] else None
    return krun_disk.shrink(run.repo, path, token=run.deps.token, since=since)


def is_at_rest(run: Run, attempt: Mapping) -> bool:
    """True when nobody works in the worktree of an attempt any more: it is merged, or its worker's stop is settled."""
    state = next((entry["state"] for entry in run.record["tasks"].values() if entry["attempts"] and entry["attempts"][-1] is attempt), None)
    return state != "running" and bool(attempt["mergedAs"] or attempt["stop"] in krun_record.SETTLED)


def _shrink_stopped(run: Run) -> int:
    """Delete the build output of every attempt at rest. Returns the freed bytes."""
    live = {item["name"] for item in run.record["items"] if item["type"] == "worktree" and item["state"] in ("created", "kept")}
    return sum(shrink(run, attempt).freed for entry in run.record["tasks"].values() for attempt in entry["attempts"]
               if attempt["path"] in live and is_at_rest(run, attempt) and os.path.lexists(attempt["path"]))


# --------------------------------------------------------------------------- #
# Starting a task (L7, L8, L10)
# --------------------------------------------------------------------------- #

_WORKERS = ("codex-native", "codex-exec", "claude-native")
#: From which states each way of starting goes on.
_FROM = {
    "start": ("not-started",), "retry": ("unverified",), "continue": ("unverified",),
    "repair": ("merged-check-failed", "merged-and-checked"),
}


def op_task_start(run: Run, args: Namespace) -> OpResult:
    """``--task [--retry | --continue | --repair REASON] [--worker]``.

    ``data`` holds the brief: ``task``, ``attempt``, ``mode``, ``state``, ``worker``, the absolute ``path``,
    ``branch``, ``base``, ``repair``, ``ownedFiles``, ``verify``, ``buildOutputs``, ``fixesTests``, ``buildsAgainst``,
    ``dependsOn``, ``installs``, ``planPath``, ``planCommit``, ``scope``; and ``removed`` and ``kept``, each a list of ``{path, why, size}``.
    A start refused with ``no-free-slot`` or ``runs-alone`` is not a failure: it can be made when another task ends.
    """
    krun_record.require_open_for_work(run)
    task, mode = args.task, _mode(args)
    plan = _plan(run)
    if task not in plan.tasks:
        raise Refusal("unknown-task", f"the plan has no task {task}", (str(task),))
    entry = _entry(run, task)
    if entry["state"] not in _FROM[mode]:
        raise BadMove(task, entry["state"], "running", f"{mode} is only for {' or '.join(_FROM[mode])}")
    last = entry["attempts"][-1] if entry["attempts"] else None
    worker = _worker(run, args.worker, last if mode == "continue" else None)
    krun_permission.require_budget(run)
    failed = run.record["integration"]["check"] == "failed"
    reason = args.repair if mode == "repair" else last["repair"]["reason"] if mode == "retry" and last["repair"] else None
    again = is_built_again(entry)
    if failed and mode != "continue" and reason is None and not again:
        raise Refusal("integration-failed", "the integration check failed, so only a repair or a task that goes on may start")
    folder, commit = _integration(run)
    if mode != "continue" and reason is None:  # the dependencies of a repair are merged already
        _refuse_unmet(run, plan, task, folder, merged_counts=failed and again)
    _refuse_together(run, plan, task, commit)
    _refuse_no_slot(run, task, worker)
    finished = remove_finished(run)
    if mode != "continue":
        more = make_room(run, folder.parent, commit)
        finished = {"removed": finished["removed"] + more["removed"], "kept": more["kept"] or finished["kept"]}
    if mode == "continue":
        if not os.path.lexists(last["path"]):
            raise Refusal("worktree-missing", f"the worktree of {task} is gone: {last['path']}", (last["path"],))
        match_worktree(run.repo, last["path"], last["branch"])
        last["continued"] = last.get("continued", 0) + 1  # counts for the budget
        move(run, task, "running")
    else:
        repair = None if reason is None else {"reason": reason, "whileFailed": failed}
        _new_attempt(run, task, folder.parent, commit, worker, repair)
    notes = drop_next_plan(run) if mode == "repair" else []
    if notes:
        run.save()
    attempt = _entry(run, task)["attempts"][-1]
    own = next(one for one in _plans(run) if task in one.tasks)  # the plan of the task's own sprint
    return OpResult({**_brief(own, task, attempt), "scope": krun_permission.brief(run), "mode": mode, "state": "running", "commit": None, "files": [], **finished}, notes=tuple(notes))


def unfinished(run: Run) -> list[str]:
    """The tasks of the current plan whose work is not merged and checked, each with its state."""
    tasks = _plan(run).tasks if run.record["plan"]["commit"] else ()
    states = {task: krun_record.task_state(run, task) for task in tasks}
    return [f"{task} ({state})" for task, state in states.items() if state != "merged-and-checked"]


def is_built_again(entry: Mapping) -> bool:
    """True for a task that a contract commit reset after its work was merged, until its new work is merged (L17).

    Its old work can be why the integration check fails. So it starts and is merged while that check is failed, as a repair is.
    """
    attempts = entry["attempts"]
    if entry["state"] == "not-started":
        return any(attempt["mergedAs"] for attempt in attempts)
    return bool(attempts) and not attempts[-1]["mergedAs"] and attempts[-1]["repair"] is None and any(attempt["mergedAs"] for attempt in attempts[:-1])


def drop_next_plan(run: Run) -> list[str]:
    """New work means that the sprint has not passed yet, so its successor is checked again later (L6). Not saved. Returns what to say."""
    following = run.record["nextPlan"]
    run.record["nextPlan"] = None
    return [f"The plan of the next sprint, {following['path']}, needs `krun start-checks` again after the next evaluation. Until then keep that file "
            "out of the integration worktree, because an evaluation needs a clean one."] if following else []


def _mode(args: Namespace) -> str:
    given = [name for name, on in (("retry", args.retry), ("continue", getattr(args, "continue")), ("repair", args.repair is not None)) if on]
    if len(given) > 1:
        raise Refusal("bad-arguments", f"only one of these can be given: {', '.join(given)}", given)
    if given == ["repair"] and not args.repair.strip():
        raise Refusal("no-reason", "a repair needs its reason")
    return given[0] if given else "start"


def _worker(run: Run, given: str | None, same: Mapping | None) -> str:
    """The kind of worker. Without ``--worker`` it is the host's own. Who goes on (``same``) cannot change."""
    host = run.record["host"]
    worker = given or (same["worker"] if same else f"{host}-native")
    if same and worker != same["worker"]:
        raise Refusal("other-worker", f"the task goes on with its {same['worker']} worker. Another one needs a new attempt", (worker,))
    if worker not in _WORKERS or (worker.endswith("-native") and worker != f"{host}-native"):
        raise Refusal("bad-worker", f"{worker!r} cannot be started from {host}", (worker,))
    if worker.startswith("codex-") and not run.record["codexBuilds"]:
        raise Refusal("bad-worker", "this run was begun without Codex workers, so its protections for them are missing", (worker,))
    return worker


def _refuse_unmet(run: Run, plan: Plan, task: str, integration: Path, *, merged_counts: bool = False) -> None:
    """Refuse while a dependency is not merged and checked, or a contract is not in the integration branch.

    With ``merged_counts`` a dependency that is merged is enough: the check fails until this task is there too.

    A plan that names both for one task gets both: work never starts before a task that it depends on.
    """
    from contract_edges import surface_hash  # here, because it loads the parsers

    waiting = [other for other in plan.depends_on[task] if krun_record.task_state(run, other) not in (
        ("merged-and-checked", "merged-check-failed") if merged_counts else ("merged-and-checked",))]
    if waiting:
        states = ", ".join(f"{other} is {krun_record.task_state(run, other)}" for other in waiting)
        raise Refusal("dependency-not-done", f"{task} waits for merged and checked work: {states}", waiting)
    for edge in plan.builds_against[task]:
        contract, _, pinned = edge.partition("@")
        place = f"contracts/{contract}"
        try:
            changed = git(run.repo, "status", "--porcelain", "-z", "--untracked-files=all", "--", place, worktree=integration).out
            found = "" if changed else surface_hash(integration / place)
        except (ValueError, RuntimeError, OSError) as error:
            raise Refusal("contract-missing", f"the contract {contract} cannot be read in the integration branch: {error}", (edge,)) from error
        if not found.startswith(pinned) or not found:
            raise Refusal("contract-missing", f"the integration branch does not hold the contract {edge}", (edge,))


def _refuse_together(run: Run, plan: Plan, task: str, commit: str) -> None:
    """Refuse next to a running task that shares a file, or when one of the two must run alone."""
    running = _running(run, task)
    if not running:
        return
    if gone := [other for other in running if other not in plan.tasks]:
        raise Refusal("files-overlap", f"nobody can tell which files these running tasks own: {', '.join(gone)}", gone)
    shared = [mine for mine in plan.ownership[task] for other in running if any(_overlap(mine, theirs) for theirs in plan.ownership[other])]
    if shared:
        raise Refusal("files-overlap", f"a running task owns the same files: {', '.join(shared)}", shared)
    tree = _tree(run.repo, commit)
    alone = [name for name in (task, *running) if _runs_alone(plan, name, tree)]
    if alone:
        raise Refusal("runs-alone", f"{', '.join(alone)} changes installed packages and runs alone. Running now: {', '.join(running)}", alone)


def _runs_alone(plan: Plan, task: str, tree: Iterable[str]) -> bool:
    """True for a task that installs packages or owns a ``package.json`` or a lockfile, also inside a folder it owns."""
    owned = plan.ownership[task]
    inside = [name for name in tree if PurePosixPath(name).name.casefold() in _PACKAGE_FILES and any(_overlap(name, entry) for entry in owned)]
    return task in plan.installs or bool(inside) or any(PurePosixPath(entry).name.casefold() in _PACKAGE_FILES for entry in owned)


def _running(run: Run, task: str) -> list[str]:
    return [other for other, entry in run.record["tasks"].items() if entry["state"] == "running" and other != task]


def _refuse_no_slot(run: Run, task: str, worker: str) -> None:
    """The number of workers that the operator set counts for all of them, the limit of Codex only for its own."""
    running, most = _running(run, task), krun_permission.scope(run).get("workers")
    if most and len(running) >= most:
        raise Refusal("no-free-slot", f"at most {most} worker{'s' if most > 1 else ''} at once in this run, and {', '.join(running)} {'are' if most > 1 else 'is'} running", running)
    busy = [other for other in running if run.record["tasks"][other]["attempts"][-1]["worker"].startswith("codex-")]
    if worker.startswith("codex-") and len(busy) >= CODEX_SLOTS:
        raise Refusal("no-free-slot", f"{CODEX_SLOTS} Codex workers are running: {', '.join(busy)}", busy)


def _new_attempt(run: Run, task: str, root: Path, commit: str, worker: str, repair: dict | None) -> None:
    """Record a new attempt as running, then make its branch and worktree. An error takes both back."""
    before = copy.deepcopy(run.record["tasks"].get(task))
    number = len(_entry(run, task)["attempts"]) + 1
    name = task if number == 1 else f"{task}-attempt{number}"
    path, branch = root / name, f"kata/{run.dir.name}/task/{name}"
    move(run, task, "running", attempt={"branch": branch, "path": str(path), "base": commit, "worker": worker, "repair": repair})
    try:
        _make_worktree(run, path, commit, f"task {task}, attempt {number}", branch)
    except Exception as error:
        items = [item["name"] for item in run.record["items"] if item["name"] in (branch, str(path)) and item["state"] != "removed"]
        if items:  # it could not be taken back, so the attempt stays and its retry gets a free name
            run.save()
            raise Refusal("half-made", f"the start of {task} failed and left {', '.join(items)}. Check that it has stopped, then use --retry", items) from error
        if before is None:
            del run.record["tasks"][task]
        else:
            run.record["tasks"][task] = before
        run.save()
        raise


def _brief(plan: Plan, task: str, attempt: Mapping) -> dict:
    return {
        "task": task, "attempt": attempt["n"], "worker": attempt["worker"], "path": attempt["path"], "branch": attempt["branch"],
        "base": attempt["base"], "repair": attempt["repair"], "ownedFiles": plan.ownership[task], "verify": plan.verify[task],
        "buildOutputs": plan.build_outputs[task], "fixesTests": plan.fixes_tests[task], "buildsAgainst": plan.builds_against[task],
        "dependsOn": plan.depends_on[task], "installs": task in plan.installs, "planPath": plan.path, "planCommit": plan.commit,
    }


# --------------------------------------------------------------------------- #
# Stopping a worker (L36)
# --------------------------------------------------------------------------- #


def _stoppable(run: Run, task: str) -> tuple[dict, dict]:
    """The entry and the newest attempt of a task that has, or had, a worker whose work is not verified."""
    entry = _entry(run, task)
    if entry["state"] not in ("running", "unverified", "parked") or not entry["attempts"]:
        raise Refusal("no-worker", f"task {task} is {entry['state']}, so there is no worker to stop", (str(task),))
    return entry, entry["attempts"][-1]


def op_task_stopped(run: Run, args: Namespace) -> OpResult:
    """``--task [--host-confirmed]``. The worker reported and ended its turn, or Claude Code confirmed that it stopped.

    A running task becomes ``unverified``. For an ``unverified`` or parked one only ``stop`` changes, and a plain
    report never replaces a settled stop. ``data``: ``task``, ``attempt``, ``state``, ``stop`` and ``settled``.
    """
    entry, attempt = _stoppable(run, args.task)
    if args.host_confirmed and attempt["worker"] != "claude-native":
        raise Refusal("not-host-worker", f"only stop-check can confirm that a {attempt['worker']} worker stopped", (args.task,))
    if entry["state"] == "running":
        move(run, args.task, "unverified")
    if args.host_confirmed:
        attempt["stop"] = "host-confirmed"
    elif attempt["stop"] not in krun_record.SETTLED:
        attempt["stop"] = "reported"
    return OpResult(_stop_facts(run, args.task, attempt))


def _stop_facts(run: Run, task: str, attempt: Mapping) -> dict:
    return {"task": task, "attempt": attempt["n"], "state": krun_record.task_state(run, task), "stop": attempt["stop"],
            "settled": attempt["stop"] in krun_record.SETTLED}


def op_stop_check(run: Run, args: Namespace) -> OpResult:
    """``--task [--worker-replied yes|no]``. Looks for programs that still use the task's worktree.

    ``confirmed`` (exit 0) needs the worker's reply and an empty search, and makes a running task ``unverified``.
    ``unconfirmed`` exits 1 and leaves the state. For a ``codex-exec`` worker the end of its process stands for the
    reply, so only ``no`` speaks against it. ``data``: as for ``task-stopped``, with ``status`` and ``found`` and, for
    information only, ``elsewhere``: programs in the rest of ``<main>``. Each program is ``{pid, startedAt, command, why}``.
    """
    entry, attempt = _stoppable(run, args.task)
    ended = args.worker_replied == "yes" or (attempt["worker"] == "codex-exec" and args.worker_replied is None)
    since = run.record["sessions"][0]["from"]
    status, found = _stop_status(attempt["path"], ended, since)
    for _ in range(STOP_REPEATS if ended and krun_process.can_inspect() else 0):
        if status == "confirmed":
            break
        run.deps.sleep(STOP_PAUSE)
        status, found = _stop_status(attempt["path"], ended, since)
    # Where nothing can be looked up, "unconfirmed" is no news and takes back no earlier answer.
    if krun_process.can_inspect() or attempt["stop"] not in krun_record.SETTLED:
        attempt["stop"] = status
    if status == "confirmed" and entry["state"] == "running":
        move(run, args.task, "unverified")
    notes = []
    try:
        elsewhere = krun_process.find_elsewhere(run.repo, attempt["path"])
    except Refusal as refusal:
        elsewhere = []
        notes.append(f"Programs elsewhere in the project could not be listed: {refusal.message}")
    if status != "confirmed":
        notes.append("Nothing shows that the worker has stopped, so no replacement may start. Ending the host's session stops its programs. "
                     "If that session has ended already, wake the worker if you can, ask it whether its programs have ended, and call this again with its answer.")
    facts = {**_stop_facts(run, args.task, attempt), "status": status, "found": _programs(found), "elsewhere": _programs(elsewhere)}
    return OpResult(facts, exit=0 if status == "confirmed" else 1, notes=tuple(notes))


def _stop_status(path: str, ended: bool, since: str) -> tuple[str, list[krun_process.Process]]:
    return krun_process.stop_status(path, turn_ended=ended, launched=krun_process.read_launched(path), since=since)


def _programs(found: Iterable[krun_process.Process]) -> list[dict]:
    return [{"pid": one.pid, "startedAt": one.started_at, "command": one.command, "why": one.why} for one in found]


# --------------------------------------------------------------------------- #
# Merging (L14)
# --------------------------------------------------------------------------- #


def op_integrate(run: Run, args: Namespace) -> OpResult:
    """``--task``. Merges a ``committed`` task into the integration branch.

    ``data``: ``task``, ``attempt``, ``state``, ``commit`` (the merge), ``files`` (what it changed), ``snapshot`` (what
    ``kata_trail.snapshot_board`` returned), ``removed`` and ``kept`` as for ``task-start``.
    """
    krun_record.require_open_for_work(run)
    task = args.task
    entry = _entry(run, task)
    if entry["state"] != "committed":
        raise BadMove(task, entry["state"], "merged-check-pending", "only committed work is merged")
    attempt = entry["attempts"][-1]
    judging = [str(one["id"]) for one in krun_record.open_fingerprints(run) if one["role"].replace("_", "-") in JUDGES]
    if judging:
        raise Refusal("fingerprint-open", f"an evaluation is open, so nothing is merged. Fingerprint {', '.join(judging)}", judging)
    check = run.record["integration"]["check"]
    if check == "pending":
        raise Refusal("integration-pending", "the last merge is not checked yet. Run integration-check first")
    if check == "failed" and not (attempt["repair"] or {}).get("whileFailed") and not is_built_again(entry):
        raise Refusal("integration-failed", "the integration check failed, so only a repair that was started for it is merged, or a task that a "
                      "contract commit reset")
    path, old = _integration(run)
    tip = _tip(run.repo, attempt["branch"])
    if tip is None or tip != attempt["tip"]:
        raise Refusal("task-moved", f"{attempt['branch']} is at {tip}, but the record says {attempt['tip']}", (str(tip), str(attempt["tip"])))
    match_worktree(run.repo, path, run.record["integration"]["branch"])
    submodules = _submodules(_tree(run.repo, old))
    scan_nested(path, submodules)
    if added := sorted(set(_submodules(_tree(run.repo, tip))) - set(submodules)):
        raise Refusal("new-submodule", f"the work of {task} adds a submodule: {', '.join(added)}", added)
    if _merging(run, path):
        raise Refusal("merge-unfinished", "an earlier merge was stopped halfway. Use resume")
    new = _merge(run, path, old, tip, task, attempt["n"])
    notes = drop_next_plan(run)
    record_merge(run, task, new)
    run.save()
    snapshot = snapshot_board(str(run.repo))
    if "committed" not in snapshot and snapshot.get("skipped") != "no-board":
        notes.append(f"No snapshot of the board: {snapshot['skipped']}")
    finished = remove_finished(run)
    files = _names(git(run.repo, "diff", "--name-only", "-z", old, new).out)
    return OpResult({"task": task, "attempt": attempt["n"], "state": krun_record.task_state(run, task), "commit": new, "files": files,
                     "snapshot": snapshot, **finished}, notes=tuple(notes))


def _merge(run: Run, path: Path, old: str, tip: str, task: str, number: int) -> str:
    """Make the merge commit and return it. A conflict is taken back and refused, never resolved."""
    message = f"Merge task {task}, attempt {number}\n\nKata-Run: {run.dir.name}\nKata-Kind: merge\nKata-Task: {task}\n"
    options = ["--no-ff", "--no-verify", "--no-edit", "--no-autostash", "--no-log", "--no-verify-signatures", "--cleanup=verbatim", "-m", message]
    if run.record["startingCheck"]["signing"] == "unsigned":  # the operator's choice of L25
        options.append("--no-gpg-sign")
    run.deps.fault("merge-started")
    done = git(run.repo, "merge", *options, tip, worktree=path, check=False)
    if done.exit != 0:
        files = _names(git(run.repo, "diff", "--name-only", "--diff-filter=U", "-z", worktree=path).out)
        if abort_merge(run) and files:
            raise Refusal("merge-conflict", f"{task} changed files that others changed too, so ownership was broken: {', '.join(files)}. "
                          "The merge was taken back", files)
        raise Refusal("merge-failed", f"{task} was not merged. {_reason(done)}", (task,))
    new = _tip(run.repo, run.record["integration"]["branch"])
    if git(run.repo, "show", "-s", "--format=%P", new).out.split() != [old, tip]:
        raise Refusal("nothing-to-merge", f"the integration branch already contains {tip}", (tip,))
    run.deps.fault("merge-made")
    return new


def _merging(run: Run, path: Path) -> bool:
    return git(run.repo, "rev-parse", "-q", "--verify", "MERGE_HEAD", worktree=path, check=False).exit == 0


def abort_merge(run: Run) -> bool:
    """Take back a merge that is unfinished in the integration worktree. False when there is none. No branch moves."""
    path = Path(run.record["integration"]["path"])
    if not _merging(run, path):
        return False
    git(run.repo, "merge", "--abort", worktree=path)
    return True


def record_merge(run: Run, task: str, commit: str) -> None:
    """Record that ``commit`` merged the newest attempt of ``task``. Not saved.

    ``resume`` calls it too, for a merge commit that was made just before a crash.
    """
    attempt = run.record["tasks"][task]["attempts"][-1]
    move(run, task, "merged-check-pending")
    attempt["mergedAs"] = commit
    drop_next_plan(run)
    if run.record["host"] == "codex":  # the proofs were made for another state of the code; Claude Code writes and checks its own
        with suppress(OSError):
            krun_env.remove_in(Path(run.record["integration"]["path"]), ".kata/mutation.json")
    run.record["integration"].update(commit=commit, check="pending", checkResult=None)


# --------------------------------------------------------------------------- #
# Restoring the integration worktree (L14, L18)
# --------------------------------------------------------------------------- #


def op_restore_integration(run: Run, args: Namespace) -> OpResult:
    """``[--fingerprint N]``. Saves every difference, then makes the integration worktree equal its recorded commit.

    Saved in ``<run>/diffs/``: ``restore-<k>.patch`` (the files against the commit), ``restore-<k>.staged.patch`` (the
    index, when it says something else), ``restore-<k>/`` (untracked files) and ``restore-<k>.links.json`` (untracked or
    changed links and where they led). Ignored files stay. No branch moves. With a fingerprint the evidence comes back from its copy
    too, and ``krun_fingerprint.restore_evidence`` confirms that both match the "before" value. Only a void one can be named.

    ``data``: ``restoredTo``, ``files`` (every name that differed), ``saved`` (``diffs/restore-<k>`` or null), ``left`` (names
    that still differ, from the commit as ``integration`` and from the fingerprint as ``fingerprint``). Exit 1 when ``left`` is not empty.
    """
    path, commit = _integration(run)
    number = getattr(args, "fingerprint", None)
    if number is not None:
        _require_fingerprint(run, int(number), commit)
    match_worktree(run.repo, path, run.record["integration"]["branch"])
    submodules = _submodules(_tree(run.repo, commit))
    scan_nested(path, submodules)
    files, saved = _save_difference(run, path, commit, submodules)
    left: dict[str, list[str]] = {}
    git(run.repo, "read-tree", commit, worktree=path)  # a fresh index, also without marks that hide a file
    git(run.repo, "update-index", "-q", "--refresh", worktree=path, check=False)
    git(run.repo, "checkout-index", "-q", "--force", "--index", "--all", worktree=path)
    if _merging(run, path):
        git(run.repo, "merge", "--quit", worktree=path)
    broken = _restore_links(run, path)
    links = _right_links(run, path)
    if different := sorted({*broken, *(name for _, name in _status(run.repo, path) if name not in links)}):
        left["integration"] = different
    if number is not None:
        import krun_fingerprint  # a later module, which may import this one

        try:
            krun_fingerprint.restore_evidence(run, int(number))
        except Refusal as error:
            if error.code != "not-restored":
                raise
            left["fingerprint"] = list(error.items)
    notes = [f"The difference was saved in {saved} of the run record."] if saved else []
    if left:
        notes.append("The integration worktree is not back to its earlier state. Nothing may be judged or merged there.")
    return OpResult({"commit": None, "restoredTo": commit, "files": files, "saved": saved, "left": left},
                    exit=1 if left else 0, notes=tuple(notes))


def _require_fingerprint(run: Run, number: int, commit: str) -> None:
    try:
        known = json.loads(read_in(run.dir / "fingerprints", f"{number}.json"))
    except FileNotFoundError:
        raise Refusal("no-fingerprint", f"this run has no fingerprint {number}", (str(number),)) from None
    if known["commit"] != commit:
        raise Refusal("other-commit", f"fingerprint {number} was taken at {known['commit']}, not at {commit}", (str(number),))
    if known["state"] != "void":  # asked before anything is restored
        raise Refusal("not-void", f"fingerprint {number} is {known['state']}. Compare it first. Only a void one is restored", (str(number),))


def _save_difference(run: Run, path: Path, commit: str, submodules: list[str]) -> tuple[list[str], str | None]:
    """Copy everything that differs from the commit to the record, then move the untracked files out.

    The files are compared through an index of their own, so no mark in the real one can hide a change.
    """
    folder = run.dir / "diffs"
    folder.mkdir(exist_ok=True)
    used = [int(found[1]) for name in os.listdir(folder) if (found := re.match(r"restore-(\d+)(?:\.|\Z)", name))]
    name = f"restore-{max(used, default=0) + 1}"
    index = folder / f"{name}.index"
    fresh = {"GIT_INDEX_FILE": str(index)}
    try:
        git(run.repo, "read-tree", commit, worktree=path, env=fresh)
        patch = git(run.repo, "diff", "--binary", worktree=path, env=fresh).out
        changed = _names(git(run.repo, "diff", "--name-only", "-z", worktree=path, env=fresh).out)
        untracked = _names(git(run.repo, "ls-files", "--others", "--exclude-standard", "-z", worktree=path, env=fresh).out)
    finally:
        index.unlink(missing_ok=True)
    staged = git(run.repo, "diff", "--binary", "--cached", commit, worktree=path).out
    changed += _names(git(run.repo, "diff", "--name-only", "--cached", "-z", commit, worktree=path).out)
    right = _right_links(run, path)
    moved = [rel for rel in untracked if rel not in right] + submodule_files(path, submodules)
    links = {rel: os.readlink(path / rel) for rel in moved if (path / rel).is_symlink()}
    recorded = run.record["packages"]["links"].get(str(path)) or {}
    links.update({rel: os.readlink(path / rel) for rel in recorded if rel not in right and (path / rel).is_symlink()})
    if not (patch or staged or moved or links):
        return sorted(set(changed)), None
    for rel in moved:
        if rel not in links and not _is_real_folder(path / rel):  # an empty folder in a submodule needs no copy
            write_in(run.dir, f"diffs/{name}/{rel}", _content(path, rel))
    for ending, text in ((".patch", patch), (".staged.patch", staged if staged != patch else "")):
        if text:
            write_in(run.dir, f"diffs/{name}{ending}", text.encode("utf-8", "surrogateescape"))
    if links:
        write_in(run.dir, f"diffs/{name}.links.json", (json.dumps(links, sort_keys=True, indent=2) + "\n").encode())
    for rel in moved:
        remove_in(path, rel)
        _remove_empty_parents(path, rel)
    return sorted({*changed, *moved, *links}), f"diffs/{name}"


def _content(path: Path, rel: str) -> bytes:
    try:
        return read_in(path, rel)
    except OSError as error:
        raise Refusal("file-unreadable", f"{rel} cannot be saved, so nothing was restored: {error.strerror}", (rel,)) from error


def _remove_empty_parents(path: Path, rel: str) -> None:
    """Remove the folders that are empty now. The folder of a submodule comes back with the tracked files."""
    for parent in PurePosixPath(rel).parents:
        if str(parent) == "." or os.listdir(path / parent):
            return
        remove_in(path, str(parent))


def _restore_links(run: Run, path: Path) -> list[str]:
    """Make the recorded package links again where they are missing or lead elsewhere. Returns what is still wrong."""
    recorded = run.record["packages"]["links"].get(str(path)) or {}
    wrong = [rel for rel in recorded if rel not in _right_links(run, path)]
    if not wrong:
        return []
    for rel in wrong:
        if (path / rel).is_symlink():
            remove_in(path, rel)
    try:
        package_links.link_tree(run.record["packages"]["set"] or run.repo, path)
    except package_links.LinkError:
        pass  # something else is in the way, and is named below
    return [rel for rel in recorded if rel not in _right_links(run, path)]
