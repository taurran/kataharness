"""krun_fingerprint.py - fingerprints of a run, the evidence copy, and the operator's main checkout.

A role that must not write (evaluator, red-team, researcher and others) can still write. So Kata measures before it
starts and after it ends, and compares. That detects a change; it does not stop one. An edit inside an installed
package and a file that Git ignores are not detected.

**Fingerprints (L18).** ``take`` stores a "before" value, ``compare`` looks again and changes nothing. ``settle``
compares, saves the difference and closes the fingerprint; only ``op_fingerprint --compare`` and ``op_verdict`` call
it. ``void`` closes one that an ended session left open (``resume``). After a void verdict of a judge the caller restores the
integration worktree first and then calls ``restore_evidence``, which confirms both.

**The main checkout (L15).** ``begin`` uses it like this, and raises the two questions itself::

    state = measure_main(repo)                  # before there is a run; writes nothing
    if state.too_large and not accepted:        # over 200 MB; state.size is the size to name
        raise Question("copy-size", ...)
    if state.uncovered and not accepted:        # what the copy cannot hold; items=state.uncovered
        raise Question("uncovered-folder", ...)
    with create_run(...) as run:
        copy_main(run, state)                   # fills <run>/safety/ and record["main"], and saves

``copy_main`` removes its own files when it fails, for example on a full disk; ``begin`` then undoes the rest.

**An entry** is ``"100644 <sha256>"``, ``"100755 <sha256>"``, ``"120000 <target>"`` for a link, ``"deleted"``, or ``"special"`` for
anything else, such as a socket. Every read in a project goes through ``krun_env.read_in``, which follows no link.

Contract: DESIGN L5 (``inputs/``, ``safety/``, ``diffs/``), L15, L18, L20, L33.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
from argparse import Namespace
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import NamedTuple

import krun_env
import krun_git
import krun_plan
import krun_record
from fs_atomic import atomic_write_text
from krun_env import OpResult, Refusal
from krun_record import CONFIG_INPUT, INTENT_INPUT, PLAN_INPUT, Run

# --------------------------------------------------------------------------- #
# What the callers get
# --------------------------------------------------------------------------- #

#: The roles that judge. While one of their fingerprints is open nothing is committed or merged, and only they
#: have a copy of the evidence. Every other role may overlap Kata's own merges (L18, D6).
JUDGES = ("evaluator", "red-team")

#: Other roles that L18 names. Any further no-write role is accepted too.
_ROLES = (*JUDGES, "slop-check", "researcher", "design", "review")

#: A safety copy above this many bytes needs the operator's answer (L15).
COPY_LIMIT = 200_000_000


@dataclass(frozen=True)
class MainState:
    """``<main>`` as ``measure_main`` saw it.

    ``files`` maps each changed or untracked file, and every file of a submodule or nested repository, to its entry.
    ``uncovered`` names what the copy cannot hold: a folder or file that cannot be read, and a nested repository that Git
    cannot list safely. ``copies`` are the files to copy, ``size`` their size in bytes.
    """

    path: str
    branch: str | None
    commit: str
    files: dict[str, str]
    uncovered: tuple[str, ...]
    copies: tuple[str, ...]
    size: int

    @property
    def too_large(self) -> bool:
        """True when ``begin`` must ask (``copy-size``)."""
        return self.size > COPY_LIMIT


@dataclass(frozen=True)
class Difference:
    """What differs from the recorded state. Empty ``files`` means nothing does.

    ``sha256`` binds the names and their entries before and after, so one more edit gives another hash. The
    operator accepts exactly this difference with ``--shown <sha256>``. ``notes`` are only reported (``STEERING.md``).
    """

    files: tuple[str, ...]
    sha256: str
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class Comparison:
    """A fingerprint against the present state.

    ``matched`` is false when ``integration``, ``evidence`` or ``inputs`` changed: the result does not count. ``changed`` maps
    each part that changed to names; ``main`` and ``kept`` are only reported. A name in round brackets is not a file:
    ``(commit)``, ``(index)``, or why the part could not be measured. ``inputs`` is the difference that ``accept-inputs`` accepts.
    ``then`` says what follows:

    - ``accept``: nothing changed that counts, use the result;
    - ``again``: discard the result, restore, and start the role once more with a new fingerprint;
    - ``operator``: an input changed. No automatic retry: the operator restores it or accepts it;
    - ``stop``: a judge's second mismatch in a row. The run stops until the operator answers;
    - ``park``: another role's second mismatch in a row. Its task is parked and the run goes on.
    """

    id: int
    role: str
    matched: bool
    changed: dict[str, list[str]]
    then: str
    inputs: Difference
    notes: tuple[str, ...] = ()


# --------------------------------------------------------------------------- #
# Hashes and entries
# --------------------------------------------------------------------------- #

DELETED = "deleted"
SPECIAL = "special"
UNREADABLE = "unreadable"

#: A name with what it was before and what it is now. None: it was, or is, not there.
Changes = dict[str, tuple[str | None, str | None]]


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _digest(items: Iterable[str]) -> str:
    """SHA-256 over length-prefixed items, in the order given."""
    found = hashlib.sha256()
    for item in items:
        data = item.encode("utf-8", "surrogateescape")
        found.update(f"{len(data)}:".encode("ascii"))
        found.update(data)
    return found.hexdigest()


def _entry(root: Path, rel: str) -> str | None:
    """The entry of a file or link below ``root``. None for nothing, a folder, or a name behind a link."""
    try:
        data = krun_env.read_in(root, rel)
    except FileNotFoundError:
        return None
    except Refusal as refusal:
        if refusal.code == "not-a-folder":
            return None
        if refusal.code == "not-a-file":
            return None if (root / rel).is_dir() else SPECIAL
        if refusal.code == "link-in-path":
            return _link_entry(root / rel)
        raise
    runs = os.name != "nt" and os.lstat(root / rel).st_mode & stat.S_IXUSR
    return f"{'100755' if runs else '100644'} {_sha(data)}"


def _link_entry(path: Path) -> str | None:
    if os.path.realpath(path.parent) != str(path.parent):  # a folder above is the link, and is listed itself
        return None
    return f"120000 {os.readlink(path)}"


def _is_file(entry: str | None) -> bool:
    return entry is not None and entry.startswith("100")


def _changes(before: Mapping[str, str], after: Mapping[str, str]) -> Changes:
    return {name: (before.get(name), after.get(name)) for name in sorted({*before, *after})
            if before.get(name) != after.get(name)}


def _difference(changes: Changes, notes: Iterable[str] = ()) -> Difference:
    items = [part for name in sorted(changes) for part in (name, *(value or "none" for value in changes[name]))]
    return Difference(tuple(sorted(changes)), _digest(items), tuple(notes))


# --------------------------------------------------------------------------- #
# Looking at a checkout
# --------------------------------------------------------------------------- #

STEERING = "STEERING.md"

#: Kata's own generated files at the top of a checkout. They are never committed and are no change (D20).
_GENERATED = ("kata.graph.json",)

#: Lockfiles of package managers, by name, in any folder (L18, part ``inputs``).
LOCKFILES = frozenset({
    "package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "yarn.lock", "bun.lock", "bun.lockb", "deno.lock",
    "uv.lock", "poetry.lock", "pdm.lock", "Pipfile.lock", "pylock.toml", "Cargo.lock", "go.sum", "Gemfile.lock",
    "composer.lock", "packages.lock.json", "gradle.lockfile", "mix.lock", "pubspec.lock", "Podfile.lock", "Package.resolved",
    "flake.lock",
})


def _is_lockfile(rel: str) -> bool:
    return PurePosixPath(rel).name in LOCKFILES


def _names(listing: str) -> list[str]:
    return [name for name in listing.split("\0") if name]


def _is_kata(rel: str) -> bool:
    return rel.split("/", 1)[0] == ".kata"


def _is_plain_folder(path: Path) -> bool:
    return path.is_dir() and not path.is_symlink() and not path.is_junction()


class _Checkout(NamedTuple):
    """What Git lists in one checkout. ``others`` are files that are untracked, not ignored and not rebuildable."""

    index: str              # digest of every index entry with its flags, not of the index file, which a mere look rewrites
    tracked: list[str]
    submodules: list[str]
    unwatched: dict[str, str]  # marked "assume unchanged" or "skip worktree" (tag S or s), so that Git would not report a change
    others: list[str]
    nested: list[str]       # untracked repositories


def _checkout(repo: Path, worktree: Path | None, extra: Iterable[str]) -> _Checkout:
    lines = _names(krun_git.git(repo, "ls-files", "--stage", "-v", "-z", worktree=worktree).out)
    tracked, submodules, unwatched = set(), set(), {}
    for line in lines:
        facts, _, name = line.partition("\t")
        tag, mode = facts.split(" ")[:2]
        (submodules if mode == "160000" else tracked).add(name)
        if tag.islower() or tag == "S":
            unwatched[name] = tag
    untracked = _names(krun_git.git(repo, "ls-files", "--others", "--exclude-standard", "-z", worktree=worktree).out)
    kept = _without_rebuildable(worktree or repo, untracked, tracked | submodules, tuple(extra))
    return _Checkout(
        _digest(lines), sorted(tracked), sorted(submodules), unwatched,
        [name for name in kept if not name.endswith("/")], [name.rstrip("/") for name in kept if name.endswith("/")],
    )


def _is_rebuildable(folder: str, root: Path, extra: tuple[str, ...]) -> bool:
    """L20 for a folder that Git does not ignore, or that is looked at without Git."""
    try:
        return krun_env.is_rebuildable(folder, root, ignored=(), extra=extra)
    except OSError:  # it cannot be read, so nobody knows; it is then named as unreadable
        return False


def _without_rebuildable(root: Path, untracked: list[str], tracked: set[str], extra: tuple[str, ...]) -> list[str]:
    """Leave out what lies in a rebuildable folder of L20. A folder that also holds tracked files is not one."""
    holds_tracked = {parent.as_posix() for name in tracked for parent in PurePosixPath(name).parents}
    known: dict[str, bool] = {}

    def left_out(name: str) -> bool:
        folders = [parent.as_posix() for parent in reversed(PurePosixPath(name).parents) if parent.name]
        if name.endswith("/"):
            folders.append(name.rstrip("/"))
        for folder in folders:
            if folder not in known:
                known[folder] = _is_rebuildable(folder, root, extra)
            if known[folder]:
                return folder not in holds_tracked
        return False

    return [name for name in untracked if not left_out(name)]


def _walk(root: Path, rel: str = "", skip: Callable[[str], bool] = lambda folder: False) -> tuple[list[str], list[str]]:
    """Every file and link below ``root / rel``, and every folder that cannot be read. Without Git; follows no link.

    Names are relative to ``root``. ``.git`` is left out at every level, and so is a folder that ``skip`` names.
    """
    files, unreadable, waiting = [], [], [rel]
    while waiting:
        folder = waiting.pop()
        try:
            with os.scandir(root / folder) as listing:
                entries = list(listing)
        except FileNotFoundError:
            continue
        except OSError:
            unreadable.append(folder)
            continue
        for entry in entries:
            name = f"{folder}/{entry.name}" if folder else entry.name
            if entry.name == ".git":
                continue
            if not entry.is_dir(follow_symlinks=False) or entry.is_junction():
                files.append(name)
            elif not skip(name):
                waiting.append(name)
    return sorted(files), sorted(unreadable)


# --------------------------------------------------------------------------- #
# The operator's main checkout (L15)
# --------------------------------------------------------------------------- #


class _Main(NamedTuple):
    files: dict[str, str]
    uncovered: list[str]
    listed: set[str]        # what is changed or untracked in <main> itself
    repositories: list[str]  # submodules and nested repositories
    lockfiles: list[str]


def _look_at_main(repo: Path, commit: str, own: set[str], extra: Iterable[str]) -> _Main:
    """The state of ``<main>`` relative to ``commit``. A later commit of the operator's own edits changes nothing.

    Git lists what is changed in ``<main>`` itself. A submodule or nested repository is hashed file by file, without Git
    and so without its settings; that includes files that it ignores. ``own`` holds the run's own folders.
    """
    extra = tuple(extra)
    found = _checkout(repo, None, extra)
    repositories = [name for name in (*found.submodules, *found.nested) if str(repo / name) not in own and not _is_kata(name)]
    changed = set(_names(krun_git.git(repo, "diff", "--name-only", "-z", commit).out)) - {*found.submodules}
    changed |= _overlooked(repo, commit, found.unwatched)
    listed = {name for name in (*changed, *found.others) if not _is_kata(name)}
    listed -= {name for name in _GENERATED if name not in found.tracked}
    folders = [name for name in repositories if _is_plain_folder(repo / name)]
    listed |= {name for name in repositories if name not in folders and os.path.lexists(repo / name)}

    def rebuildable(folder: str) -> bool:
        return _is_rebuildable(folder, repo, extra)

    names, uncovered = {*listed, STEERING}, set()
    for folder in folders:
        inside, unreadable = _walk(repo, folder, rebuildable)
        names.update(inside)
        uncovered.update(unreadable)
    uncovered.update(_unreadable_folders(repo, {*own, *(str(repo / name) for name in folders)}, rebuildable))
    files = {}
    for name in sorted(names):
        try:
            entry = _entry(repo, name)
        except OSError:
            uncovered.add(name)
            continue
        if entry is not None:
            files[name] = entry
        elif name in changed:
            files[name] = DELETED
    lockfiles = sorted(name for name in {*found.tracked, *names} if _is_lockfile(name))
    return _Main(files, sorted(uncovered), listed, folders, lockfiles)


def _overlooked(repo: Path, commit: str, marked: Mapping[str, str]) -> set[str]:
    """Files that differ from ``commit`` although Git was told not to look. A missing one that is marked "skip worktree" does not."""
    if not marked:
        return set()
    listing = _names(krun_git.git(repo, "ls-tree", "-r", "-z", commit).out)
    known = {name: facts.split(" ")[2] for facts, _, name in (line.partition("\t") for line in listing)}
    found = set()
    for name, tag in marked.items():
        path = repo / name
        if not os.path.lexists(path):
            now = known.get(name) if tag in "Ss" else None
        elif path.is_symlink():
            now = krun_git.git(repo, "hash-object", "--stdin", stdin=os.fsencode(os.readlink(path))).out.strip()
        else:
            now = krun_git.git(repo, "hash-object", "--", name, check=False).out.strip()  # empty for a folder or an unreadable file
        if now != known.get(name):
            found.add(name)
    return found


def _unreadable_folders(repo: Path, skip: set[str], rebuildable: Callable[[str], bool]) -> list[str]:
    """Folders of ``<main>`` that Git passes over in silence, because it cannot read them. Ignored ones do not count."""
    listing = krun_git.git(repo, "ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "-z").out
    ignored = {name.rstrip("/") for name in _names(listing)}
    return _walk(repo, "", lambda folder: folder in ignored or folder == ".kata" or str(repo / folder) in skip or rebuildable(folder))[1]


def measure_main(repo: str | os.PathLike[str]) -> MainState:
    """Look at ``<main>`` before the run starts. Writes nothing. See the top of this file for how ``begin`` uses it.

    Only here Git also runs in submodules and nested repositories, to find what is changed there. One whose settings
    could run a program, or that Git cannot read, is named in ``uncovered``; its files are still hashed.
    """
    top = Path(os.path.realpath(repo))
    commit = krun_git.git(top, "rev-parse", "--verify", "HEAD^{commit}").out.strip()
    branch = krun_git.git(top, "symbolic-ref", "--short", "-q", "HEAD", check=False).out.strip() or None
    found = _look_at_main(top, commit, set(), _live_rebuildable(top))
    wanted, uncovered = set(found.listed), set(found.uncovered)
    for folder in found.repositories:
        _add_changed(top, folder, wanted, uncovered)
    copies = sorted(name for name in wanted if _is_file(found.files.get(name)))
    size = sum(os.lstat(top / name).st_size for name in copies)
    return MainState(str(top), branch, commit, found.files, tuple(sorted(uncovered)), tuple(copies), size)


def _live_rebuildable(repo: Path) -> list[str]:
    """``rebuildable`` of the ``kata.config`` that ``begin`` is about to copy."""
    try:
        value = json.loads(krun_env.read_in(repo, CONFIG_INPUT))
    except FileNotFoundError:
        return []
    except ValueError as error:
        raise Refusal("bad-config", f"kata.config cannot be used: {error}", (CONFIG_INPUT,)) from error
    names = value.get("rebuildable", []) if isinstance(value, dict) else None
    if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
        raise Refusal("bad-config", "rebuildable in kata.config must be a list of folder names", (CONFIG_INPUT,))
    return names


def _add_changed(top: Path, folder: str, wanted: set[str], uncovered: set[str]) -> None:
    """Add the changed and untracked files of the repository at ``top / folder``, and of those inside it."""
    here = top / folder
    if not os.path.lexists(here / ".git"):  # an empty submodule: whatever lies there is no repository's
        wanted.update(_walk(top, folder)[0])
        return
    try:
        if krun_git.vet_settings(here, None):
            uncovered.add(folder)
            return
        found = _checkout(here, None, ())
        started = krun_git.git(here, "rev-parse", "--verify", "-q", "HEAD^{commit}", check=False).exit == 0
        changed = _names(krun_git.git(here, "diff", "--name-only", "-z", "HEAD").out) if started else found.tracked
    except (Refusal, OSError):
        uncovered.add(folder)
        return
    inner = [*found.submodules, *found.nested]
    wanted.update(f"{folder}/{name}" for name in {*changed, *found.others} - {*inner})
    for name in inner:
        if _is_plain_folder(here / name):
            _add_changed(top, f"{folder}/{name}", wanted, uncovered)


def copy_main(run: Run, state: MainState) -> None:
    """Copy ``state.copies`` to ``<run>/safety/files/``, write its manifest, and record the state in ``record["main"]``.

    Refuses when a file is no longer what was measured. After any failure nothing of the copy is left.
    """
    safety = run.dir / "safety"
    if os.path.lexists(safety):
        raise Refusal("copy-exists", "this run already has its safety copy", (str(safety),))
    top = Path(state.path)
    try:
        safety.mkdir(mode=0o700)  # an operator's private file stays private
        for name in state.copies:
            data = krun_env.read_in(top, name)
            if _sha(data) != state.files[name].split(" ", 1)[1]:
                raise Refusal("main-changed", f"{name} was edited while it was copied. Start again.", (name,))
            krun_env.write_in(safety, f"files/{name}", data, new=True)
        copied = {name: state.files[name] for name in state.copies}
        _write_json(safety / "manifest.json", {"schema": 1, "takenAt": _now(run), "main": state.path, "commit": state.commit, "files": copied})
        run.record["main"] = {"path": state.path, "branch": state.branch, "commit": state.commit, "files": dict(state.files),
                              "uncovered": list(state.uncovered)}
        run.save()
    except OSError as error:
        shutil.rmtree(safety, ignore_errors=True)
        raise Refusal("copy-failed", f"the safety copy could not be made: {error.strerror or error}") from error
    except BaseException:
        shutil.rmtree(safety, ignore_errors=True)
        raise


def changed_since_copy(run: Run) -> list[str]:
    """The copied files that ``<main>`` no longer holds unchanged. Closeout removes the copy only when there is none (L15)."""
    manifest = _read_json(run, "safety/manifest.json")
    return [name for name, entry in sorted(manifest["files"].items()) if _entry_or_unreadable(run.repo, name) != entry]


def _entry_or_unreadable(root: Path, name: str) -> str | None:
    try:
        return _entry(root, name)
    except OSError:
        return UNREADABLE


def _extra(run: Run) -> list[str]:
    """The folder names that the run's ``kata.config`` adds to L20's rebuildable ones."""
    return krun_record.config(run).get("rebuildable", [])


def _main_now(run: Run) -> _Main:
    own = {run.record["integration"]["path"]}
    own.update(attempt["path"] for task in run.record["tasks"].values() for attempt in task["attempts"])
    own.update(item["name"] for item in run.record["items"] if item["type"] in ("worktree", "copy"))
    return _look_at_main(run.repo, run.record["main"]["commit"], {path for path in own if path}, _extra(run))


def _documents(run: Run) -> dict[str, str]:
    """The operator's documents in ``<main>``, each with the name of its copy in ``<run>/inputs/``.

    The plan of a later sprint never lies in ``<main>``, and the first one no longer counts then.
    """
    found = {INTENT_INPUT: INTENT_INPUT, CONFIG_INPUT: CONFIG_INPUT}
    if run.record["plan"]["path"] and not run.record["earlierPlans"] and os.path.lexists(run.dir / "inputs" / PLAN_INPUT):
        found[run.record["plan"]["path"]] = PLAN_INPUT
    return found


def _content(root: Path, rel: str) -> str | None:
    """The hash of a plain file, None when there is none, or the entry of what is there instead."""
    entry = _entry_or_unreadable(root, rel)
    return entry.split(" ", 1)[1] if _is_file(entry) else entry


def _main_changes(run: Run, now: _Main) -> tuple[Changes, list[str]]:
    """How ``<main>`` differs from its recorded state, and what is only reported."""
    known = run.record["main"]
    changes = _changes(known["files"], now.files)
    for name in now.uncovered:
        if name not in known["uncovered"]:
            changes[name] = (known["files"].get(name), UNREADABLE)
    notes = [f"{STEERING} changed. It is not an answer, an approval or a waiver."] if changes.pop(STEERING, None) else []
    first = {run.record["earlierPlans"][0]["path"]: PLAN_INPUT} if run.record["earlierPlans"] else {}
    for name, copy in {**_documents(run), **first}.items():  # the run already works with this content, or did in its first sprint
        if name in changes and _content(run.repo, name) == _content(run.dir / "inputs", copy):
            del changes[name]
    return changes, notes


def _input_changes(run: Run, main_changes: Changes) -> Changes:
    """The documents against the run's copies, and the lockfiles of ``<main>`` against its recorded state."""
    changes = {}
    for name, copy in _documents(run).items():
        ours, live = _content(run.dir / "inputs", copy), _content(run.repo, name)
        if ours != live:
            changes[name] = (ours, live)
    changes.update({name: pair for name, pair in main_changes.items() if _is_lockfile(name)})
    return changes


