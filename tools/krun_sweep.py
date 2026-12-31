"""krun_sweep.py - removing what a run made, closing it, and closing one whose session is gone.

Only things that the record names are removed, and only when nothing speaks against it. Every doubt keeps a thing and
names the reason. Nothing is forced, no branch is deleted, and there is no option that changes either.

Three outcomes exist for each thing: ``removed``; ``kept`` with a reason that the operator can act on; and
``unexplained``, for something in the run's own places that the record does not explain. Only the last one makes the
operation exit 5. Names are reported, never contents.

``sweep`` and ``close`` start from the record, also after a crash: ``settle_planned`` first decides about everything
that was only planned. ``krun_resume`` uses it too, together with ``still_running`` and ``settle_workers``.

Contract: DESIGN L6, L15 (last bullet), L19, L20, L28 (package folder), L34 (removal), L46, and L32 for the operations.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tarfile
from argparse import Namespace
from collections.abc import Callable, Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath

import disk_space
import krun_archive
import krun_disk
import krun_env
import krun_fingerprint
import krun_process
import krun_pushblock
import krun_record
import krun_worktree as kw
import project_copy
from fs_atomic import patiently
from krun_env import OpResult, Refusal, read_in, remove_in
from krun_git import git, refs, scan_nested, worktrees
from krun_record import Run, set_item

#: How a process check ended, in the words that the record and closeout use (L6, L9).
CHECKED, STATED = "confirmed", "operator-stated, not verified"

#: The folder of mutation copies, in the run's folder below ``checks/`` and in a worktree's ``.kata/`` (L19, L23).
_COPIES = "copies"
_PROBE = re.compile(r"\.kata-probe-[0-9a-f]{16}")
#: What the operating system puts into folders by itself.
_NOT_OURS = frozenset({".DS_Store"})
#: The references that ``close`` compares (L46).
_WATCHED = ("refs/heads/", "refs/tags/", "refs/remotes/")


@dataclass
class Report:
    """What one sweep did. Each entry is ``{type, name, why, size}``; a removed one also has ``undeclared`` (L20).

    A kept one that lost its build output has ``freed``. ``dead_copies`` counts the mutation copies of processes that are gone.
    """

    removed: list[dict] = field(default_factory=list)
    kept: list[dict] = field(default_factory=list)
    unexplained: list[dict] = field(default_factory=list)
    dead_copies: int = 0

    def balance(self) -> str:
        """What the sweep freed and what is left, in one sentence or two (bounded-disk B8)."""
        freed = sum(entry["size"] for entry in self.removed) + sum(entry.get("freed", 0) for entry in self.kept)
        text = f"Freed {disk_space.shown(freed)}: {len(self.removed)} {'thing' if len(self.removed) == 1 else 'things'} removed"
        text += f", {self.dead_copies} copies of ended programs deleted." if self.dead_copies else "."
        left = sorted((*self.kept, *self.unexplained), key=lambda entry: -entry["size"])
        if not left:
            return f"{text} Nothing is left."
        named = "; ".join(f"{entry['name']} ({disk_space.shown(entry['size'])}): {entry['why']}" for entry in left[:3])
        more = f"; and {len(left) - 3} more" if len(left) > 3 else ""
        return f"{text} {len(left)} left, {disk_space.shown(sum(entry['size'] for entry in left))} in all: {named}{more}."

    def add(self, to: list[dict], type: str, name: object, why: str, size: int = 0, **more: object) -> None:
        to.append({"type": type, "name": str(name), "why": why, "size": size, **more})


def _live(run: Run, *types: str) -> list[dict]:
    """The items of these types that are not gone."""
    return [item for item in run.record["items"] if item["type"] in types and item["state"] != "removed"]


def _is_reached_directly(path: Path) -> bool:
    """False when a folder above ``path`` is a link. A worker can put one there, and it would lead the deletion elsewhere."""
    return os.path.realpath(path.parent) == str(path.parent)


def _outside(run: Run, kind: str) -> Path:
    return krun_env.outside_folder(run.repo, run.dir.name, kind, run.deps)


# --------------------------------------------------------------------------- #
# Copies (L19)
# --------------------------------------------------------------------------- #


def op_register_copy(run: Run, args: Namespace) -> OpResult:
    """``--purpose mutation``, or ``--purpose benchmark --path P``. ``data``: ``path``, ``purpose`` and ``item``.

    For mutation proofs it makes and returns ``<install-root>/checks/<repo-key>/<run-id>/copies``, recorded before it
    exists. ``sweep`` deletes it with everything in it. A benchmark copy is the caller's: it is recorded, listed as
    kept, and never deleted.
    """
    if args.purpose == "mutation":
        if getattr(args, "path", None):
            raise Refusal("bad-arguments", "Kata names the folder for mutation copies itself, so --path is not used", ("--path",))
        folder = _outside(run, "checks") / _COPIES
        item = _copy_item(run, folder)
        if item is not None and item["state"] == "removing":  # an earlier sweep could not delete it
            _remove_copy(run, item)
            if item["state"] != "removed":
                raise Refusal("still-in-use", f"{folder} is still in use, so no new copies can go there", (str(folder),))
            item = None
        number = krun_record.plan_item(run, "copy", str(folder), "mutation copies") if item is None else item["id"]
        folder.mkdir(parents=True, exist_ok=True)
        if item is None or item["state"] == "planned":
            set_item(run, number, "created")
    elif args.purpose == "benchmark":
        folder = _benchmark_folder(run, getattr(args, "path", None))
        item = _copy_item(run, folder)
        number = krun_record.plan_item(run, "copy", str(folder), "benchmark copy") if item is None else item["id"]
        if item is None or item["state"] == "planned":
            set_item(run, number, "created")
    else:
        raise Refusal("bad-purpose", f"{args.purpose!r} is neither mutation nor benchmark", (str(args.purpose),))
    return OpResult({"path": str(folder), "purpose": args.purpose, "item": number, "commit": None, "files": []})


def _copy_item(run: Run, folder: Path) -> dict | None:
    return next((item for item in _live(run, "copy") if item["name"] == str(folder)), None)


def _benchmark_folder(run: Run, path: str | None) -> Path:
    """The path of a benchmark copy. Refused where it would hide project files from the comparison of ``<main>``."""
    if not path or not os.path.isabs(path):
        raise Refusal("bad-path", "a benchmark copy needs --path with an absolute path", (str(path),))
    folder = Path(os.path.realpath(path))
    if krun_env.lies_in(run.repo, [folder]) or krun_env.lies_in(run.common, [folder]) or krun_env.lies_in(folder, [run.common]):
        raise Refusal("bad-path", f"{folder} holds the project itself or lies in Git's folder", (str(folder),))
    if folder.is_relative_to(run.repo):
        rel = folder.relative_to(run.repo).as_posix()
        if git(run.repo, "ls-files", "-z", "--", rel).out:
            raise Refusal("bad-path", f"{rel} holds files of the project, so it is not a copy", (rel,))
    return folder


def _is_mutation_copy(run: Run, item: Mapping) -> bool:
    """True for the folder that ``register-copy`` returns, and for ``.kata/copies`` in a worktree of this run (L23)."""
    path = Path(item["name"])
    if path.name != _COPIES:
        return False
    if path.parent.name == ".kata":
        return any(known["type"] == "worktree" and known["name"] == str(path.parent.parent) for known in run.record["items"])
    try:
        return path.parent == _outside(run, "checks")
    except Refusal:
        return False


def _remove_copy(run: Run, item: dict) -> tuple[bool, str, int]:
    return _delete_item(run, item, "mutation copies hold nobody's work")


def _delete_item(run: Run, item: dict, why: str) -> tuple[bool, str, int]:
    """Delete the folder of an item that holds nobody's work. Follows no link. What cannot be deleted stays ``removing``."""
    path = Path(item["name"])
    if os.path.lexists(path) and not _is_reached_directly(path):
        return False, "a folder above it is a link, so it is not deleted", 0
    size = kw._size(path) if os.path.lexists(path) else 0
    if item["state"] == "planned":
        set_item(run, item["id"], "created")
    set_item(run, item["id"], "removing")
    left = kw._delete_all(path.parent, path.name) if os.path.lexists(path) else []
    if left:
        reason = f"still in use: {left[0]} could not be deleted"
        set_item(run, item["id"], "removing", reason)
        return False, reason, size
    set_item(run, item["id"], "removed")
    return True, why, size


