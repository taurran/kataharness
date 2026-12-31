"""krun_git.py - the only way the ``krun`` modules run Git.

Every call gets the fixed options of DESIGN L12, runs no hook and no file monitor, and names its
repository from ``<common>``. A worktree's own ``.git`` file is never used to find the repository,
because a worker can rewrite it at any moment. ``vet_settings`` refuses the Git settings that would
still run a program during ``add``, ``merge`` or ``status`` (L25).

Contract: DESIGN L12, L13, L25, L26 (how a hook is started).
"""
from __future__ import annotations

import contextlib
import os
import re
import shlex
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import NamedTuple

import krun_env
from krun_env import Completed, Problem, Refusal, common_dir

__all__ = [
    "common_dir", "git", "hook_argv", "match_worktree", "prove_writable", "refs", "scan_nested", "setting",
    "submodule_files", "vet_settings", "worktrees",
]

#: Seconds that one Git call may take.
TIMEOUT = 600.0

_DIFFS = ("diff", "diff-files", "diff-index", "diff-tree")
_COMPARISONS = (*_DIFFS, "show", "log")
_NO_PROGRAMS = ("--no-ext-diff", "--no-textconv", "--no-renames")

#: The only GIT_* variables a caller may add. None of them names a program, a repository or a setting.
_CALLER_MAY_SET = re.compile(r"GIT_(INDEX_FILE|(AUTHOR|COMMITTER)_(NAME|EMAIL|DATE))")


# --------------------------------------------------------------------------- #
# Running Git (L12)
# --------------------------------------------------------------------------- #


def _known(repo: str | os.PathLike[str]) -> dict:
    """What ``krun_env`` needs to know to find a program for this repository."""
    return {"main": {"path": str(repo)}}


def _place(repo: str | os.PathLike[str], worktree: str | os.PathLike[str] | None) -> tuple[Path, list[str]]:
    """The folder to start Git in, and the options that name a worktree's repository."""
    if worktree is None or os.path.realpath(worktree) == os.path.realpath(repo):
        return Path(repo), []
    entry = _entry(repo, worktree)
    return Path(worktree), [f"--git-dir={entry}", f"--work-tree={os.path.abspath(worktree)}"]


def _entry(repo: str | os.PathLike[str], worktree: str | os.PathLike[str]) -> Path:
    """``<common>/worktrees/<id>`` of a worktree. The worktree's own ``.git`` is not read."""
    common = common_dir(repo)
    path = os.path.abspath(worktree)
    if os.path.realpath(path) != path:
        raise Refusal("worktree-mismatch", f"the path of worktree {path} contains a link", (path,))
    found = [name for name, recorded in krun_env.worktree_entries(common).items() if str(recorded) == path]
    if len(found) != 1:
        raise Refusal("worktree-mismatch", f"{path} is not a worktree of this repository", (path,))
    return common / "worktrees" / found[0]


def _with_fixed_options(args: tuple[str, ...]) -> list[str]:
    """Add the comparison options of L12 right after the command, so that they apply to it."""
    command, rest = args[0], args[1:]
    added: list[str] = []
    if command == "status" or command in _DIFFS:
        added.append("--ignore-submodules=dirty")
    if command in _COMPARISONS:
        added.extend(_NO_PROGRAMS)
    return [command, *added, *rest]


def git(
    repo: str | os.PathLike[str],
    *args: str,
    worktree: str | os.PathLike[str] | None = None,
    env: Mapping[str, str] | None = None,
    check: bool = True,
    stdin: str | bytes | None = None,
    timeout: float = TIMEOUT,
) -> Completed:
    """Run one Git command in ``<main>``, or in a worktree that ``<common>`` knows.

    ``env`` holds variables to add, not a whole environment. With ``check`` a failure raises
    ``Refusal("git-failed")``.
    """
    if not args or args[0].startswith("-"):
        raise ValueError("the first argument is the Git command; options before it are fixed")
    folder, names = _place(repo, worktree)
    options = [part for name, value in krun_env.safe_git_options(common_dir(repo)) for part in ("-c", f"{name}={value}")]
    argv = [
        krun_env.find_program("git", _known(repo)), "--literal-pathspecs", *options, "--no-pager", *names,
        *_with_fixed_options(args),
    ]
    done = krun_env.run(argv, cwd=folder, env=_environment(repo, env), timeout=timeout, stdin=stdin)
    if check and done.exit != 0:
        raise Refusal("git-failed", _failure(args[0], done), (args[0],))
    return done


