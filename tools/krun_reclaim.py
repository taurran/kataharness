"""krun_reclaim.py - a way back for a full drive: old worktrees that hold nothing of their own can go (bounded-disk B7).

It works without a run, because the worktrees it is for were made by an older Kata or by hand. The operator's rule: a worktree goes
only when ``git status`` names nothing in it, every commit of its HEAD is on a remote, and nobody can be using it. Every other one is
skipped, which means that nothing in it changes, and is listed with the reason. A doubt is always a reason to skip.

Without the operator's answer nothing changes at all. Git would write its index during ``git status``, so it gets a copy of it.
No removal is forced, no branch is deleted, nothing is fetched, and no link is followed.
"""
from __future__ import annotations

import contextlib
import errno
import json
import os
import re
import shutil
import sys
import tempfile
from argparse import Namespace
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath

import krun_disk
import krun_env
import krun_git
import krun_process
import krun_record
import krun_worktree as kw
from disk_space import shown, usage
from krun_env import Deps, OpResult, Refusal
from project_copy import long_path

#: A worktree in which something changed so shortly ago counts as in use.
RECENT = timedelta(hours=24)
#: So many worktrees are looked at together for the plan. Acting is one after another.
_TOGETHER = 4

#: What an unfinished operation leaves in Git's folder of a worktree.
_UNFINISHED = {
    "MERGE_HEAD": "merge", "CHERRY_PICK_HEAD": "cherry-pick", "REVERT_HEAD": "revert", "BISECT_LOG": "bisect", "rebase-merge": "rebase",
    "rebase-apply": "rebase", "sequencer": "cherry-pick or revert",
}
#: Files of Git's folder of a worktree that change when somebody works there.
_LIVELY = ("index", "HEAD", "logs/HEAD")
_COMMIT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
#: Folders that a packaging tool fills. They count as output only beside one of these project files, and only with files of these names
#: directly in them. Everything else may have been put there by hand, and then the worktree stays.
_PACKED, _PACKED_BESIDE = ("dist", "build", "coverage", ".next"), ("package.json", "pyproject.toml", "setup.py", "setup.cfg")
_PACKED_FILES = ("*.js", "*.mjs", "*.cjs", "*.css", "*.map", "*.html", "*.d.ts", "*.json", "*.whl", "*.tar.gz", "*.ico", "*.png", "*.svg",
                 "lcov.info", "clover.xml", "BUILD_ID", "trace")
_LIKE_A_KEY = re.compile(r"key|secret|token|passw|credential|cert", re.IGNORECASE)


@dataclass(frozen=True)
class _Worktree:
    """One linked worktree: its folder and ``entry``, Git's own folder for it below ``<common>/worktrees/``."""

    path: Path
    entry: Path
    branch: str | None
    head: str | None  # None: it cannot be read


class _Git:
    """``krun_git.git`` for hundreds of worktrees. It finds the program and its environment once, because that alone looks at every worktree for
    every entry of ``PATH``, each time. Options, environment and errors are the same. A worktree is named by Git's own folder for it."""

    def __init__(self, repo: Path, common: Path) -> None:
        options = [part for name, value in krun_env.safe_git_options(common) for part in ("-c", f"{name}={value}")]
        self._repo, self._env = repo, krun_git._environment(repo, None)
        self._start = [krun_env.find_program("git", {"main": {"path": str(repo)}}), "--literal-pathspecs", *options, "--no-pager"]

    def __call__(self, *args: str, tree: _Worktree | None = None, index: Path | None = None, check: bool = True,
                 stdin: str | None = None) -> krun_env.Completed:
        """Run one Git command in ``<main>`` or in a worktree. ``index`` is read in place of the worktree's own."""
        names = [f"--git-dir={tree.entry}", f"--work-tree={tree.path}"] if tree else []
        env = {**self._env, "GIT_INDEX_FILE": str(index)} if index else self._env
        done = krun_env.run([*self._start, *names, *krun_git._with_fixed_options(args)], cwd=tree.path if tree else self._repo, env=env,
                            timeout=krun_git.TIMEOUT, stdin=stdin)
        if check and done.exit != 0:
            raise Refusal("git-failed", krun_git._failure(args[0], done), (args[0],))
        return done