# --------------------------------------------------------------------------- #
# After a crash: what was only planned (section 4)
# --------------------------------------------------------------------------- #


def was_made(run: Run, item: Mapping, known: Mapping[str, str], listed: Mapping[str, Mapping]) -> bool:
    """True when the thing that a ``planned`` item names exists. ``known`` are the references, ``listed`` Git's worktrees.

    A folder that Git does not list as a worktree was made by someone else, and never becomes Kata's.
    """
    name = item["name"]
    if item["type"] == "branch":
        return f"refs/heads/{name}" in known
    if item["type"] in ("worktree", "links"):
        return name in listed
    if item["type"] == "hook":
        return krun_pushblock._unchanged(run.repo, krun_pushblock.planned(run.repo, run.dir.name))
    return os.path.lexists(name)


def settle_planned(run: Run) -> list[dict]:
    """Decide about each item that a stopped command had only planned: ``created`` when it exists, otherwise dropped.

    Returns the items that changed. A throwaway worktree is left out, because it is removed in any state.
    """
    waiting = [item for item in run.record["items"] if item["state"] == "planned" and not kw.is_throwaway(run, item)]
    if not waiting:
        return []
    known, listed = refs(run.repo), worktrees(run.repo)
    for item in waiting:
        if not was_made(run, item, known, listed):
            set_item(run, item["id"], "removed", "it was never made")
            continue
        if item["type"] == "hook" and run.record["pushBlock"] is None:
            state = krun_pushblock.planned(run.repo, run.dir.name)
            run.record["pushBlock"] = {**state, "state": krun_pushblock.verify(run.repo, state)}
        set_item(run, item["id"], "created")
    return waiting


# --------------------------------------------------------------------------- #
# Whether an ended session left programs behind (L6, L9, L36)
# --------------------------------------------------------------------------- #