def _environment(repo: str | os.PathLike[str], extra: Mapping[str, str] | None) -> dict[str, str]:
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    for name, value in (extra or {}).items():
        if name.startswith("GIT_") and not _CALLER_MAY_SET.fullmatch(name):
            raise ValueError(f"{name} may not be set for a Git call")
        env[name] = value
    env["PATH"] = krun_env.program_path(_known(repo))
    return env


def _failure(command: str, done: Completed) -> str:
    """Git's own reason. Other output is left out, because it can hold file contents."""
    why = "took too long" if done.timed_out else f"failed with exit code {done.exit}"
    reasons = [line for line in done.err.splitlines() if line.startswith(("fatal: ", "error: "))]
    return "\n".join([f"git {command} {why}", *reasons[:5]])


def hook_argv(
    repo: str | os.PathLike[str],
    worktree: str | os.PathLike[str] | None,
    hooks_dir: str | os.PathLike[str],
    name: str,
    args: Iterable[str],
) -> list[str]:
    """The command that runs one hook from ``hooks_dir`` (L26).

    Git hands its options on to a hook. So this passes only ``core.hooksPath``, and no
    ``--literal-pathspecs``, which would make an ordinary scan see no file. ``git`` is named by its
    absolute path, because a hook's ``PATH`` is the operator's.
    """
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name):
        raise ValueError(f"not a hook name: {name!r}")
    if not os.path.isabs(hooks_dir):
        raise ValueError(f"the hook folder must be an absolute path: {hooks_dir}")
    folder, names = _place(repo, worktree)
    return [
        krun_env.find_program("git", _known(repo)), "-C", str(folder), "-c", f"core.hooksPath={os.fspath(hooks_dir)}",
        *names, "hook", "run", name, "--", *args,
    ]


# --------------------------------------------------------------------------- #
# Reading the repository
# --------------------------------------------------------------------------- #


def refs(repo: str | os.PathLike[str]) -> dict[str, str]:
    """Every reference by its full name, with the object it names."""
    listing = git(repo, "for-each-ref", "--format=%(refname) %(objectname)").out
    return dict(line.split(" ") for line in listing.splitlines())


def worktrees(repo: str | os.PathLike[str]) -> dict[str, dict]:
    """Every worktree by path: ``branch`` (short name, None when detached), ``head`` and ``prunable``."""
    found: dict[str, dict] = {}
    for block in git(repo, "worktree", "list", "--porcelain", "-z").out.split("\0\0"):
        facts = dict((line.split(" ", 1) + [""])[:2] for line in block.split("\0") if line)
        if facts:
            branch = facts.get("branch")
            found[os.path.normpath(facts["worktree"])] = {
                "branch": branch.removeprefix("refs/heads/") if branch else None,
                "head": facts.get("HEAD"),
                "prunable": "prunable" in facts,
            }
    return found


def match_worktree(repo: str | os.PathLike[str], path: str | os.PathLike[str], branch: str | None) -> None:
    """Refuse unless Git's own list, the branch and the worktree's ``.git`` file all name this worktree.

    ``branch`` is the short name, or None for a detached worktree. ``path`` has its links resolved.
    """
    where = os.path.abspath(path)
    entry = _entry(repo, where)
    listed = worktrees(repo).get(where)
    if listed is None or listed["prunable"]:
        raise Refusal("worktree-mismatch", f"Git does not list a usable worktree at {where}", (where,))
    if listed["branch"] != branch:
        raise Refusal("worktree-mismatch", f"{where} is on {listed['branch']}, not on {branch}", (where,))
    try:
        pointer = krun_env.read_in(where, ".git").decode("utf-8", "surrogateescape").removesuffix("\n")
    except OSError as error:
        raise Refusal("worktree-mismatch", f"{where}/.git cannot be read", (where,)) from error
    target = os.path.normpath(os.path.join(where, pointer.removeprefix("gitdir: ")))
    if not pointer.startswith("gitdir: ") or target != str(entry):
        raise Refusal("worktree-mismatch", f"{where}/.git names another repository", (where,))