def compare_main(run: Run) -> Difference:
    """``<main>`` against its recorded state (L15). Changes nothing.

    ``STEERING.md`` and ``.kata/`` are left out; a change to ``STEERING.md`` is in ``notes``. When a caller stops a task for a
    difference and nobody can answer, ``accept_main(run, difference.sha256)`` makes the new state the comparison point.
    """
    return _difference(*_main_changes(run, _main_now(run)))


def compare_inputs(run: Run) -> Difference:
    """``INTENT.md``, ``kata.config`` and the plan in ``<main>`` against ``<run>/inputs/``, and the lockfiles of ``<main>``
    against its recorded state. Changes nothing."""
    return _difference(_input_changes(run, _main_changes(run, _main_now(run))[0]))


def _refuse_other_than(shown: str | None, difference: Difference) -> None:
    """Refuse unless ``shown`` is the hash of this difference, which the operator saw."""
    if not difference.files:
        raise Refusal("no-difference", "nothing differs, so there is nothing to accept")
    if shown != difference.sha256:
        why = "the operator has to see the difference first" if not shown else "this is not the difference that the operator saw"
        raise Refusal("difference-changed", f"{why}. It is now: {', '.join(difference.files)}. Its hash is {difference.sha256}",
                      difference.files)


def accept_main(run: Run, shown: str | None) -> None:
    """Make the present state of ``<main>`` the recorded one, if ``shown`` is the hash of the present difference.

    The safety copy stays as it was at the start, and so does what is known of ``STEERING.md``.
    """
    now = _main_now(run)
    _refuse_other_than(shown, _difference(*_main_changes(run, now)))
    known = run.record["main"]
    steering = {STEERING: known["files"][STEERING]} if STEERING in known["files"] else {}
    known["files"] = {**{name: entry for name, entry in now.files.items() if name != STEERING}, **steering}
    known["uncovered"] = now.uncovered
    run.save()