@dataclass
class _Look:
    """What was found out about one worktree. ``reasons`` speak against removing it: a short code and a sentence."""

    tree: _Worktree
    gone: bool = False
    size: int = 0
    head: str | None = None  # as Git says it now
    dirty: int | None = None
    unpushed: int | None = None
    reasons: list[tuple[str, str]] = field(default_factory=list)
    rebuildable: list[str] = field(default_factory=list)
    own_commits: set[str] = field(default_factory=set)

    def skip(self, code: str, why: str) -> None:
        self.reasons.append((code, why))

    @property
    def action(self) -> str:
        return "skip" if self.reasons else "forget" if self.gone else "remove"

    @property
    def why(self) -> str:
        if self.reasons:
            return "; ".join(dict.fromkeys(why for _, why in self.reasons))
        if self.gone:
            return "its folder is gone already, only Git's note of it is left, and its commits are on a remote"
        also = f". With it go these folders, which a tool can make again: {', '.join(self.rebuildable)}" if self.rebuildable else ""
        return f"nothing in it is unsaved, all of its commits are on a remote, and nobody seems to use it{also}"


def reclaim(repo: Path, args: Namespace, deps: Deps) -> OpResult:
    """``[--operator-confirms ANSWER] [--path P ...]``. Removes the linked worktrees that hold nothing of their own.

    Without an answer it changes nothing and gives the plan. ``data``: ``done`` (false for a plan), ``worktrees`` (for each ``path``, ``branch``,
    ``size``, ``action``: ``remove``, ``forget`` for one whose folder is gone, or ``skip``, ``frees`` in bytes, or ``freed`` when it was done,
    ``why``, ``reasons``, ``dirty``, the number of files that are not committed, ``unpushed``, the number of commits on no remote, and
    ``deletes``, the ignored folders that go with it because a tool can make them again),
    ``totals`` and ``free``, the room on the drive. Exits 5 when a removal did not succeed.
    """
    answer = args.operator_confirms
    if answer is not None:
        krun_record._quoted(answer)
    with _index_folder() as folder:
        work = _Reclaim(repo, deps, folder)
        chosen = work.chosen(args.path or ())
        found = work.plan(chosen) if answer is None else [work.act(tree, answer) for tree in chosen]
    notes = work.notes(found, answer is not None)
    return OpResult(
        {"done": answer is not None, "worktrees": found, "totals": _totals(found), "free": usage(repo)[0]},
        exit=5 if any(one.get("failed") for one in found) else 0, notes=notes,
    )


def _totals(found: list[dict]) -> dict:
    """How many worktrees there are of each action, how many are skipped for each reason, and the bytes."""
    skipped = Counter(code for one in found for code in dict.fromkeys(one["reasons"]))
    known = Counter(one["action"] for one in found)
    return {
        "worktrees": len(found), "size": sum(one["size"] for one in found), "remove": known["remove"], "forget": known["forget"], "skip": known["skip"],
        "bytes": sum(one.get("freed", one.get("frees", 0)) for one in found), "reasons": dict(sorted(skipped.items())),
    }


@contextlib.contextmanager
def _index_folder() -> Iterator[Path | None]:
    """A temporary folder for copies of Git's index. None when the drive has no room left even for that."""
    try:
        folder = Path(tempfile.mkdtemp(prefix="kata-reclaim-"))
    except OSError as error:
        if not _is_full(error):
            raise Refusal("no-temporary-folder", f"no temporary folder can be made: {error.strerror}") from error
        folder = None
    try:
        yield folder
    finally:
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)


def _is_full(error: OSError) -> bool:
    """True when the drive has no room."""
    return error.errno in (errno.ENOSPC, errno.EDQUOT)


def _plural(number: int, one: str, more: str | None = None) -> str:
    return f"{number:,} {one if number == 1 else more or f'{one}s'}"


def _key(path: str | os.PathLike[str]) -> str:
    """A path for comparing. Windows writes one path in several ways."""
    return os.path.normcase(os.path.normpath(path))


def _message(error: Exception) -> str:
    return error.message if isinstance(error, Refusal) else str(error) if isinstance(error, OSError) else type(error).__name__


# --------------------------------------------------------------------------- #
# What belongs to somebody
# --------------------------------------------------------------------------- #