# --------------------------------------------------------------------------- #
# Looking without Git (L12, L13)
# --------------------------------------------------------------------------- #


def _walk(top: Path, skip: str | None = None) -> Iterable[tuple[Path, list[os.DirEntry]]]:
    """``top`` and every folder below it, with its entries, except below a folder named ``skip``.

    Follows no link. A folder that cannot be read is refused.
    """
    waiting = [top]
    while waiting:
        folder = waiting.pop()
        try:
            with os.scandir(folder) as listing:
                entries = sorted(listing, key=lambda entry: entry.name)
        except OSError as error:
            raise Refusal("unreadable-folder", f"{folder} cannot be read: {error.strerror}", (str(folder),)) from error
        yield folder, entries
        waiting.extend(Path(entry.path) for entry in entries if _is_folder(entry) and entry.name != skip)


def _is_folder(entry: os.DirEntry) -> bool:
    return entry.is_dir(follow_symlinks=False) and not entry.is_junction()


def scan_nested(worktree: str | os.PathLike[str], base_submodules: Iterable[str] = ()) -> None:
    """Refuse any ``.git`` file, folder or link below the top folder, naming each. Starts no Git.

    ``base_submodules`` are the submodule paths of the base commit; the ``.git`` directly in one of them
    is allowed. The file system is asked for ``.git`` in each folder, so another spelling that it takes
    for the same name is found too.
    """
    top = Path(worktree)
    allowed = {top / path / ".git" for path in base_submodules}
    nested = [
        folder / ".git" for folder, _ in _walk(top, skip=".git")
        if folder != top and folder / ".git" not in allowed and os.path.lexists(folder / ".git")
    ]
    if nested:
        names = sorted(path.relative_to(top).as_posix() for path in nested)
        raise Refusal("nested-repository", f"another repository inside {top}: {', '.join(names)}", names)


def submodule_files(worktree: str | os.PathLike[str], submodules: Iterable[str]) -> list[str]:
    """Everything inside the submodule folders of a worktree, which must be empty (L13). Starts no Git.

    Git itself lists nothing written there. A submodule path that is itself a file or a link is named too.
    """
    top = Path(worktree)
    found: set[str] = set()
    for submodule in submodules:
        place = krun_env.contained(top, submodule)
        if not os.path.lexists(place):
            continue
        if place.is_symlink() or place.is_junction() or not place.is_dir():
            found.add(place.relative_to(top).as_posix())
            continue
        for folder, entries in _walk(place):
            if not entries and folder != place:
                found.add(folder.relative_to(top).as_posix())
            found.update(Path(entry.path).relative_to(top).as_posix() for entry in entries if not _is_folder(entry))
    return sorted(found)


# --------------------------------------------------------------------------- #
# Git settings (L25)
# --------------------------------------------------------------------------- #


class _Setting(NamedTuple):
    key: str           # section and last part in lower case, as Git prints them
    value: str | None  # None: the key stands alone, which Git reads as true
    origin: str        # "file:<path>", relative to the folder Git ran in


def _settings(repo: str | os.PathLike[str], worktree: str | os.PathLike[str] | None = None) -> list[_Setting]:
    """All settings in effect, without scope ``command``, which holds Kata's own options."""
    listing = git(repo, "config", "--list", "--show-origin", "--show-scope", "-z", worktree=worktree).out
    fields = listing.split("\0")[:-1]
    found = []
    for scope, origin, entry in zip(fields[::3], fields[1::3], fields[2::3], strict=True):
        key, newline, value = entry.partition("\n")
        if scope != "command":
            found.append(_Setting(key, value if newline else None, origin))
    return found


def setting(repo: str | os.PathLike[str], name: str) -> str | None:
    """The operator's value of one setting in ``<main>``, or None. A key without a value gives "true"."""
    section, _, rest = name.partition(".")
    middle, dot, last = rest.rpartition(".")
    wanted = f"{section.lower()}.{middle}{dot}{last.lower()}"
    values = [found.value for found in _settings(repo) if found.key == wanted]
    if not values:
        return None
    return "true" if values[-1] is None else values[-1]