def accept_inputs(run: Run, shown: str | None) -> None:
    """Take over the changed inputs, if ``shown`` is the hash of the present difference.

    Each old copy stays in ``inputs/`` as ``<name>.before-<n>``. The recorded hashes follow: ``plan.sha256``, and the inputs in
    ``main.files``. A ``kata.config`` or plan that cannot be used is refused. Tasks and checks still read the plan from its commit.
    Before the freeze commit an accepted plan or ``kata.config`` needs ``start-checks`` again.
    """
    now = _main_now(run)
    changes = _input_changes(run, _main_changes(run, now)[0])
    difference = _difference(changes)
    _refuse_other_than(shown, difference)
    fresh: dict[str, bytes | None] = {}
    for name, copy in _documents(run).items():
        if name not in changes:
            continue
        fresh[copy] = krun_env.read_in(run.repo, name) if changes[name][1] is not None else None
        if fresh[copy] is not None and _sha(fresh[copy]) != changes[name][1]:
            raise Refusal("difference-changed", f"{name} was edited just now. Compare again.", (name,))
    if fresh.get(CONFIG_INPUT) is not None:
        _check_config(run, fresh[CONFIG_INPUT])
    plan = run.record["plan"]
    if PLAN_INPUT in fresh:
        if fresh[PLAN_INPUT] is None:
            raise Refusal("no-plan", f"{plan['path']} is gone. A run cannot go on without its plan.", (plan["path"],))
        text = fresh[PLAN_INPUT].decode("utf-8", "surrogateescape")
        parsed = krun_plan.parse_plan(text, plan["path"], plan["commit"], codex_builds=run.record["codexBuilds"])
    for copy in fresh:
        _keep_old(run, copy)
    if PLAN_INPUT in fresh:
        plan["sha256"] = parsed.sha256
    files = run.record["main"]["files"]
    for name in changes:
        if name in now.files:
            files[name] = now.files[name]
        else:
            files.pop(name, None)
    if not plan["commit"] and fresh.keys() & {CONFIG_INPUT, PLAN_INPUT}:
        run.record["startingCheck"]["done"] = False  # start-checks has not looked at these versions
    run.save()  # first, so that after a crash the difference is still there and can be accepted again
    for copy, data in fresh.items():
        if data is None:
            krun_env.remove_in(run.dir, f"inputs/{copy}")
        else:
            krun_env.write_in(run.dir, f"inputs/{copy}", data)