class _OpenRuns:
    """What belongs to the runs that are open now. A run whose record cannot be read owns whatever could be its own."""

    def __init__(self, repo: Path, common: Path) -> None:
        self._names: dict[str, str] = {}
        self._branches: dict[str, str] = {}
        self._folders: dict[str, str] = {}
        self._unread: list[str] = []
        try:
            locks = [name.removesuffix(".json") for name in sorted(os.listdir(common / "kata" / "locks")) if name.endswith(".json")]
        except FileNotFoundError:
            locks = []
        for run_id in locks:  # the name of the lock is enough, so that a damaged one still counts
            self._branches[f"kata/{run_id}/"] = run_id
            self._folders[_key(repo / ".kata" / "worktrees" / run_id)] = run_id
            try:
                for path in self._recorded(common, run_id):
                    self._names[_key(path)] = run_id
            except (Refusal, OSError, LookupError, TypeError, AttributeError):
                self._unread.append(run_id)

    @staticmethod
    def _recorded(common: Path, run_id: str) -> list[str]:
        record = krun_record._read_json(common / "kata" / "runs" / run_id / "record.json")
        found = [item["name"] for item in record["items"] if item["type"] == "worktree"]
        found += [attempt["path"] for task in record["tasks"].values() for attempt in task["attempts"]]
        return [*found, *filter(None, [record["integration"]["path"]])]

    def owner(self, tree: _Worktree) -> str | None:
        """The open run that a worktree belongs to, or None."""
        path = _key(tree.path)
        if path in self._names:
            return self._names[path]
        for start, run_id in self._branches.items():
            if (tree.branch or "").startswith(start):
                return run_id
        for folder, run_id in self._folders.items():
            if path == folder or path.startswith(folder + os.sep):
                return run_id
        return self._unread[0] if self._unread and tree.branch is None else None  # it can be one of its worktrees for checks


class _Programs:
    """The programs that run now. One list serves for many worktrees."""

    def __init__(self, now: str) -> None:
        self._now = now
        self._entries: list[krun_process.Entry] = []
        self._problem = ""
        if krun_process.can_inspect():
            try:
                self._entries = krun_process.list_processes()
            except Refusal as refusal:
                self._problem = refusal.message
        self.here = [os.path.dirname(os.path.abspath(__file__)), sys.prefix, *self._callers()]
        with contextlib.suppress(OSError):
            self.here.append(os.getcwd())

    def _callers(self) -> list[str]:
        """The working folders of the programs that started this one, such as the host. ``find_users`` leaves them out."""
        listing, found, pid = {entry.pid: entry for entry in self._entries}, [], os.getpid()
        while (entry := listing.pop(pid, None)) is not None:
            found.append(entry.cwd)
            pid = entry.parent
        return [cwd for cwd in found if cwd and cwd != "/"]

    def users(self, path: Path) -> str:
        """Who uses a worktree, or why nobody can tell, or "". Windows does not say; there the folder is tried right before it goes."""
        if not krun_process.can_inspect():
            return "" if os.name == "nt" else "this system does not show which programs use it"
        if self._problem:
            return f"it cannot be seen which programs use it: {self._problem}"
        try:
            found = krun_process.find_users(path, krun_process.read_launched(path), since=self._now, lister=lambda: self._entries)
        except Refusal as refusal:
            return f"it cannot be seen which programs use it: {refusal.message}"
        return f"a program uses it: {', '.join(f'{one.command[:60] or 'without a name'} ({one.pid})' for one in found[:3])}" if found else ""


# --------------------------------------------------------------------------- #
# Looking
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class _Status:
    """What ``git status`` says: the commit, and the changed, unmerged and untracked files (``dirty``) and the ignored ones."""

    head: str | None
    dirty: tuple[str, ...]
    ignored: tuple[str, ...]


@dataclass(frozen=True)
class _Walked:
    size: int
    newest: float
    repositories: tuple[str, ...]
    unreadable: tuple[str, ...]


def _walk(top: Path) -> _Walked:
    """Size, latest change, repositories and unreadable folders below a worktree, in one walk that follows no link."""
    root = long_path(top)
    size, newest, repositories, unreadable, waiting = 0, os.lstat(root).st_mtime, [], [], [""]
    while waiting:
        rel = waiting.pop()
        try:
            with os.scandir(os.path.join(root, rel) if rel else root) as entries:
                for entry in entries:
                    name = os.path.join(rel, entry.name) if rel else entry.name
                    if rel and entry.name.casefold() == ".git":
                        repositories.append(rel)
                    info = entry.stat(follow_symlinks=False)
                    newest = max(newest, info.st_mtime)
                    if entry.is_dir(follow_symlinks=False) and not entry.is_junction():
                        waiting.append(name)
                    else:
                        size += info.st_size
        except OSError:
            unreadable.append(rel or ".")
    return _Walked(size, newest, tuple(repositories), tuple(unreadable))