def still_running(run: Run) -> list[krun_process.Process]:
    """Programs that use a worktree or a copy of this run. Raises ``CannotInspect`` when the answer would be incomplete.

    Asked again twice when something is found, because an editor that refreshes its view is there for a moment only.
    """
    places = [item["name"] for item in _live(run, "worktree", "copy") if item["type"] == "worktree" or _is_mutation_copy(run, item)]
    since = run.record["sessions"][0]["from"] if run.record["sessions"] else None
    found: dict[int, krun_process.Process] = {}
    for turn in range(1 + kw.STOP_REPEATS):
        if turn:
            run.deps.sleep(kw.STOP_PAUSE)
        listing = krun_process.list_processes()  # one list for all places
        found = {}
        for place in places:
            for user in krun_process.find_users(place, krun_process.read_launched(place), since=since, lister=lambda: listing):
                found.setdefault(user.pid, user)
        if not found:
            break
    return list(found.values())


def require_ended(run: Run) -> str:
    """Refuse while a program of the old session may still run. Returns ``CHECKED``, or ``STATED`` where nothing can be looked up.

    The caller has the operator's own words that the session ended and its programs are gone.
    """
    if not krun_process.can_inspect():
        return STATED
    try:
        found = still_running(run)
    except krun_process.CannotInspect as error:
        raise Refusal("may-be-running", f"nobody can tell whether the old session's programs are gone: {error.message}", error.items) from error
    if found:
        names = [f"{one.command or 'a program'} ({one.pid})" for one in found]
        raise Refusal("still-running", f"programs still use this run's folders: {', '.join(names)}. End them first. Nothing was changed", names)
    return CHECKED


def settle_workers(run: Run, how: str) -> list[str]:
    """Record that the workers of an ended session are gone. Returns the tasks that were running. Saves nothing.

    A running task becomes ``unverified``, and one that was parked while it ran goes back there after its answer (L9).
    ``how`` is what ``require_ended`` returned.
    """
    stop = "confirmed" if how == CHECKED else "operator-stated"
    stopped = []
    for task, entry in run.record["tasks"].items():
        if entry["state"] not in ("running", "parked", "unverified", "verified-uncommitted") or not entry["attempts"]:
            continue
        if entry["attempts"][-1]["stop"] not in krun_record.SETTLED:
            entry["attempts"][-1]["stop"] = stop
        if entry["state"] == "running":
            krun_record.move(run, task, "unverified")
            stopped.append(task)
        elif entry.get("parkedFrom") == "running":
            entry["parkedFrom"] = "unverified"
            stopped.append(task)
    return stopped


# --------------------------------------------------------------------------- #
# Finishing a worktree that an earlier removal deleted only in part (L19)
# --------------------------------------------------------------------------- #


def is_half_removed(item: Mapping, listed: Mapping[str, Mapping]) -> bool:
    return item["state"] == "removing" and item["name"] not in listed and os.path.lexists(item["name"])


def finish(run: Run, item: dict) -> kw.Removal:
    """Delete the rest of a worktree that Git no longer knows, if all of it can be had again.

    That holds for a file whose content equals the recorded commit, for L20's rebuildable files, and for Kata's own files with
    an equal copy in the record (AM-56). One other file keeps all of them. Each file is deleted by its name, so one that appears in the meantime keeps its folder.
    """
    path = Path(item["name"])
    size = kw._size(path)

    def kept(why: str) -> kw.Removal:
        reason = f"still in use: an earlier removal deleted only a part of it. {why}"
        set_item(run, item["id"], "removing", reason)
        return kw.Removal(False, reason, size)

    try:
        owned = kw._attempt_at(run, path) or item["name"] == run.record["integration"]["path"]
        commit = kw._head(run, path) if owned else None
        if not commit:
            return kept("The record names no commit to compare it with")
        if not kw._is_real_folder(path) or not _is_reached_directly(path):
            return kept("It is not a folder, or a link leads to it")
        tree = _blobs(run, commit)
        scan_nested(path, [name for name, (mode, _) in tree.items() if mode == "160000"])
        names = [name.removeprefix(f"{path.name}/") for name in kw._files_below(path.parent, path.name)]
        lost, undeclared = _only_copies(run, path, tree, [name for name in names if name in tree or not _is_saved(run, item, path, name)])
        if lost:
            return kept(f"These are not in its commit and cannot be made again: {kw._listed(lost)}")
        if krun_process.can_inspect():
            users = krun_process.find_users(path, krun_process.read_launched(path), since=run.record["sessions"][0]["from"])
            if users:
                return kept(f"In use by {', '.join(f'{user.command} ({user.pid})' for user in users)}")
        folders = [Path(folder).relative_to(path.parent).as_posix() for folder, _, _ in os.walk(path, topdown=False)]
        for name in names:
            remove_in(path, name)
        for folder in folders:
            remove_in(path.parent, folder)
    except (Refusal, OSError) as error:
        return kept(error.message if isinstance(error, Refusal) else f"{error.filename} could not be deleted: {error.strerror}")
    kw._finish(run, item)
    return kw.Removal(True, "the rest of an earlier removal", size, undeclared)


def _blobs(run: Run, commit: str) -> dict[str, tuple[str, str]]:
    """Every path of a commit with its mode and object id."""
    found = {}
    for line in filter(None, git(run.repo, "ls-tree", "-r", "-z", "--full-tree", commit).out.split("\0")):
        facts, _, name = line.partition("\t")
        mode, _, blob = facts.split(" ")
        found[name] = (mode, blob)
    return found