def _check_config(run: Run, data: bytes) -> None:
    """Refuse a ``kata.config`` that no operation could read afterwards."""
    trial = run.dir / "inputs-trial"
    krun_env.write_in(trial.parent, f"{trial.name}/inputs/{CONFIG_INPUT}", data)
    try:
        krun_record.config(replace(run, dir=trial))
    finally:
        shutil.rmtree(trial)


def _keep_old(run: Run, copy: str) -> None:
    folder = run.dir / "inputs"
    if not os.path.lexists(folder / copy):
        return
    number = 1
    while os.path.lexists(folder / f"{copy}.before-{number}"):
        number += 1
    krun_env.write_in(folder, f"{copy}.before-{number}", krun_env.read_in(folder, copy), new=True)


# --------------------------------------------------------------------------- #
# The parts of a fingerprint (L18)
# --------------------------------------------------------------------------- #

PARTS = ("integration", "evidence", "inputs", "main", "kept")

#: The parts whose change makes a result void and lets the role start once more.
_RETRIED = ("integration", "evidence")

EVIDENCE_FILES = ("RESULT.json", "footprint.json", "mutation.json", "concurrency.json", "iac.json", "contract-gate.json")
_EVIDENCE_FOLDER = "evidence"

_COMMIT, _INDEX = "(commit)", "(index)"