class _Reclaim:
    """One call. ``folder`` takes copies of Git's index."""

    def __init__(self, repo: Path, deps: Deps, folder: Path | None) -> None:
        self.repo, self.deps, self.folder = Path(os.path.realpath(repo)), deps, folder
        self.common = krun_env.common_dir(self.repo)
        entries = krun_env.worktree_entries(self.common)
        if _key(self.repo) in map(_key, entries.values()):
            main = self.common.parent if self.common.name == ".git" else self.common
            raise Refusal("linked-worktree", f"{self.repo} is a linked worktree. Start this from the main checkout: {main}", (str(main),))
        if (self.common / "reftable").exists():
            raise Refusal("reftable", "this repository keeps its references in a form (reftable) that Kata cannot look through")
        self.known = krun_git.refs(self.repo)
        self.git = _Git(self.repo, self.common)
        self.places = [str(path) for path in entries.values()]
        self.trees = [self._read(name, path) for name, path in entries.items()]
        self._counts: dict[str, int] = {}

    def _read(self, name: str, path: Path) -> _Worktree:
        """A worktree as Git's folder for it says. The folder itself is not asked, because a program there can rewrite its ``.git``."""
        entry = self.common / "worktrees" / name
        try:
            text = krun_env.read_in(entry, "HEAD").decode("utf-8", "surrogateescape").strip()
        except (OSError, Refusal):
            return _Worktree(path, entry, None, None)
        if text.startswith("ref: "):
            ref = text.removeprefix("ref: ")
            return _Worktree(path, entry, ref.removeprefix("refs/heads/"), self.known.get(ref))
        return _Worktree(path, entry, None, text if _COMMIT.fullmatch(text) else None)

    def chosen(self, paths: Iterable[str]) -> list[_Worktree]:
        """The worktrees to look at, by path. A path that names none is refused."""
        named = list(paths)
        trees = sorted(self.trees, key=lambda tree: str(tree.path))
        if not named:
            return trees
        spellings = {name: {_key(os.path.abspath(name)), _key(os.path.realpath(name))} for name in named}
        known = {_key(tree.path) for tree in trees}
        if unknown := [name for name, keys in spellings.items() if not keys & known]:
            raise Refusal("unknown-worktree", f"these are no linked worktrees of this repository: {', '.join(unknown)}", unknown)
        wanted = set().union(*spellings.values())
        return [tree for tree in trees if _key(tree.path) in wanted]

    # commits

    def _missing(self, commits: Iterable[str], *options: str, known: Iterable[str] = ()) -> dict[str, list[str]]:
        """Those of ``commits`` and their ancestors that nothing in ``options`` or ``known`` reaches, each with its parents. One Git call for all."""
        given = "".join([*(f"{commit}\n" for commit in commits), *(f"^{commit}\n" for commit in known)])
        listing = self.git("rev-list", "--parents", *options, stdin=given).out
        return {commit: parents for commit, *parents in map(str.split, listing.splitlines())}

    def _count_unpushed(self, heads: Iterable[str]) -> None:
        """Remember for each commit how many commits it has that are on no remote."""
        wanted = set(heads) - self._counts.keys()
        if wanted:
            missing = self._missing(wanted, "--stdin", "--not", "--remotes")  # a commit that is gone is an error here, never "on a remote"
            self._counts.update({head: len(_reached(missing, [head])) for head in wanted})

    def _unpushed(self, head: str) -> int:
        self._count_unpushed([head])
        return self._counts[head]

    def _judge_history(self, looks: Iterable[_Look]) -> None:
        """Skip a worktree whose own history (reflog) is the only place that still knows a commit. Git deletes that history with the worktree."""
        asked = [look for look in looks if not look.reasons and look.own_commits]
        if not asked:
            return
        try:
            # commits that Git has thrown away already cannot be lost here
            commits = set().union(*(look.own_commits for look in asked))
            missing = self._missing(commits, "--ignore-missing", "--stdin", "--not", "--branches", "--tags", "--remotes",
                                    known=krun_git.branch_histories(self.common))
        except (Refusal, OSError) as error:
            if len(asked) > 1:  # one damaged history must not speak for all
                for look in asked:
                    self._judge_history([look])
            else:
                asked[0].skip("unreadable", f"its history cannot be read: {_message(error)}")
            return
        for look in asked:
            if lost := _reached(missing, look.own_commits):
                look.skip("history", f"{_plural(len(lost), 'commit')} from earlier work {'is' if len(lost) == 1 else 'are'} only in its own history "
                                     "(git reflog), in no branch and on no remote")

    # one worktree

    def look(self, tree: _Worktree, runs: _OpenRuns, programs: _Programs) -> _Look:
        """Everything that speaks against removing one worktree, except its history, which ``_judge_history`` adds. Changes nothing."""
        look = _Look(tree, gone=not os.path.lexists(tree.path))
        try:
            self._look(look, runs, programs)
        except (Refusal, OSError) as error:
            look.skip("unreadable", f"it cannot be looked at: {_message(error)}")
        return look

    def _look(self, look: _Look, runs: _OpenRuns, programs: _Programs) -> None:
        tree = look.tree
        if run_id := runs.owner(tree):
            look.skip("open-run", f"it belongs to the open run {run_id}")
        walked = None
        if look.gone:
            look.size = krun_disk.size(tree.entry)
        elif problem := self._misplaced(tree):
            look.skip("misplaced", problem)
            look.size = krun_disk.size(tree.path)
            return
        else:
            walked = _walk(tree.path)
            look.size = walked.size
        self._judge_use(look, walked, programs)
        if unfinished := sorted({what for name, what in _UNFINISHED.items() if os.path.lexists(tree.entry / name)}):
            look.skip("unfinished", f"a {' and a '.join(unfinished)} in it is not finished")
        if tree.head is None:
            look.skip("unreadable", "its commit cannot be read")
        elif look.gone:
            self._judge_gone(look)
        else:
            self._judge_files(look, walked)

    def _misplaced(self, tree: _Worktree) -> str:
        """Why the folder is not surely the worktree that Git means, or ""."""
        path = tree.path
        if os.path.realpath(path) != str(path) or path.is_junction():
            return "a link leads to it, so it is not surely the folder that Git means"
        if not path.is_dir():
            return "it is not a folder"
        if not krun_git.points_to(path, tree.entry):
            return "its .git file does not name this repository"
        inside = f"{path}{os.sep}"
        if others := [place for place in (str(self.repo), str(self.common), *self.places) if place.startswith(inside) and os.path.lexists(place)]:
            return f"there is another worktree or repository in it: {others[0]}"
        return ""

    def _judge_use(self, look: _Look, walked: _Walked | None, programs: _Programs) -> None:
        tree = look.tree
        if (tree.entry / "locked").exists():
            look.skip("maybe-in-use", "maybe in use: it is locked in Git")
        if walked is not None:
            if any(krun_env.lies_in(place, [tree.path]) for place in programs.here):
                look.skip("maybe-in-use", "in use: this command was started from it")
            if users := programs.users(tree.path):
                look.skip("maybe-in-use", f"maybe in use: {users}")
        changes = [walked.newest] if walked else []
        for name in _LIVELY:
            with contextlib.suppress(FileNotFoundError):
                changes.append(os.lstat(tree.entry / name).st_mtime)
        newest = datetime.fromtimestamp(max(changes, default=0), UTC)
        if self.deps.now() - newest < RECENT:
            hours = RECENT // timedelta(hours=1)
            look.skip("maybe-in-use", f"maybe in use: something in it changed in the last {hours} hours ({newest:%Y-%m-%d %H:%M} UTC)")

    def _judge_commits(self, look: _Look, head: str) -> None:
        look.unpushed = self._unpushed(head)
        if look.unpushed:
            look.skip("unpushed", f"{_plural(look.unpushed, 'commit')} on no remote")

    def _judge_gone(self, look: _Look) -> None:
        """A folder that is gone. Git's note of it still holds its commit, its history and what was staged."""
        tree = look.tree
        if moved := krun_git.moved_to(tree.path, tree.entry):
            look.skip("misplaced", f"its folder seems to have another name now: {moved}. To use it there: git worktree repair")
        elif not tree.path.parent.is_dir() and not tree.path.is_relative_to(self.repo):
            look.skip("misplaced", "its folder cannot be reached. Perhaps it is on a drive that is not connected")
        look.head = tree.head
        self._judge_commits(look, tree.head)
        if look.reasons:
            return
        index = tree.entry / "index"  # this command only reads it
        if index.exists() and self.git("diff-index", "--cached", "--quiet", tree.head, index=index, check=False).exit:
            look.skip("dirty", "files were staged in it and never committed")
        look.own_commits = self._own_commits(tree)

    def _judge_files(self, look: _Look, walked: _Walked) -> None:
        tree = look.tree
        if walked.unreadable:
            look.skip("unreadable", f"folders in it cannot be read: {kw._listed(list(walked.unreadable[:3]))}")
        if walked.repositories:
            look.skip("repository", f"there is another repository in it: {kw._listed(list(walked.repositories[:3]))}")
        with self._index(tree) as index:
            status = self._status(tree, index)
            look.head, look.dirty = status.head, len(status.dirty)
            if status.dirty:
                names = ", ".join(status.dirty[:3]) + (", ..." if len(status.dirty) > 3 else "")
                look.skip("dirty", f"{_plural(look.dirty, 'file')} not committed ({names})")
            if status.head is None:
                look.skip("unreadable", "it has no commit yet")
                return
            self._judge_commits(look, status.head)
            if look.reasons:
                return
            marked = [line for line in self.git("ls-files", "-v", "-s", "-z", tree=tree, index=index).out.split("\0") if line]
        tracked = {name: facts.split(" ")[:2] for facts, _, name in (line.partition("\t") for line in marked)}
        if hidden := [name for name, (tag, _) in tracked.items() if tag != "H" and os.path.lexists(tree.path / name)]:
            look.skip("hidden", f"Git was told not to look for changes in {kw._listed(hidden[:3])}")
        if modules := [name for name, (_, mode) in tracked.items() if mode == "160000"]:
            inside = krun_git.submodule_files(tree.path, modules)
            why = f"files in a submodule folder: {kw._listed(inside[:3])}" if inside else "it has submodules, and Git removes such a worktree only by force"
            look.skip("submodule", why)
        again, unknown = self._ignored(tree.path, status.ignored, tracked)
        if unknown:
            look.skip("ignored", f"{_plural(len(unknown), 'file')} that Git ignores and the main checkout does not have ({kw._listed(unknown[:3])})")
        else:
            look.rebuildable = again
        look.own_commits = self._own_commits(tree) - {status.head}

    @contextlib.contextmanager
    def _index(self, tree: _Worktree) -> Iterator[Path | None]:
        """A copy of a worktree's index, so that looking does not write to it. None: Git uses its own.

        The copy keeps the time, because Git judges by it whether a file could have changed right after it was staged. A full drive takes no
        copy, and no new index from Git either.
        """
        copy = self.folder and self.folder / f"{tree.entry.name}.index"
        try:
            if copy:
                shutil.copy2(tree.entry / "index", copy)
        except FileNotFoundError:  # a worktree without a file in it
            copy = None
        except OSError as error:
            if not _is_full(error):
                raise
            copy = None
        try:
            yield copy
        finally:
            if copy:
                copy.unlink(missing_ok=True)

    def _status(self, tree: _Worktree, index: Path | None) -> _Status:
        """``git status --porcelain`` with everything that Git can tell in one call."""
        listing = self.git("status", "--porcelain=v2", "--branch", "-z", "--no-renames", "--untracked-files=all", "--ignored=matching",
                           tree=tree, index=index).out
        head, dirty, ignored = None, [], []
        for line in filter(None, listing.split("\0")):
            kind, _, rest = line.partition(" ")
            if kind == "#":
                name, _, value = rest.partition(" ")
                head = value if name == "branch.oid" and _COMMIT.fullmatch(value) else head
            elif kind == "!":
                ignored.append(rest)
            else:  # "1" changed, "u" unmerged, "?" untracked, and whatever a later Git adds
                dirty.append(rest.split(" ", {"1": 7, "u": 9}.get(kind, 0))[-1])
        return _Status(head, tuple(dirty), tuple(ignored))

    def _ignored(self, top: Path, names: Iterable[str], tracked: Iterable[str]) -> tuple[list[str], list[str]]:
        """The ignored entries that can be made again, and the ignored files that may be the only copy."""
        full: set[str] = set()  # the folders with a file of the commit
        for name in tracked:
            while (name := name.rpartition("/")[0]) and name not in full:
                full.add(name)
        entries: dict[str, None] = {}
        for name in names:  # a folder in which everything is ignored counts as one entry, as in ``git ls-files --directory``
            above = [folder.as_posix() for folder in PurePosixPath(name).parents][-2::-1]
            entries[next((f"{folder}/" for folder in above if folder not in full), name)] = None
        again, unknown = [], []
        for entry in entries:
            rel = entry.rstrip("/")
            is_folder = entry.endswith("/") and kw._is_real_folder(top / rel)
            if is_folder and _can_be_made_again(top, rel):
                again.append(rel)
                continue
            unknown += [name for name in (kw._files_below(top, rel) if is_folder else [rel]) if not self._is_in_main(top, name)]
        return again, unknown

    def _is_in_main(self, top: Path, name: str) -> bool:
        """True when the main checkout has the same file with the same content."""
        try:
            if os.lstat(top / name).st_size != os.lstat(self.repo / name).st_size:
                return False
            return krun_env.read_in(top, name) == krun_env.read_in(self.repo, name)
        except (OSError, Refusal):
            return False

    def _own_commits(self, tree: _Worktree) -> set[str]:
        """Every commit that Git's folder of a worktree names: its history, and references that belong to it alone."""
        found = krun_git.history(tree.entry / "logs" / "HEAD")
        for folder, _, names in os.walk(tree.entry / "refs"):
            for name in names:
                text = krun_env.read_in(folder, name).decode("ascii", "replace").strip()
                found |= {text} if _COMMIT.fullmatch(text) else set()
        return found

    # the plan and the action

    def plan(self, trees: list[_Worktree]) -> list[dict]:
        """What would happen to each worktree. Changes nothing."""
        runs, programs = _OpenRuns(self.repo, self.common), _Programs(self.deps.now().isoformat())
        with contextlib.suppress(Refusal):  # one damaged commit: each is asked by itself then
            self._count_unpushed(tree.head for tree in trees if tree.head)
        with ThreadPoolExecutor(_TOGETHER) as pool:
            looks = list(pool.map(lambda tree: self.look(tree, runs, programs), trees))
        self._judge_history(looks)
        return [_facts(look, frees=0 if look.reasons else look.size) for look in looks]

    def act(self, tree: _Worktree, answer: str) -> dict:
        """Look at one worktree again and remove it when nothing speaks against that. Never raises for one that stays."""
        self._counts.clear()
        try:
            krun_disk.take_back(tree.path)  # a stopped call may have left it under another name
            if not os.path.lexists(tree.path):  # otherwise the folder is asked for its commit
                self.known = krun_git.refs(self.repo)
            tree = self._read(tree.entry.name, tree.path)
            if not tree.entry.is_dir():
                return _facts(_Look(tree, gone=True, reasons=[("gone", "Git does not list it any more")]), freed=0)
            look = self.look(tree, _OpenRuns(self.repo, self.common), _Programs(self.deps.now().isoformat()))
            self._judge_history([look])
            if not look.reasons and (held := krun_disk.why_held(tree.path, self.deps.os_name)):
                look.skip("maybe-in-use", f"maybe in use: {held}")
            if look.reasons:
                return _facts(look, freed=0)
            failed = self._remove(look)
            left = krun_disk.size(tree.path) if os.path.lexists(tree.path) else 0
            facts = _facts(look, freed=max(0, look.size - left))
            if failed:
                facts.update(action="skip" if os.path.lexists(tree.entry) else "remove", failed=True, why=failed, reasons=["failed"])
            self._log(facts, look, answer)
            if not failed:  # a long call shows that it goes on
                print(f"[kata] removed {tree.path} ({shown(facts['freed'])})", file=sys.stderr, flush=True)
            return facts
        except Exception as error:  # whatever is wrong with one worktree, the others still get their turn
            why = f"it could not be removed: {_message(error)}"
            return {**_facts(_Look(tree, reasons=[("failed", why)]), freed=0), "failed": True}

    def _remove(self, look: _Look) -> str:
        """Remove one worktree with Git, which looks once more by itself and is never forced. Returns why something stayed, or ""."""
        path = look.tree.path
        for name in look.rebuildable:  # first, because Git still knows the worktree when a file here is in use, and may follow a junction
            place = krun_env.contained(path, name)
            krun_disk.delete_quickly(place)
            if os.path.lexists(place):
                return f"{name}, which can be built again, could be deleted only in part. Nothing else was touched. Call this again when no program uses it"
        done = self.git("worktree", "remove", str(path), check=False)
        if not os.path.lexists(path):
            return "" if done.exit == 0 else f"its folder is gone, but Git kept its note of it. {kw._reason(done)}"
        if os.path.lexists(look.tree.entry):
            again = " Its build output is gone, nothing else." if look.rebuildable else ""
            return f"{kw._reason(done)}. It changed while it was looked at, so it stays.{again}"
        return "Git could delete only a part of the folder. Everything in it was on a remote or can be made again, so delete the rest by hand"

    def _log(self, facts: Mapping, look: _Look, answer: str) -> None:
        """One line for each worktree that was dealt with, so that a stopped call can be followed."""
        line = {"time": self.deps.now().isoformat(), "path": facts["path"], "branch": facts["branch"], "head": look.head, "action": facts["action"],
                "freed": facts["freed"], "failed": facts["why"] if facts.get("failed") else None, "answer": answer}
        try:
            (self.common / "kata").mkdir(exist_ok=True)
            with open(self.common / "kata" / "reclaim.jsonl", "a", encoding="utf-8", errors="surrogateescape", newline="\n") as file:
                file.write(json.dumps(line, sort_keys=True) + "\n")
        except OSError:  # a full drive. The answer says the same
            pass

    def notes(self, found: list[dict], done: bool) -> tuple[str, ...]:
        remotes = any(name.startswith("refs/remotes/") for name in self.known)
        fetched, when = self.common / "FETCH_HEAD", "at its last fetch or push"
        if fetched.exists():
            when = f"at its last fetch, {datetime.fromtimestamp(fetched.stat().st_mtime, UTC):%Y-%m-%d %H:%M} UTC"
        notes = [f"Whether a commit is on a remote is judged by what this repository knew {when}. Nothing was fetched."] if remotes else [
            "This repository knows no branch on a remote, so every commit counts as not pushed and every worktree is skipped."]
        totals = _totals([one for one in found if not one.get("failed")])
        gone, size = totals["remove"] + totals["forget"], shown(totals["bytes"])
        kept = f"{_plural(totals['skip'], 'worktree')} skipped, nothing in {'it' if totals['skip'] == 1 else 'them'} was changed"
        if done:
            notes.append(f"{_plural(gone, 'worktree')} removed, {size} freed. {kept}.")
            if failed := sum(1 for one in found if one.get("failed")):
                notes.append(f"{_plural(failed, 'worktree')} could not be removed in full. The reason of each says what is left and what to do.")
        else:
            notes.append(f"{_plural(gone, 'worktree')} can go, which frees {size}. {kept}. "
                         "To do it: krun reclaim --operator-confirms \"<the operator's own words>\".")
            if gone and not krun_process.can_inspect():
                notes.append("This system does not say which programs use a folder. That is tried for each worktree right before it goes.")
        return tuple(notes)