def _is_saved(run: Run, item: Mapping, path: Path, name: str) -> bool:
    """True for a cache of Kata, and for a file that lies unchanged in the record, where ``kw.remove`` copied it."""
    parts = PurePosixPath(name).parts
    if parts[0] == kw._OWN_FOLDER and len(parts) > 2 and parts[1] in kw._NOT_SAVED:
        return True
    try:
        return read_in(run.dir, f"diffs/worktree-{item['id']}/{name}") == read_in(path, name)
    except (Refusal, OSError):
        return False


def _only_copies(run: Run, path: Path, tree: Mapping[str, tuple[str, str]], names: Iterable[str]) -> tuple[list[str], tuple[str, ...]]:
    """The files that may be the only copy, and the build output that no plan declared.

    A file that the commit holds must equal it, also inside a rebuildable folder. Git no longer knows this folder, so
    ``<main>`` answers what is ignored.
    """
    others = [name for name in names if name not in tree and not (name == ".git" and _is_own_pointer(run, path))]
    lost = [name for name in names if name in tree and not _is_same(run, path, name, *tree[name])]
    # A folder counts as ignored when any new name in it would be. The folder itself need not exist in <main>.
    inside = {folder.as_posix(): f"{folder.as_posix()}/{path.name}-any" for name in others for folder in PurePosixPath(name).parents
              if folder.name in krun_env.REBUILDABLE_IF_IGNORED or folder.name in krun_env.BUILD_FOLDERS}
    ignored = _ignored_names(run, [*others, *inside.values()])
    owner = kw._attempt_at(run, path)
    plan = kw._plan(run) if run.record["plan"]["commit"] else None
    task = owner[0] if owner else None
    known = task is None or (plan is not None and task in plan.tasks)
    owned = plan.ownership.get(task, ()) if plan else ()
    outputs = plan.build_outputs.get(task, ()) if plan else ()
    everywhere = [output for entries in plan.build_outputs.values() for output in entries] if plan else []
    extra = krun_record.config(run).get("rebuildable", [])
    undeclared = []
    for name in others:
        above = [folder for folder, probe in inside.items() if probe in ignored] if name in ignored else []
        mine = not known or any(kw._overlap(name, entry) for entry in owned)
        if not krun_env.is_rebuildable(name, path, ignored=above, declared=outputs if mine else None, extra=extra, tree=tree):
            lost.append(name)
        elif (folder := kw._build_folder(name)) and not any(kw._overlap(folder, output) for output in everywhere):
            undeclared.append(folder)
    return sorted(lost), tuple(dict.fromkeys(undeclared))


def _ignored_names(run: Run, names: Iterable[str]) -> set[str]:
    """Those of ``names`` that the ignore rules of ``<main>`` cover, whether they exist there or not.

    ``check-ignore`` does not work with ``--literal-pathspecs``, which every Git call here has. A dry run of ``add``
    answers the same question and changes nothing. Its index is one that does not exist, so ``<main>``'s stays untouched.
    """
    asked = [name for name in names if "\n" not in name]  # the answer has one name in each line
    if not asked:
        return set()
    index = run.dir / f"none-{run.deps.token(8)}.index"
    try:
        done = git(run.repo, "add", "--dry-run", "--ignore-missing", "--pathspec-from-file=-", "--pathspec-file-nul", check=False,
                   stdin="".join(f"{name}\0" for name in asked), env={"GIT_INDEX_FILE": str(index)})
    finally:
        index.unlink(missing_ok=True)
    if done.exit not in (0, 1):  # 1 means that some are ignored
        raise Refusal("git-failed", "Git could not say which files are ignored", ("add",))
    listed = set(done.err.splitlines()) if done.exit else set()  # a whole folder is one line
    return {name for name in asked if name in listed or any(folder.as_posix() in listed for folder in PurePosixPath(name).parents)}


def _is_own_pointer(run: Run, path: Path) -> bool:
    """True when ``.git`` is only Git's pointer to the record that it has already dropped."""
    text = os.fsdecode(read_in(path, ".git")).removesuffix("\n")
    target = Path(text.removeprefix("gitdir: "))
    return text.startswith("gitdir: ") and target.parent == run.common / "worktrees"


def _is_same(run: Run, path: Path, name: str, mode: str, blob: str) -> bool:
    """True when a file has the content of the commit, as it is or after Git's own conversion of line ends and LFS."""
    if (path / name).is_symlink():
        return mode == "120000" and _object_id(os.fsencode(os.readlink(path / name)), blob) == blob
    if mode not in ("100644", "100755"):
        return False
    data = read_in(path, name)
    if _object_id(data, blob) == blob:
        return True
    return git(run.repo, "hash-object", "--stdin", f"--path={name}", stdin=data).out.strip() == blob