class _Integration(NamedTuple):
    head: str
    part: dict       # {"index", "files", "submodules", "links"} as in L18
    found: _Checkout


def _integration_path(run: Run) -> Path:
    path = run.record["integration"]["path"]
    if not path:
        raise Refusal("no-integration", "this run has no integration worktree yet")
    return Path(path)


def _look_at_integration(run: Run, extra: Iterable[str]) -> _Integration:
    """Measure the integration worktree. Every tracked file is hashed; Git's own idea of "unchanged" is not used for that."""
    path, known = _integration_path(run), run.record["integration"]
    tree = _names(krun_git.git(run.repo, "ls-tree", "-r", "-z", known["commit"]).out)
    base = [line.partition("\t")[2] for line in tree if line.startswith("160000 ")]
    krun_git.match_worktree(run.repo, path, known["branch"])
    krun_git.scan_nested(path, base)
    found = _checkout(run.repo, path, extra)
    head = krun_git.git(run.repo, "rev-parse", "--verify", "HEAD^{commit}", worktree=path).out.strip()
    others = _worktree_others(found)
    files = {name: _entry(path, name) or DELETED for name in (*found.tracked, *others)}
    submodules = {name: krun_git.submodule_files(path, [name]) for name in sorted({*base, *found.submodules})}
    links = {rel: _link_target(path / rel) for rel in _recorded_links(run)}
    return _Integration(head, {"index": found.index, "files": files, "submodules": submodules, "links": links}, found)


def _unclean(run: Run, seen: _Integration) -> list[str]:
    """What in the integration worktree is not in its commit, and what Git was told not to watch."""
    path = _integration_path(run)
    staged = _names(krun_git.git(run.repo, "diff-index", "--cached", "--name-only", "-z", seen.head, worktree=path).out)
    unstaged = _names(krun_git.git(run.repo, "diff", "--name-only", "-z", worktree=path).out)
    inside = [name for names in seen.part["submodules"].values() for name in names]
    return sorted({*staged, *unstaged, *seen.found.unwatched, *_worktree_others(seen.found), *inside})


def _worktree_others(found: _Checkout) -> list[str]:
    return [name for name in found.others if not _is_kata(name) and name not in _GENERATED]


def _recorded_links(run: Run) -> dict[str, str]:
    """The package links that Kata made in the integration worktree, each with its target."""
    links = run.record["packages"]["links"].get(run.record["integration"]["path"], {})
    return {rel: _plain_target(target) for rel, target in links.items()}


def _link_target(path: Path) -> str:
    """Where a link leads, or a word that no recorded target can be."""
    if os.path.realpath(path.parent) != str(path.parent):
        return "not a link"
    try:
        return _plain_target(os.readlink(path))
    except OSError:
        return "not a link"


def _plain_target(target: str) -> str:
    return os.path.normcase(target.removeprefix("\\\\?\\"))


def _look_at_evidence(run: Run) -> dict[str, str]:
    """The evidence in the integration worktree's ``.kata/``, by its path below that folder. Anything but a plain file shows as its entry."""
    top = _integration_path(run)
    kata = top / ".kata"
    if not os.path.lexists(kata):
        return {}
    if not _is_plain_folder(kata):
        raise Refusal("link-in-path", f"{kata} is not a plain folder", (".kata",))
    names = [name for name in EVIDENCE_FILES if os.path.lexists(kata / name)]
    if _is_plain_folder(kata / _EVIDENCE_FOLDER):
        inside, unreadable = _walk(kata, _EVIDENCE_FOLDER)
        names += [*inside, *unreadable]
    elif os.path.lexists(kata / _EVIDENCE_FOLDER):
        names.append(_EVIDENCE_FOLDER)
    return {name: _content(kata, name) or "a folder" for name in sorted(names)}