def _facts(look: _Look, **more: int) -> dict:
    return {
        "path": str(look.tree.path), "branch": look.tree.branch, "size": look.size, "action": look.action, "why": look.why,
        "reasons": list(dict.fromkeys(code for code, _ in look.reasons)), "dirty": look.dirty, "unpushed": look.unpushed,
        "deletes": [] if look.reasons else look.rebuildable, **more,
    }


def _can_be_made_again(top: Path, rel: str) -> bool:
    """True for an ignored folder that a tool fills again: installed packages, an environment, a cache, or build output that looks like it.

    Only the ignored folder itself is judged. One with such a name inside another ignored folder can be anybody's.
    """
    folder = top / rel
    if folder.name in krun_env.REBUILDABLE_DIRS or os.path.isfile(folder / "pyvenv.cfg") or ((made := krun_env.made_in(top, rel)) and not made[1]):
        return True
    if folder.name not in _PACKED or not any(os.path.isfile(folder.parent / name) for name in _PACKED_BESIDE):
        return False
    with os.scandir(folder) as entries:
        return all(not _LIKE_A_KEY.search(entry.name) and (entry.is_dir(follow_symlinks=False) or (
            entry.is_file(follow_symlinks=False) and any(fnmatchcase(entry.name, name) for name in _PACKED_FILES))) for entry in entries)


def _reached(graph: Mapping[str, list[str]], commits: Iterable[str]) -> set[str]:
    """The commits of ``graph`` that ``commits`` lead to, themselves included."""
    found: set[str] = set()
    waiting = [commit for commit in commits if commit in graph]
    while waiting:
        if (commit := waiting.pop()) not in found:
            found.add(commit)
            waiting.extend(parent for parent in graph[commit] if parent in graph)
    return found