_LFS_COMMANDS = {
    "clean": ("git-lfs clean -- %f",),
    "smudge": ("git-lfs smudge -- %f", "git-lfs smudge --skip -- %f"),
    "process": ("git-lfs filter-process", "git-lfs filter-process --skip"),
}
_BOOLEANS = ("", "true", "yes", "on", "1", "false", "no", "off", "0")


def vet_settings(repo: str | os.PathLike[str], worktree: str | os.PathLike[str] | None) -> list[Problem]:
    """Every Git setting of ``<main>`` and the worktree that could run project code (L25), by name.

    A setting is judged wherever it is written, also when a later one overrides it.
    """
    folders = krun_env.project_folders(repo)
    common = common_dir(repo)
    own_files = {common / "config", common / "config.worktree"}
    places: list[tuple[Path, str | os.PathLike[str] | None]] = [(Path(repo), None)]
    if worktree is not None and _place(repo, worktree)[1]:
        own_files.add(_entry(repo, worktree) / "config.worktree")
        places.append((Path(worktree), worktree))
    problems: dict[Problem, None] = {}
    for folder, tree in places:
        judge = _Judge(repo, folder, folders, own_files)
        for found in _settings(repo, tree):
            problems.update(dict.fromkeys(judge.problems(found)))
    return list(problems)


class _Judge:
    """Decides about single settings, seen from one folder."""

    def __init__(self, repo: str | os.PathLike[str], folder: Path, project: tuple[Path, ...], own_files: set[Path]) -> None:
        self.repo = repo
        self.folder = folder
        self.project = project
        self.own_files = own_files

    def problems(self, found: _Setting) -> Iterable[Problem]:
        section, _, rest = found.key.partition(".")
        middle, _, last = rest.rpartition(".")
        value = found.value or ""
        if section == "filter" and last != "required" and value:
            if value not in _LFS_COMMANDS.get(last, ()):
                yield self._named("git-filter", found, "runs a filter program; only the standard Git LFS commands are allowed")
            elif missing := self._program("git-lfs"):
                yield Problem(missing.code, f"{found.key} needs git-lfs. {missing.message}", (found.key,))
        elif section == "merge" and middle and last == "driver" and value:
            yield self._named("git-merge-driver", found, "runs a merge program")
        elif found.key == "core.fsmonitor" and value.lower() not in _BOOLEANS:
            yield self._named("git-fsmonitor", found, "runs a file monitor program")
        elif (section == "hook" and middle) or last.endswith("hook"):
            yield self._named("git-settings-hook", found, "defines a hook in the settings")
        elif section == "gpg" and last in ("program", "defaultkeycommand") and self._in_project(value):
            yield self._named("git-signing-program", found, "names a signing program inside the project")
        elif section in ("include", "includeif") and last == "path" and self._leads_in(value, self._file(found).parent):
            yield self._named("git-settings-file", found, "loads settings from inside the project")
        file = self._file(found)
        if Path(os.path.realpath(file)) not in self.own_files and krun_env.lies_in(file, self.project):
            yield Problem("git-settings-file", f"Git settings are loaded from {file}, inside the project", (str(file),))

    def _named(self, code: str, found: _Setting, why: str) -> Problem:
        return Problem(code, f"the Git setting {found.key} in {self._file(found)} {why}", (found.key,))

    def _file(self, found: _Setting) -> Path:
        return self.folder / found.origin.removeprefix("file:")

    def _program(self, name: str) -> Refusal | None:
        try:
            krun_env.find_program(name, _known(self.repo))
        except Refusal as refusal:
            return refusal
        except ValueError:  # not the name of a program
            return None
        return None

    def _leads_in(self, value: str, base: Path) -> bool:
        return bool(value) and krun_env.lies_in(base / os.path.expanduser(value), self.project)

    def _in_project(self, value: str) -> bool:
        """True when a command names, by path or through ``PATH``, a file inside the project."""
        try:
            words = shlex.split(value)
        except ValueError:
            words = []
        for word in {value, *words}:
            if "/" in word or os.sep in word:
                if self._leads_in(word, self.folder):
                    return True
            elif word == value or words[:1] == [word]:
                refused = self._program(word)
                if refused is not None and refused.code == "program-in-project":
                    return True
            elif (self.folder / word).exists():
                return True
        return False