def _look_at_kept(run: Run, extra: Iterable[str]) -> dict[str, dict[str, str]]:
    """Every task worktree that still exists and that no worker uses now, as ``<task>#<n>``."""
    found = {}
    for task, entry in sorted(run.record["tasks"].items()):
        for attempt in entry["attempts"]:
            at_work = entry["state"] == "running" and attempt is entry["attempts"][-1]
            if not at_work and _is_plain_folder(Path(attempt["path"])):
                found[f"{task}#{attempt['n']}"] = _task_files(run, Path(attempt["path"]), attempt["branch"], tuple(extra))
    return found


def _task_files(run: Run, path: Path, branch: str, extra: tuple[str, ...]) -> dict[str, str]:
    """The files of one task worktree. Where Git may not be used, every file that is not rebuildable."""
    try:
        krun_git.match_worktree(run.repo, path, branch)
        krun_git.scan_nested(path)
        found = _checkout(run.repo, path, extra)
        names = [*found.tracked, *_worktree_others(found)]
    except Refusal:
        names = _walk(path, "", lambda folder: folder == ".kata" or _is_rebuildable(folder, path, extra))[0]
    entries = {name: _entry_or_unreadable(path, name) for name in names}
    return {name: entry for name, entry in entries.items() if entry is not None}


# --------------------------------------------------------------------------- #
# The fingerprint file
# --------------------------------------------------------------------------- #


def _now(run: Run) -> str:
    return run.deps.now().isoformat()


def _write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps(value, sort_keys=True, indent=2) + "\n")


def _read_json(run: Run, rel: str) -> dict:
    try:
        return json.loads(krun_env.read_in(run.dir, rel))
    except ValueError as error:
        raise Refusal("record-unreadable", f"{rel} of this run is damaged: {error}", (rel,)) from error


def _numbers(run: Run, folder: str, ending: str) -> list[int]:
    place = run.dir / folder
    if not place.is_dir():
        return []
    return sorted(int(path.name.removesuffix(ending)) for path in place.iterdir()
                  if re.fullmatch(r"[1-9][0-9]*" + re.escape(ending), path.name))


def _load(run: Run, number: int) -> dict:
    try:
        return _read_json(run, f"fingerprints/{int(number)}.json")
    except FileNotFoundError:
        raise Refusal("no-fingerprint", f"this run has no fingerprint {number}", (str(number),)) from None


def _save(run: Run, fingerprint: dict) -> None:
    _write_json(run.dir / "fingerprints" / f"{fingerprint['id']}.json", fingerprint)


def _load_open(run: Run, number: int) -> dict:
    fingerprint = _load(run, number)
    if fingerprint["state"] != "open":
        raise Refusal("fingerprint-closed", f"fingerprint {number} is {fingerprint['state']}, not open. Take a new one.", (str(number),))
    return fingerprint


def _earlier(run: Run, role: str, before: int | None = None) -> list[dict]:
    """The closed fingerprints of a role, newest first."""
    numbers = [number for number in _numbers(run, "fingerprints", ".json") if before is None or number < before]
    found = [_load(run, number) for number in reversed(numbers)]
    return [fingerprint for fingerprint in found if fingerprint["role"] == role and fingerprint["state"] != "open"]


def _check_role(role: object) -> None:
    if not isinstance(role, str) or not re.fullmatch(r"[a-z][a-z0-9]*(-[a-z0-9]+)*", role):
        raise Refusal("bad-role", f"{role!r} is not a role: use lower-case letters, digits and single hyphens", (str(role),))
    for known in _ROLES:  # a judge under another spelling would not hold back commits and merges
        if role != known and role.replace("-", "") == known.replace("-", ""):
            raise Refusal("bad-role", f"this role is spelled {known}", (role,))


# --------------------------------------------------------------------------- #
# Taking and comparing
# --------------------------------------------------------------------------- #


def take(run: Run, role: str) -> int:
    """Store the "before" value for a role, and for a judge a copy of the evidence. Returns its number.

    Refused, so that the gate fails, when any part cannot be measured. Also refused while the integration worktree is not clean
    or not at the recorded commit (it could not be restored to that value), while an input differs from the run's copy, and
    while the operator has not answered after a judge's second mismatch.
    """
    _check_role(role)
    _refuse_stopped(run, role)
    extra = _extra(run)
    main = _main_now(run)
    main_changes, _ = _main_changes(run, main)
    inputs = _difference(_input_changes(run, main_changes))
    if inputs.files:
        raise Refusal("inputs-changed", f"changed since the run took its copy: {', '.join(inputs.files)}. The operator restores or "
                      f"accepts this first. The difference has the hash {inputs.sha256}", inputs.files)
    integration = _look_at_integration(run, extra)
    known = run.record["integration"]
    if integration.head != known["commit"]:
        raise Refusal("integration-moved", f"the integration worktree is at {integration.head}, not at the recorded {known['commit']}",
                      (integration.head, known["commit"]))
    if unclean := _unclean(run, integration):
        raise Refusal("integration-not-clean", f"the integration worktree has uncommitted work: {', '.join(unclean)}", unclean)
    if broken := sorted(_changes(_recorded_links(run), integration.part["links"])):
        raise Refusal("link-changed", f"package links that no longer lead to their recorded place: {', '.join(broken)}", broken)
    evidence = _look_at_evidence(run)
    if odd := [name for name, value in evidence.items() if not re.fullmatch(r"[0-9a-f]{64}", value)]:
        raise Refusal("evidence-unreadable", f"evidence that is not a plain readable file: {', '.join(odd)}", odd)
    parts = {
        "integration": integration.part, "evidence": evidence, "inputs": _input_hashes(run, main),
        "main": _other_files(run, main), "kept": _look_at_kept(run, extra),
    }
    number = max([0, *_numbers(run, "fingerprints", ".json"), *_numbers(run, "evidence", "")]) + 1
    if role in JUDGES:
        _copy_evidence(run, number, evidence)
    _save(run, {"id": number, "role": role, "state": "open", "takenAt": _now(run), "commit": integration.head, "parts": parts,
                "changed": {}, "diff": None})
    return number