def _object_id(data: bytes, like: str) -> str:
    """Git's id of a file, by the kind of id that the repository uses."""
    return hashlib.new("sha1" if len(like) == 40 else "sha256", b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


# --------------------------------------------------------------------------- #
# The sweep: task worktrees and temporary copies (L19, L20)
# --------------------------------------------------------------------------- #


def _sweep(run: Run, report: Report, *, incomplete: bool = False, closing: bool = False) -> None:
    """Everything that ``sweep`` does. ``close`` calls it first."""
    report.dead_copies = project_copy.clear_dead(None) + _clear_registered(run)
    settle_planned(run)
    listed = worktrees(run.repo)
    integration = run.record["integration"]["path"]
    for item in _live(run, "copy"):  # first, because some lie in a worktree
        _sweep_copy(run, report, item)
    for item in _live(run, "worktree"):
        if item["name"] == integration:
            continue
        if is_half_removed(item, listed) and not kw.is_throwaway(run, item):
            outcome = finish(run, item)
        else:
            outcome = kw.remove(run, item)
        _note_worktree(run, report, item, outcome, shrink=not incomplete, closing=closing)
    if not closing:
        why = "the run can go on" if incomplete else "it stays until the run is closed"
        for item in _live(run, "worktree", "packages"):
            if item["name"] == integration or item["type"] == "packages":
                report.add(report.kept, item["type"], item["name"], why, kw._size(Path(item["name"])))
    _sweep_probes(run, report)
    _find_strangers(run, report, packages=closing)


def _clear_registered(run: Run) -> int:
    """Delete the mutation copies of dead processes in the folder that ``register-copy`` gave to Claude Code."""
    try:
        return project_copy.clear_dead(_outside(run, "checks") / _COPIES)
    except Refusal:
        return 0


def _note_worktree(run: Run, report: Report, item: dict, outcome: kw.Removal, *, shrink: bool, closing: bool) -> None:
    """``shrink`` deletes the build output of a worktree that stays: at the end of the run always, before it only when nobody works in it (bounded-disk B6)."""
    if outcome.removed:
        report.add(report.removed, "worktree", item["name"], outcome.why, outcome.size, undeclared=list(outcome.undeclared), saved=list(outcome.saved))
        return
    if item["state"] == "created":
        set_item(run, item["id"], "kept", outcome.why)
    owned = item["name"] == run.record["integration"]["path"] or kw._attempt_at(run, Path(item["name"])) or kw.is_throwaway(run, item)
    owner = kw._attempt_at(run, Path(item["name"]))
    shrunk = kw.shrink(run, owner[1]) if shrink and owner and (closing or kw.is_at_rest(run, owner[1])) else krun_disk.Shrunk()
    freed, more = shrunk.freed, {"freed": shrunk.freed, "deleted": list(shrunk.folders)} if shrunk.folders else {}
    report.add(report.kept if owned else report.unexplained, "worktree", item["name"], outcome.why, outcome.size - freed, **more)


def _sweep_copy(run: Run, report: Report, item: dict) -> None:
    path = Path(item["name"])
    if not os.path.lexists(path):
        _delete_item(run, item, "")
        report.add(report.removed, "copy", path, "it was already gone", undeclared=[])
    elif user := _task_at_work(run, path):
        report.add(report.kept, "copy", path, f"task {user} is running and may use it", kw._size(path))
    elif _is_mutation_copy(run, item):
        removed, why, size = _remove_copy(run, item)
        if removed:
            report.add(report.removed, "copy", path, why, size, undeclared=[])
        else:
            report.add(report.kept, "copy", path, why, size)
    else:
        if item["state"] == "created":
            set_item(run, item["id"], "kept")
        report.add(report.kept, "copy", path, f"{item['why']}: Kata never deletes it", kw._size(path))


def _task_at_work(run: Run, path: Path) -> str | None:
    """The running task in whose worktree a copy lies."""
    return next((task for task, entry in run.record["tasks"].items() if entry["state"] == "running" and entry["attempts"]
                 and path.is_relative_to(entry["attempts"][-1]["path"])), None)


def _sweep_probes(run: Run, report: Report) -> None:
    """The folder that a proof of the sandbox makes beside a worktree, if a crash left it. It holds at most empty files."""
    beside = {Path(item["name"]).parent for item in run.record["items"] if item["type"] == "worktree"}
    for folder in sorted(beside):
        for name in _entries(folder):
            place = folder / name
            if not _PROBE.fullmatch(name) or not kw._is_real_folder(place):
                continue
            inner = _entries(place)
            if all(entry in ("made-by-kata", name) and _is_empty_file(place / entry) for entry in inner):
                try:
                    for entry in inner:
                        remove_in(place, entry)
                    remove_in(folder, name)
                except (Refusal, OSError) as error:
                    report.add(report.kept, "probe", place, f"it could not be deleted: {error}")
                else:
                    report.add(report.removed, "probe", place, "left by an interrupted proof of the sandbox", undeclared=[])
            else:
                report.add(report.unexplained, "probe", place, "it holds more than a proof of the sandbox leaves", kw._size(place))


def _entries(folder: Path) -> list[str]:
    try:
        return sorted(set(os.listdir(folder)) - _NOT_OURS) if kw._is_real_folder(folder) and _is_reached_directly(folder) else []
    except OSError:
        return []


def _is_empty_file(path: Path) -> bool:
    return not path.is_symlink() and path.is_file() and path.stat().st_size == 0


def _find_strangers(run: Run, report: Report, *, packages: bool) -> None:
    """Name what lies in the run's own places, or on its branches, although no live item of the record stands for it."""
    recorded = {item["name"] for item in _live(run, *krun_record.ITEM_TYPES)}
    seen = {entry["name"] for entry in (*report.kept, *report.unexplained)}
    places = [run.repo / ".kata" / "worktrees" / run.dir.name]
    for kind in ("checks", "packages") if packages else ("checks",):
        try:
            places.append(_outside(run, kind))
        except Refusal as refusal:
            if any(item["type"] == "packages" or kind == "checks" for item in _live(run, "packages", "copy")):
                report.add(report.unexplained, kind, refusal.items[0] if refusal.items else kind, refusal.message)
    found = {str(place / name) for place in places for name in _entries(place)}
    own = f"kata/{run.dir.name}/"
    found |= {path for path, facts in worktrees(run.repo).items() if (facts["branch"] or "").startswith(own)}
    for name in sorted(found - recorded - seen):
        if not _PROBE.fullmatch(Path(name).name):
            report.add(report.unexplained, "unknown", name, "it lies in this run's own place, but the record does not name it", kw._size(Path(name)))


def _own_branches(run: Run, known: Mapping[str, str]) -> list[dict]:
    """Every branch of the run. None is deleted. ``merged`` says whether the integration branch contains it."""
    top = known.get(f"refs/heads/{run.record['integration']['branch']}")
    found = []
    for ref, commit in sorted(known.items()):
        if ref.startswith(f"refs/heads/kata/{run.dir.name}/"):
            found.append({"name": ref.removeprefix("refs/heads/"), "commit": commit, "merged": bool(top) and kw._is_ancestor(run.repo, commit, top)})
    return found


def op_sweep(run: Run, args: Namespace) -> OpResult:
    """Removes finished task worktrees, throwaway worktrees and temporary copies. Exits 5 on a leftover that nobody can explain.

    ``data``: ``removed``, ``kept`` and ``unexplained``, each a list of ``{type, name, why, size}`` (bytes); a removed entry
    also has ``undeclared``, the build folders that went with it although no plan names them. ``branches`` lists the run's
    branches. The same is appended to ``<run>/sweep.json``.
    """
    report = Report()
    _sweep(run, report)
    return _finished(run, "sweep", report, {})


def _finished(run: Run, op: str, report: Report, more: dict) -> OpResult:
    data = {"removed": report.removed, "kept": report.kept, "unexplained": report.unexplained, "branches": _own_branches(run, refs(run.repo)), **more}
    _append(run, {"at": run.deps.now().isoformat(), "op": op, **data})
    notes = [report.balance()]
    if report.unexplained:
        notes.append(f"Nobody can explain these leftovers, so they were kept: {', '.join(entry['name'] for entry in report.unexplained)}")
    if more.get("references"):
        notes.append(f"These references changed, and Kata's action log does not say why: {', '.join(entry['name'] for entry in more['references'])}")
    if more.get("safetyCopy") == "kept":
        notes.append(f"The safety copy of the main checkout stays in {run.dir / 'safety'}, because files changed since the run began.")
    if op in ("sweep", "close") and not more.get("incomplete") and _lacks_red_team(run):
        what = ("Say so in your final message, if the build changed code or a contract." if op == "close" else
                "If the build changes code or a contract, start it before you close: krun fingerprint --role red-team. Otherwise say in the closeout why there was none.")
        notes.append(f"No red team has looked at the final result. {what}")
    return OpResult({**data, "commit": None, "files": []}, exit=5 if report.unexplained else 0, notes=tuple(notes))


def _lacks_red_team(run: Run) -> bool:
    """True when the last evaluation that counts gave ``PASS`` or ``UNVERIFIED`` and no red team saw that work as it is now.

    Whether the run needs one is for the conductor.
    """
    known = krun_record._fingerprints(run)
    counted = [place for place, one in enumerate(known) if one["role"] == "evaluator" and (one.get("verdict") or {}).get("verdict") not in (None, "void")]
    if not counted or known[counted[-1]]["verdict"]["verdict"] == "NEEDS_WORK":
        return False
    return not any(one["role"] == "red-team" and one["state"] == "matched" and not _work_since(run, one["commit"]) for one in known[counted[-1] + 1:])


def _work_since(run: Run, commit: str) -> bool:
    """Whether the integration branch got more than documents since ``commit``. Without its commits nobody can say, so yes."""
    done = git(run.repo, "log", "--first-parent", "--format=%(trailers:key=Kata-Kind,valueonly,separator=%x2C)", f"{commit}..{run.record['integration']['commit']}", check=False)
    return done.exit != 0 or any(line not in ("freeze", "closeout") for line in done.out.split("\n")[:-1])


def _append(run: Run, entry: dict) -> None:
    """Add one entry to the list in ``sweep.json``. A damaged file is put aside, never overwritten."""
    try:
        entries = json.loads(read_in(run.dir, "sweep.json"))
        if not isinstance(entries, list):
            raise ValueError("not a list")
    except FileNotFoundError:
        entries = []
    except ValueError:
        patiently(os.replace, run.dir / "sweep.json", run.dir / f"sweep-damaged-{run.deps.token(4)}.json")
        entries = []
    krun_record._write_json(run.dir / "sweep.json", [*entries, entry])


# --------------------------------------------------------------------------- #
# Closing (L6, L15, L19, L28, L34, L46)
# --------------------------------------------------------------------------- #


def op_close(run: Run, args: Namespace) -> OpResult:
    """``[--incomplete]``. The end of a run: ``sweep``, run packages, integration worktree, reference comparison, push
    block, safety copy, lock. The lock is released also when leftovers stay.

    With ``--incomplete`` the run can go on later: the integration worktree, parked work, run packages, push block,
    safety copy and lock stay. Refused without it while a task is ``running``, because its worker could go on writing
    after the lock is gone.

    ``data``: as for ``sweep``, with ``references`` (``{name, before, after, why}`` for each change that the action log does not
    explain), ``pushBlock``, ``safetyCopy`` (``removed``, ``kept`` or ``none``), ``lock`` (``released`` or ``kept``) and ``incomplete``.
    """
    if not args.incomplete:
        busy = [task for task, entry in run.record["tasks"].items() if entry["state"] == "running"
                or (entry.get("parkedFrom") == "running" and entry["attempts"][-1]["stop"] not in krun_record.SETTLED)]
        if busy:
            raise Refusal("still-running", f"these tasks still have a worker: {', '.join(busy)}. Stop them first, or use --incomplete", busy)
        try:
            left = kw.unfinished(run)
        except Refusal as refusal:  # a plan that cannot be read does not keep a run open
            left = [f"unknown, because {refusal.message}"]
        if left:
            done = _close(run, "close", incomplete=False)
            return replace(done, notes=(f"The run ends without all of its planned work. Not merged and checked: {', '.join(left)}. Say so in the closeout.", *done.notes))
    return _close(run, "close", incomplete=args.incomplete)


def op_close_old(run: Run, args: Namespace) -> OpResult:
    """``--operator-confirms ANSWER``. Closes a run whose session is gone, from any session.

    The answer is the operator's word that the old session ended and its programs are gone. If a program may still run,
    nothing changes and the lock stays. Where programs cannot be looked up, the answer alone counts, and ``processCheck``
    says so. ``data``: as for ``close``, with ``processCheck`` and ``confirmed`` (the answer).
    """
    krun_record._quoted(args.operator_confirms)
    how = require_ended(run)
    settle_workers(run, how)
    return _close(run, "close-old", incomplete=False, more={"processCheck": how, "confirmed": args.operator_confirms})


def _close(run: Run, op: str, *, incomplete: bool, more: Mapping | None = None) -> OpResult:
    report = Report()
    _attempt(report, "worktree", "task worktrees", lambda: _sweep(run, report, incomplete=incomplete, closing=not incomplete))
    if not incomplete:
        _attempt(report, "packages", "run packages", lambda: _remove_packages(run, report))
        _attempt(report, "worktree", "integration worktree", lambda: _remove_integration(run, report))
        _attempt(report, "folder", "empty folders", lambda: _remove_empty_places(run))
    references = _attempt(report, "references", "references", lambda: compare_references(run)) or []
    block = (run.record["pushBlock"] or {}).get("state")
    copy = "kept" if os.path.lexists(run.dir / "safety") else "none"
    if not incomplete:
        block = _attempt(report, "hook", "push block", lambda: _remove_push_block(run, report))
        copy = _attempt(report, "safety-copy", run.dir / "safety", lambda: _remove_safety_copy(run, report)) or "kept"
    lock = "kept" if incomplete else "released"
    result = _finished(run, op, report, {"references": references, "pushBlock": block, "safetyCopy": copy, "lock": lock,
                                         "incomplete": incomplete, **(more or {})})
    if not incomplete:
        run.save()
        krun_record.release_lock(run)
        with suppress(OSError, Refusal, tarfile.TarError):  # the run is closed, and its files are complete with or without the archive
            krun_archive.pack(run)
    return result


def _attempt(report: Report, type: str, name: object, act: Callable[[], object]) -> object:
    """Do one step. One that fails is an unexplained leftover, and the others still run, so the lock always goes."""
    try:
        return act()
    except (Refusal, OSError) as error:
        report.add(report.unexplained, type, name, error.message if isinstance(error, Refusal) else str(error))
        return None


def _remove_packages(run: Run, report: Report) -> None:
    """Remove the package sets of this run that no kept worktree links to. Nothing else in the install root is touched."""
    items = _live(run, "packages")
    if not items:
        return
    place = _outside(run, "packages")
    linked = _links_that_stay(run)
    for item in items:
        path = Path(item["name"])
        if path != place and path.parent != place:
            report.add(report.unexplained, "packages", path, "it does not lie in this run's package folder", kw._size(path))
            continue
        users = [tree for tree, targets in linked.items() if targets is None or any(Path(target).is_relative_to(path) for target in targets)]
        if users:
            why = f"kept worktrees link to it: {', '.join(users)}"
            if item["state"] == "created":
                set_item(run, item["id"], "kept", why)
            report.add(report.kept, "packages", path, why, kw._size(path))
            continue
        removed, why, size = _delete_item(run, item, "no kept worktree links to it")
        if removed:
            report.add(report.removed, "packages", path, why, size, undeclared=[])
        else:
            report.add(report.kept, "packages", path, why, size)


def _links_that_stay(run: Run) -> dict[str, list[str] | None]:
    """The link targets of each worktree that stays after this close. None where the record does not know them."""
    maps, found = run.record["packages"]["links"], {}
    for item in _live(run, "links"):
        tree = item["name"]
        if os.path.lexists(tree) and not (tree == run.record["integration"]["path"] and _integration_goes(run)):
            found[tree] = list(maps[tree].values()) if tree in maps else None
    return found


def _integration_item(run: Run) -> dict | None:
    path = run.record["integration"]["path"]
    return next((item for item in _live(run, "worktree") if path and item["name"] == path), None)


def _integration_goes(run: Run) -> bool:
    """True when nothing speaks against removing the integration worktree, which comes after the packages."""
    item = _integration_item(run)
    try:
        return item is not None and not kw._reasons_to_keep(run, item, Path(item["name"]))[0]
    except (Refusal, OSError):
        return False


def _remove_integration(run: Run, report: Report) -> None:
    """The integration worktree goes last (L19). Its branch stays, and its own files go to the record."""
    item = _integration_item(run)
    if item is not None:
        half = is_half_removed(item, worktrees(run.repo))
        _note_worktree(run, report, item, finish(run, item) if half else kw.remove(run, item), shrink=True, closing=True)


def _remove_empty_places(run: Run) -> None:
    """Remove the run's own folders where nothing is left in them, and the project's folder above it in the install root."""
    folders = [(run.repo / ".kata" / "worktrees" / run.dir.name, 1)]
    for kind in ("checks", "packages"):
        try:
            folders.append((_outside(run, kind), 2))
        except Refusal:  # then nothing of this run was made there
            continue
    for folder, levels in folders:
        for level in (folder, folder.parent)[:levels]:
            try:
                remove_in(level.parent, level.name)
            except FileNotFoundError:
                continue
            except (Refusal, OSError):  # it is not empty: what the run left there has its own entry
                break


def _remove_push_block(run: Run, report: Report) -> str | None:
    """Remove the push block if it is still Kata's own. Without an entry in the record a stopped ``begin`` may have left one."""
    state = run.record["pushBlock"]
    if state is None:
        planned = krun_pushblock.planned(run.repo, run.dir.name)
        if not krun_pushblock._unchanged(run.repo, planned):
            return None
        state = planned
    word = krun_pushblock.remove(run.repo, state)
    run.record["pushBlock"] = {**state, "state": word}
    why = "it is no longer what Kata installed, so it was left in place"
    if word == "no longer active":
        report.add(report.kept, "hook", state["path"], why)
    for item in _live(run, "hook"):
        if word == "removed":
            set_item(run, item["id"], "removing")
            set_item(run, item["id"], "removed")
        elif item["state"] == "created":
            set_item(run, item["id"], "kept", why)
    return word


def _remove_safety_copy(run: Run, report: Report) -> str:
    """Remove the copy of the operator's files only if ``<main>`` still holds each of them unchanged (L15)."""
    folder = run.dir / "safety"
    if not os.path.lexists(folder):
        return "none"
    try:
        changed = krun_fingerprint.changed_since_copy(run)
        why = f"files changed since the run began: {kw._listed(changed)}" if changed else ""
    except FileNotFoundError:
        why = "it has no manifest, so nobody can compare it"
    if not why and (left := kw._delete_all(run.dir, "safety")):
        why = f"{left[0]} could not be deleted"
    if why:
        report.add(report.kept, "safety-copy", folder, why, kw._size(folder))
        return "kept"
    return "removed"


# --------------------------------------------------------------------------- #
# References (L46)
# --------------------------------------------------------------------------- #


def compare_references(run: Run) -> list[dict]:
    """Each branch, tag and remote-tracking change since the start that the action log does not explain.

    The log explains a commit on one of the run's branches. Kata changes no other reference, so every other change is
    named, also the operator's own. A Claude Code worker commits by itself, so its own branch may be anywhere.
    """
    before = {name: commit for name, commit in run.record["refsAtStart"].items() if name.startswith(_WATCHED)}
    now = {name: commit for name, commit in refs(run.repo).items() if name.startswith(_WATCHED)}
    logged, own = _logged_commits(run), _expected(run)
    found = []
    for name in sorted({*before, *now, *own}):
        old, new = before.get(name), now.get(name)
        why = "it changed"
        if name in own:
            start, tip = own[name]
            if new is None:
                if not any(item["name"] == name.removeprefix("refs/heads/") for item in _live(run, "branch")):
                    continue  # it was never made
                why = "a branch of this run is gone"
            elif tip is None or (new == tip and (new == start or new in logged)):
                continue
            else:
                why = "no logged command made this commit"
        elif old == new:
            continue
        elif old is None or new is None:
            why = "it is new" if old is None else "it is gone"
        found.append({"name": name, "before": old, "after": new, "why": why})
    return found


def _expected(run: Run) -> dict[str, tuple[str | None, str | None]]:
    """For each branch of the run: where it began, and the commit that the record names. None: its worker decides."""
    known = run.record["integration"]
    start = run.record["start"]["commit"]
    found = {f"refs/heads/{known['branch']}": (start, known["commit"] or start)}
    for entry in run.record["tasks"].values():
        for attempt in entry["attempts"]:
            tip = None if attempt["worker"] == "claude-native" else attempt["tip"] or attempt["base"]
            found[f"refs/heads/{attempt['branch']}"] = (attempt["base"], tip)
    return found


def _logged_commits(run: Run) -> set[str]:
    """Every commit that the action log names. A damaged line explains nothing."""
    try:
        lines = read_in(run.dir, "actions.jsonl").splitlines()
    except FileNotFoundError:
        return set()
    found = set()
    for line in lines:
        try:
            action = json.loads(line)
        except ValueError:
            continue
        if isinstance(action, dict) and isinstance(action.get("commit"), str):
            found.add(action["commit"])
    return found