# --------------------------------------------------------------------------- #
# Proving that Git can be written (L12)
# --------------------------------------------------------------------------- #


def prove_writable(repo: str | os.PathLike[str], token: str) -> None:
    """Create and delete ``refs/kata/preflight-<token>``. ``token`` is 4 hex characters.

    Raises ``Refusal`` with exit 4 when Git cannot be written from here.
    """
    if not re.fullmatch(r"[0-9a-f]{4}", token):
        raise ValueError(f"not 4 hex characters: {token!r}")
    name = f"refs/kata/preflight-{token}"
    # The empty tree exists in every repository, also in one without a commit.
    tree = git(repo, "hash-object", "-w", "-t", "tree", "--stdin", check=False)
    done = tree
    if tree.exit == 0:
        done = git(repo, "update-ref", name, tree.out.strip(), "", check=False)
    if done.exit == 0:
        done = git(repo, "update-ref", "-d", name, tree.out.strip(), check=False)
    if done.exit != 0:
        raise Refusal("git-not-writable", f"Git cannot be written from here. {_failure('update-ref', done)}", (name,), exit=4)


# --------------------------------------------------------------------------- #
# What only a linked worktree knows
# --------------------------------------------------------------------------- #

_REFLOG_LINE = re.compile(rb"([0-9a-f]{40,64}) ([0-9a-f]{40,64}) ")


def history(log: Path, *, strict: bool = True) -> set[str]:
    """Every commit that a history file (reflog) of Git names, old and new. A damaged line is refused, or passed over without ``strict``."""
    try:
        lines = log.read_bytes().split(b"\n")
    except FileNotFoundError:
        return set()
    found: set[str] = set()
    for line in filter(None, lines):
        known = _REFLOG_LINE.match(line)
        if known is None and strict:
            raise Refusal("history-damaged", f"{log} is damaged", (str(log),))
        if known:
            found.update(known[number].decode() for number in (1, 2) if known[number].strip(b"0"))
    return found


def branch_histories(common: Path) -> set[str]:
    """Every commit in the histories of the branches. They stay when a worktree goes. The stash is shared and says nothing here."""
    top = common / "logs" / "refs"
    return set().union(*(history(Path(folder, name), strict=False) for folder, _, names in os.walk(top) for name in names if (Path(folder), name) != (top, "stash")))


def commits_only_here(repo: str | os.PathLike[str], entry: Path) -> list[str]:
    """The commits that only the history of one worktree still knows. ``entry`` is Git's folder for it. Git deletes that history with the worktree."""
    def missing(commits: Iterable[str], *known: str) -> list[str]:
        given = "".join([*(f"{commit}\n" for commit in commits), *(f"^{commit}\n" for commit in known)])
        return git(repo, "rev-list", "--ignore-missing", "--stdin", "--not", "--branches", "--tags", "--remotes", stdin=given).out.split()

    own = history(entry / "logs" / "HEAD")
    lost = missing(own) if own else []
    return missing(lost, *branch_histories(common_dir(repo))) if lost else []


def points_to(folder: Path, entry: Path) -> bool:
    """True when the ``.git`` file of a folder names Git's folder of this worktree."""
    try:
        text = krun_env.read_in(folder, ".git").decode("utf-8", "surrogateescape").removesuffix("\n")
    except (OSError, Refusal):
        return False
    there = os.path.join(folder, text.removeprefix("gitdir: "))
    return text.startswith("gitdir: ") and os.path.normcase(os.path.normpath(there)) == os.path.normcase(os.path.normpath(entry))


def moved_to(path: Path, entry: Path) -> str:
    """The folder beside a missing worktree that says it is this worktree, or ""."""
    with contextlib.suppress(OSError), os.scandir(path.parent) as entries:
        for one in entries:
            if one.is_dir(follow_symlinks=False) and not one.is_junction() and points_to(Path(one.path), entry):
                return one.path
    return ""