def _refuse_stopped(run: Run, role: str) -> None:
    asked = [fingerprint["question"] for fingerprint in _earlier(run, role) if "question" in fingerprint]
    for question in run.record["questions"]:
        if question["id"] in asked and question["answer"] is None:
            raise Refusal("run-stopped", f"the run stopped after a second mismatch, and question {question['id']} is not answered",
                          (str(question["id"]),))


def _input_hashes(run: Run, main: _Main) -> dict[str, str]:
    found = {name: _content(run.repo, name) for name in (*_documents(run), *main.lockfiles)}
    return {name: value for name, value in sorted(found.items()) if value is not None}


def _other_files(run: Run, main: _Main) -> dict[str, str]:
    """``<main>`` without its inputs and ``STEERING.md``."""
    inputs = {*_documents(run), STEERING}
    return {name: entry for name, entry in main.files.items() if name not in inputs and not _is_lockfile(name)}


def _copy_evidence(run: Run, number: int, evidence: Mapping[str, str]) -> None:
    (run.dir / "evidence" / str(number)).mkdir(parents=True)
    for name, value in evidence.items():
        data = krun_env.read_in(_integration_path(run) / ".kata", name)
        if _sha(data) != value:
            raise Refusal("evidence-changed", f"{name} changed while it was copied", (name,))
        krun_env.write_in(run.dir, f"evidence/{number}/{name}", data, new=True)


class _Seen(NamedTuple):
    comparison: Comparison
    details: dict[str, Changes]  # per part, for the saved difference


def _examine(run: Run, fingerprint: dict) -> _Seen:
    """Measure everything again and judge it. Changes nothing."""
    before = fingerprint["parts"]
    extra = _extra(run)
    main = _main_now(run)
    main_changes, notes = _main_changes(run, main)
    input_changes = _input_changes(run, main_changes)
    details = {
        "integration": _integration_changes(run, fingerprint, extra),
        "evidence": _evidence_changes(run, before["evidence"]),
        "inputs": input_changes,
        "main": _changes(before["main"], _other_files(run, main)),
        "kept": _kept_changes(run, before["kept"], extra),
    }
    changed = {part: sorted(details[part]) for part in PARTS if details[part]}
    documents = _documents(run)
    if also := [name for name in changed.get("integration", ()) if name in documents or _is_lockfile(name)]:
        changed["inputs"] = sorted({*changed.get("inputs", ()), *also})  # an input counts wherever it lies (D6)
    then = _what_follows(run, fingerprint, changed)
    comparison = Comparison(fingerprint["id"], fingerprint["role"], then == "accept", changed, then, _difference(input_changes), tuple(notes))
    return _Seen(comparison, details)


def _what_follows(run: Run, fingerprint: dict, changed: Mapping) -> str:
    if any(part in changed for part in _RETRIED) and _mismatched_before(run, fingerprint):
        return "stop" if fingerprint["role"] in JUDGES else "park"
    if "inputs" in changed:
        return "operator"
    return "again" if any(part in changed for part in _RETRIED) else "accept"


def _mismatched_before(run: Run, fingerprint: dict) -> bool:
    """True when the role's attempt before this one also changed the worktree or the evidence.

    An attempt that ran beside this one is not one before it. One that ``resume`` closed, or that is void only for
    an input, does not count and does not end the row.
    """
    for earlier in _earlier(run, fingerprint["role"], fingerprint["id"]):
        if datetime.fromisoformat(earlier["closedAt"]) > datetime.fromisoformat(fingerprint["takenAt"]):
            continue
        if earlier["state"] == "matched":
            return False
        if any(part in earlier["changed"] for part in _RETRIED):
            return True
    return False


def _integration_changes(run: Run, fingerprint: dict, extra: Iterable[str]) -> Changes:
    """A judge's worktree must be as before. For another role Kata may have merged; then it must be clean and at the recorded commit."""
    try:
        now = _look_at_integration(run, extra)
    except (Refusal, OSError) as error:
        return {f"(cannot be compared: {error})": (None, None)}
    before, commit = fingerprint["parts"]["integration"], fingerprint["commit"]
    changes = _changes(_recorded_links(run), now.part["links"])
    expected = commit if fingerprint["role"] in JUDGES else run.record["integration"]["commit"]
    if now.head != expected:
        changes[_COMMIT] = (expected, now.head)
    if now.head != commit and fingerprint["role"] not in JUDGES:
        changes.update({name: (None, now.part["files"].get(name)) for name in _unclean(run, now)})
        return changes
    if now.part["index"] != before["index"]:
        changes[_INDEX] = (before["index"], now.part["index"])
    changes.update(_changes(before["files"], now.part["files"]))
    changes.update(_changes(before["links"], now.part["links"]))
    inside = [{name: "listed" for names in part["submodules"].values() for name in names} for part in (before, now.part)]
    changes.update(_changes(*inside))
    return changes


def _evidence_changes(run: Run, before: Mapping[str, str]) -> Changes:
    try:
        return _changes(before, _look_at_evidence(run))
    except (Refusal, OSError) as error:
        return {f"(cannot be compared: {error})": (None, None)}


def _kept_changes(run: Run, before: Mapping[str, Mapping[str, str]], extra: Iterable[str]) -> Changes:
    now = _look_at_kept(run, extra)
    changes: Changes = {}
    for key, files in before.items():
        if key in now:
            changes.update({f"{key}: {name}": pair for name, pair in _changes(files, now[key]).items()})
            continue
        task, _, number = key.rpartition("#")
        attempts = run.record["tasks"].get(task, {}).get("attempts", [])
        if not any(str(attempt["n"]) == number and os.path.lexists(attempt["path"]) for attempt in attempts):
            changes[f"{key}: the worktree is gone"] = (None, None)
    return changes


def compare(run: Run, n: int) -> Comparison:
    """Compare an open fingerprint with the present state. Changes nothing, also not the fingerprint's state.

    ``inputs`` compares with the run's copies as they are now, so an accepted input matches. A part that can no longer be
    measured counts as changed. A closed fingerprint is refused.
    """
    return _examine(run, _load_open(run, n)).comparison


# --------------------------------------------------------------------------- #
# Closing, saving the difference, restoring
# --------------------------------------------------------------------------- #


def settle(run: Run, n: int) -> Comparison:
    """Compare, save the difference in ``<run>/diffs/``, and close the fingerprint as ``matched`` or ``void``.

    For ``op_fingerprint --compare`` and ``op_verdict`` only. After a judge's second mismatch it also records a question of scope ``run``,
    which holds the run; its number is ``question`` in the fingerprint file.
    """
    fingerprint = _load_open(run, n)
    comparison, details = _examine(run, fingerprint)
    if comparison.changed:
        fingerprint["diff"] = _save_difference(run, fingerprint["id"], details)
    if comparison.then == "stop":
        text = (f"The {comparison.role} result does not count: files changed while it ran, for the second time "
                f"({', '.join(name for part in _RETRIED for name in comparison.changed.get(part, ()))}). How should the run go on?")
        fingerprint["question"] = krun_record.ask(run, "run", text, ("evaluate again", "end the run"))
        run.save()
    fingerprint.update(state="matched" if comparison.matched else "void", changed=comparison.changed, closedAt=_now(run))
    _save(run, fingerprint)
    return comparison


def void(run: Run, n: int) -> None:
    """Close an open fingerprint as void without a comparison. Only for ``resume`` in a new session (L9)."""
    fingerprint = _load_open(run, n)
    fingerprint.update(state="void", closedAt=_now(run))
    _save(run, fingerprint)


def _save_difference(run: Run, number: int, details: Mapping[str, Changes]) -> str:
    """Save what each part was and is in ``difference.json``, and the changed files themselves, except those of ``main`` and ``kept``,
    which nobody restores. Returns ``diffs/<name>``."""
    name = f"diffs/fingerprint-{number}"
    places = {"integration": _integration_path(run), "evidence": _integration_path(run) / ".kata", "inputs": run.repo}
    missing = []
    for part, place in places.items():
        for rel in details[part]:
            if rel.startswith("(") and not os.path.lexists(place / rel):
                continue
            try:
                krun_env.write_in(run.dir, f"{name}/{part}/{rel}", krun_env.read_in(place, rel))
            except FileNotFoundError:
                continue  # deleted: the commit or the evidence copy still holds it
            except (Refusal, OSError):  # a link, whose target is in the list, or something unreadable
                missing.append(f"{part}/{rel}")
    listed = {part: {rel: {"before": old, "after": new} for rel, (old, new) in changes.items()} for part, changes in details.items() if changes}
    _write_json(run.dir / name / "difference.json", {"parts": listed, "notCopied": sorted(missing)})
    return name


def restore_evidence(run: Run, n: int) -> None:
    """Put the evidence back from the copy of a judge's void fingerprint, and confirm the "before" value.

    Call it after the integration worktree was restored: it confirms that too, and refuses with ``not-restored`` when either
    differs. The difference is saved first if nobody did. Refused for an open or matched fingerprint, and for one of an older commit.
    """
    fingerprint = _load(run, n)
    if fingerprint["state"] != "void":
        raise Refusal("not-void", f"fingerprint {n} is {fingerprint['state']}. Only a void one is restored.", (str(n),))
    if fingerprint["role"] not in JUDGES:
        raise Refusal("no-evidence-copy", f"a {fingerprint['role']} has no copy of the evidence", (str(n),))
    if fingerprint["commit"] != run.record["integration"]["commit"]:
        raise Refusal("older-fingerprint", f"fingerprint {n} belongs to an older commit of the integration branch", (str(n),))
    wanted = fingerprint["parts"]["evidence"]
    copies = {name: krun_env.read_in(run.dir, f"evidence/{n}/{name}") for name in wanted}
    if damaged := [name for name, data in copies.items() if _sha(data) != wanted[name]]:
        raise Refusal("copy-damaged", f"the copy of the evidence is damaged: {', '.join(damaged)}", damaged)
    if fingerprint["diff"] is None:
        fingerprint["diff"] = _save_difference(run, fingerprint["id"], _examine(run, fingerprint).details)
        _save(run, fingerprint)
    top = _integration_path(run)
    for name in _look_at_evidence(run):
        if name not in wanted:
            _clear(top, f".kata/{name}")
    for name, data in copies.items():
        if _content(top / ".kata", name) != wanted[name]:
            _clear(top, f".kata/{name}")
            krun_env.write_in(top, f".kata/{name}", data)
    extra = _extra(run)
    left = sorted({**_evidence_changes(run, wanted), **_integration_changes(run, fingerprint, extra)})
    if left:
        raise Refusal("not-restored", f"still different from fingerprint {n}: {', '.join(left)}", left)


def _clear(root: Path, rel: str) -> None:
    """Remove a file, a link itself, or a folder with everything in it, following no link. Nothing there is fine."""
    path = root / rel
    if _is_plain_folder(path):
        for name in sorted(os.listdir(path)):
            _clear(root, f"{rel}/{name}")
    try:
        krun_env.remove_in(root, rel)
    except FileNotFoundError:
        pass


# --------------------------------------------------------------------------- #
# The operation
# --------------------------------------------------------------------------- #

_LIMITS = "Kata compares before and after, so it detects a change once it has happened. An edit inside an installed package is not detected."


def op_fingerprint(run: Run, args: Namespace) -> OpResult:
    """``--role R`` opens a fingerprint. ``--compare N`` closes it and exits 1 when the result does not count.

    The result of ``--compare`` holds ``changed`` and ``then`` (see ``Comparison``), ``diff`` (below ``<run>``), ``shown`` (the hash for
    ``choice accept-inputs``, when an input in ``<main>`` changed) and ``question`` (the number of the recorded question, after ``stop``).
    """
    role, number = getattr(args, "role", None), getattr(args, "compare", None)
    if (role is None) == (number is None):
        raise Refusal("bad-arguments", "give either --role or --compare")
    if role is not None:
        number = take(run, role)
        return OpResult({"fingerprint": number, "role": role, "commit": run.record["integration"]["commit"]}, notes=(_LIMITS,))
    found = settle(run, int(number))
    closed = _load(run, found.id)
    notes = list(found.notes)
    for part, where in (("main", "the main checkout"), ("kept", "kept task worktrees")):
        if names := found.changed.get(part):
            notes.append(f"Changed in {where}, reported only: {', '.join(names)}")
    data = {
        "fingerprint": found.id, "role": found.role, "state": closed["state"], "changed": found.changed, "then": found.then,
        "diff": closed["diff"], "shown": found.inputs.sha256 if found.inputs.files else None, "question": closed.get("question"),
    }
    return OpResult(data, 0 if found.matched else 1, tuple(notes))
