"""krun_packages.py - approved package installs, and where a check's Python loads the project's modules from.

``op_install_packages`` provides the packages that a task's changed package files ask for. Kata installs with npm and
uv only, after the operator approved a text that names the folder and every host. For any other manager it prepares the
folder and the operator installs. It never installs inside the project: a worker can write there, and a package
manager also reads the folders above its own. So everything goes into the run's package folder, and worktrees link to it.

An editable install points at the main checkout, so a check in a worktree could test the wrong copy.
``import_origins`` finds that out before anything is built. The project's folders are only listed here;
the environment's own Python runs in the sandbox and looks the modules up there. Every program is
started through ``Deps.run``.

Contract: DESIGN L28, L29 and L23, with AM-21, AM-31, AM-33, AM-35, AM-41, AM-52 and AM-53.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shutil
from argparse import Namespace
from collections.abc import Collection, Iterable, Iterator, Mapping
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, NamedTuple

import yaml

import krun_env
import krun_git
import krun_record
import lockfiles
import package_links
from krun_env import (
    DEFAULT_DEPS,
    REBUILDABLE_DIRS,
    Completed,
    Deps,
    OpResult,
    Problem,
    Question,
    Refusal,
    lies_in,
    source_folders,
)
from krun_sandbox import confined

if TYPE_CHECKING:
    from krun_record import Run

#: Seconds for one look-up, which starts Python once.
LOOK_WAIT = 120.0

#: Characters of module names in one call. Windows allows 32,767 for a whole command line.
NAMES_PER_CALL = 12_000

_MARK = "kata-origins:"

#: Runs inside the sandbox, in the environment's Python (tried with 3.9 and 3.13 to 3.15), as
#: ``-E -S -B -c <this> <main> <root> <module>...``. It prints one ``(origin, shadow)`` for each module.
#:
#: ``-E`` and ``-S`` keep Python from reading ``PYTHONPATH`` and the environment's ``.pth`` files at the start. The
#: script then does both itself, in Python's order. ``Shield`` is there for whatever the environment imports on the way,
#: from a ``.pth`` file for example: it passes over the project's folders.
#: The script asks Python's finders for each module and never imports one. A folder that is only searched gets an empty
#: stand-in, because the finders look up the package above by name.
_FINDER = r'''
import sys
sys.path[:] = [entry for entry in sys.path if entry]
import os, site
project = [os.path.join(os.path.realpath(folder), "") for folder in sys.argv[1:3]]
value = os.environ.get("PYTHONPATH")
sys.path[:0] = [os.path.abspath(entry) for entry in value.split(os.pathsep)] if value else []

def allowed(entry):
    real = os.path.join(os.path.realpath(entry), "")
    return real.startswith(os.path.join(os.path.realpath(sys.prefix), "")) or not real.startswith(tuple(project))

class Shield:
    @staticmethod
    def find_spec(name, path=None, target=None):
        return finder.find_spec(name, [entry for entry in (sys.path if path is None else path) if allowed(entry)], target)

finder = sys.meta_path[-1]
sys.meta_path[-1] = Shield
site.main()

known = {}

def look(name):
    """(origin, folders of the package, origin of a real package above it)"""
    if name not in known:
        known[name] = search(name)
    return known[name]

def search(name):
    above = name.rpartition(".")[0]
    origin, path, shadow = look(above) if above else (None, None, None)
    shadow = shadow or origin
    if above and path is None:
        return None, None, shadow
    made = sys.modules.get(name)
    if getattr(made, "__path__", None) is not None and getattr(made, "__file__", None) is None:
        return None, made.__path__, shadow
    finders = [finder if each is Shield else each for each in sys.meta_path]
    specs = (each.find_spec(name, path) for each in finders if hasattr(each, "find_spec"))
    spec = next((spec for spec in specs if spec is not None), None)
    if spec is None:
        return None, None, shadow
    folders = spec.submodule_search_locations
    if folders is None:
        return spec.origin or "an unnamed loader", None, shadow
    if name not in sys.modules:
        sys.modules[name] = type(sys)(name)
        sys.modules[name].__path__ = folders
    return spec.origin, folders, shadow

answers = []
for name in sys.argv[3:]:
    origin, folders, shadow = look(name)
    answers.append((origin or next(iter(folders or ()), None), shadow))
print("\n" + MARK + ascii(answers))
'''.replace("MARK", repr(_MARK))


def import_origins(
    run: Run, root: str | os.PathLike[str], env: Mapping[str, str], *, deps: Deps = DEFAULT_DEPS
) -> list[Problem]:
    """Every project module that a check in ``root`` with ``env`` would not load from ``root``.

    ``env`` is the one of ``krun_env.check_env``: its ``KATA_CHECK_PYTHON`` names the environment. Nothing is
    imported, and nothing runs outside the sandbox. An empty list means that every module comes from ``root``, or
    that the project has no Python module. The codes are:

    - ``no-environment``: there are modules, but no Python to run them with. ``items`` are the modules.
    - ``origin-outside``: ``items`` are the module and the place it would be loaded from.
    - ``module-not-found``: the module is not on the import path. ``items`` are the module and its file.
    - ``origins-unknown``: the look-up failed, so nothing is known. ``items`` are the modules.

    Three cases are left out on purpose, because no wrong copy of the project is loaded: a file with the name of a
    module that is part of Python itself (``time.py``), a package at the top of a checkout that is no source folder
    and is found nowhere, and a file in a folder without ``__init__.py`` whose name belongs to an installed package
    (``alembic/env.py`` beside an installed ``alembic``).
    """
    modules, unlisted = _project_modules(Path(root))
    if not modules:
        return []
    names = tuple(modules)
    python = env.get("KATA_CHECK_PYTHON")
    if not python or not os.path.isfile(python):
        where = f"{python} does not exist" if python else "the project names none"
        first = f"{names[0]} ({modules[names[0]]})"
        return [Problem("no-environment", f"No Python environment for {first} and the project's other modules: {where}", names)]
    problems = []
    waiting = list(_groups(names))
    while waiting:
        group = waiting.pop(0)
        argv = [python, "-E", "-S", "-B", "-c", _FINDER, str(run.record["main"]["path"]), os.fspath(root), *group]
        try:
            done = confined(run, root, argv, env, LOOK_WAIT, deps=deps)
        except krun_env.Refusal as refused:
            if refused.code != "command-too-long" or len(group) < 2:
                raise
            half = len(group) // 2  # on Windows the import path and the rules for files need a part of the same line
            waiting[:0] = [group[:half], group[half:]]
            continue
        answers = _read_answers(done, len(group))
        if answers is None:
            why = "it ran out of time" if done.timed_out else f"exit code {done.exit}"
            problems.append(Problem("origins-unknown", f"{python} did not tell where the project's modules load from: {why}", group))
            continue
        for name, (origin, shadow) in zip(group, answers, strict=True):
            if origin is None:
                if shadow is None and name not in unlisted:
                    file = modules[name]
                    problems.append(Problem("module-not-found", f"{name} ({file}) is not on the import path of {python}", (name, file)))
            elif origin in ("built-in", "frozen"):
                continue  # Python's own module, the same in every checkout
            elif not os.path.isabs(origin) or not lies_in(origin, [root]):  # not absolute: a finder that names no file
                problems.append(Problem("origin-outside", f"{name} would be loaded from {origin}, not from {root}", (name, origin)))
    return problems


def _groups(names: tuple[str, ...]) -> Iterator[tuple[str, ...]]:
    """``names`` in parts that each fit on a command line."""
    group: list[str] = []
    for name in names:
        if group and sum(len(each) + 1 for each in group) + len(name) > NAMES_PER_CALL:
            yield tuple(group)
            group = []
        group.append(name)
    yield tuple(group)


def _read_answers(done: Completed, count: int) -> list[tuple[str | None, str | None]] | None:
    """What the finder printed, or None when it is not exactly one answer for each module."""
    if done.timed_out or done.exit != 0:
        return None
    lines = [line for line in done.out.splitlines() if line.startswith(_MARK)]
    try:
        answers = ast.literal_eval(lines[-1].removeprefix(_MARK)) if lines else None
    except (ValueError, SyntaxError):
        return None
    if not isinstance(answers, list) or len(answers) != count:
        return None
    good = all(
        isinstance(answer, tuple) and len(answer) == 2 and all(part is None or isinstance(part, str) for part in answer)
        for answer in answers
    )
    return answers if good else None


# --------------------------------------------------------------------------- #
# The project's modules, from its file names only
# --------------------------------------------------------------------------- #


def _project_modules(root: Path) -> tuple[dict[str, str], set[str]]:
    """The importable modules of a checkout with their files, and which of them no source folder holds.

    The source folders are those of L29. The top of the checkout is one only with a ``pyproject.toml``. Without
    it, its packages still count, because an older editable install can lead them to the main checkout.
    """
    folders = source_folders(root)
    modules: dict[str, str] = {}
    for folder in folders:
        for name, file in _modules_in(Path(folder)):
            modules.setdefault(name, file)
    unlisted = set()
    if str(root) not in folders:
        for name in sorted(os.listdir(root)):
            file = root / name / "__init__.py"
            if name.isidentifier() and name not in modules and name not in _not_source() and file.is_file():
                modules[name] = str(file)
                unlisted.add(name)
    return modules, unlisted


def _not_source() -> set[str]:
    from graph_gen import _NON_SOURCE_ROOTS  # here, because it loads the parser

    return _NON_SOURCE_ROOTS


def _modules_in(folder: Path, prefix: str = "") -> Iterator[tuple[str, str]]:
    """The modules of one folder: files, packages, and what lies in folders without ``__init__.py``.

    A package is one module, because its parts come from the same place. A folder without ``__init__.py`` has
    no place of its own, so each module in it counts. Left out are names that Python cannot import, caches and
    environments, ``src`` folders and folders of another ``pyproject.toml``, whose modules have shorter names, and test
    and example folders, which test runners load by path. A linked folder counts only when it is a package.
    """
    for entry in sorted(os.listdir(folder)):
        place = folder / entry
        name = entry.removesuffix(".py")
        if not name.isidentifier() or name in ("__init__", "__main__"):
            continue
        if entry != name:
            if place.is_file():
                yield prefix + name, str(place)
        elif (place / "__init__.py").is_file():
            yield prefix + name, str(place / "__init__.py")
        elif (
            place.is_dir() and not place.is_symlink() and not place.is_junction()
            and name not in REBUILDABLE_DIRS and not (place / "pyvenv.cfg").is_file()
            and name != "src" and not (place / "pyproject.toml").is_file() and (prefix or name not in _not_source())
        ):
            yield from _modules_in(place, f"{prefix}{name}.")


# --------------------------------------------------------------------------- #
# Installing packages (L28, L29)
# --------------------------------------------------------------------------- #

#: Seconds for an install, and for a program that only reads.
INSTALL_WAIT = 1800.0
READ_WAIT = 120.0

_NPM_INSTALL = ("ci", "--ignore-scripts", "--allow-git=none")
#: Without the last option npm may ask its registry for a newer npm, before anybody has approved a contact.
_NPM_LOOK = ("config", "ls", "-l", "--no-update-notifier")
_UV_EXPORT = ("export", "--frozen", "--no-python-downloads", "--no-emit-project", "--no-emit-workspace")
_UV_ALONE = ("--no-config", "--no-python-downloads")

_PACKAGE, _NPMRC, _PYPROJECT, _PNPM_WORKSPACE = "package.json", ".npmrc", "pyproject.toml", "pnpm-workspace.yaml"
_NODE_FILES = frozenset({_PACKAGE, _NPMRC, _PNPM_WORKSPACE, *lockfiles.MANAGER_LOCKS, ".yarnrc.yml", ".yarnrc", "bunfig.toml"})
_PYTHON_FILES = frozenset({_PYPROJECT, lockfiles.UV_LOCK})
#: Files that another manager runs as programs. They are named and not copied; so is everything below ``.yarn``.
_PROGRAMS = frozenset({".pnpmfile.cjs", ".pnpmfile.mjs", "yarn.config.cjs"})


def op_install_packages(run: Run, args: Namespace) -> OpResult:
    """``--task --approved``. Provides the packages that the package files in the task's worktree ask for.

    Without ``--approved`` it checks and copies the files, and asks (exit 3). With it, it installs exactly what that
    question showed; when a file or a host is another one since, it asks again. A set that was installed gets the
    links of the task's own worktree and of the integration worktree; other worktrees keep theirs. An environment goes
    into ``packages.python``. Unattended, a question also parks the task.

    The kinds of packages whose files the task changed are provided, or all of them when it changed none.
    ``data``: ``task``, ``set``, ``python`` (each None when this call provided none), ``links`` (worktree to number of
    links), ``files`` (what was copied). A failed install exits 1 with ``failed`` and ``output``; its folder is gone then.
    """
    task, approved = args.task, args.approved
    attempt = _resting_attempt(run, task)
    if approved is not None and not approved.strip():
        raise Refusal("no-answer", "--approved needs the operator's own words")
    integration = run.record["integration"]["path"]
    if not integration:
        raise Refusal("no-integration", "this run has no integration worktree yet")
    if judging := [str(one["id"]) for one in krun_record.open_fingerprints(run)]:
        raise Refusal("fingerprint-open", "a role is reading the integration worktree. Links to a new set would make its result void. "
                      f"Compare fingerprint {', '.join(judging)} first", judging)
    place = krun_env.outside_folder(run.repo, run.record["runId"], "packages", run.deps)
    parts = _parts(run, task, _read_files(run, attempt))
    for part in parts:
        part.check()

    prepared = [_prepare(run, place, part) for part in parts]
    waiting = [each for each in prepared if each.fresh or (approved is None and each.stage != _SCRIPTS)]
    if waiting:
        for each in prepared:
            if each.stage == _SCRIPTS:  # the coming answer is to this question, not to the one about scripts
                _set_stage(run, each.part, each.item, _INSTALLED, each.text)
        _ask(run, task, "install-packages", "\n\n".join(each.text for each in waiting), ("approve", "stop"),
             sorted({host for each in waiting for host in each.part.hosts}))
    for each in prepared:
        if each.stage == _ASKED:
            failed = _install(run, each)
            if failed is not None:
                return _failure(task, failed)
    for each in prepared:
        _ask_about_scripts(run, task, each, approved)

    new_set = next((each.folder for each in prepared if each.part.gives == "set"), None)
    python = next((each.folder / "venv" for each in prepared if each.part.gives == "python"), None)
    made: dict[str, int] = {}
    if new_set is not None:
        _replace_links(run, (attempt["path"], integration), new_set)
        made = {path: len(run.record["packages"]["links"][path]) for path in (attempt["path"], integration)}
        run.record["packages"]["set"] = str(new_set)
    if python is not None:
        run.record["packages"]["python"] = str(python)
    for each in prepared:
        if each.item is not None:
            krun_record.set_item(run, each.item, "created", each.part.label)
    data = {
        "task": task, "set": new_set and str(new_set), "python": python and str(python), "links": made,
        "files": sorted({name for part in parts for name in part.files}), "commit": None,
    }
    return OpResult(data, notes=tuple(note for each in prepared for note in each.part.notes(each.folder)))


def _resting_attempt(run: Run, task: str) -> dict:
    """The task's latest attempt. Its worker must have ended its turn, because its links are replaced (AM-53)."""
    state = krun_record.task_state(run, task)
    attempts = run.record["tasks"].get(task, {}).get("attempts")
    if not attempts:
        raise Refusal("not-started", f"task {task} has no worktree yet", (str(task),))
    if state == "running":
        raise Refusal("task-running", f"task {task} is running. Its worker must have ended its turn before packages are "
                      "installed", (task,))
    if state == "parked":
        raise Refusal("task-parked", f"task {task} waits for the answer to a question. Record that answer first", (task,))
    return attempts[-1]


def _ask(run: Run, task: str, code: str, text: str, options: Iterable[str], items: Iterable[str]) -> None:
    """Raise the question. Unattended nobody is there to answer, so it is recorded and the task is parked."""
    options = tuple(options)
    if not run.record["attended"]:
        krun_record.ask(run, "task", text, options, task=task)
        run.save()
    raise Question(code, text, options, items)


def _failure(task: str, done: Completed) -> OpResult:
    output = (done.err.strip() or done.out.strip())[-2000:]
    command = [os.path.basename(done.argv[0]), *done.argv[1:]]
    why = "took too long" if done.timed_out else f"failed with exit code {done.exit}"
    note = f"{' '.join(command[:2])} {why}. Its folder was removed and nothing else changed. Installing again needs a new approval."
    return OpResult({"task": task, "failed": command, "output": output, "files": [], "commit": None}, 1, (note,))


# --------------------------------------------------------------------------- #
# The package files of a worktree
# --------------------------------------------------------------------------- #


class _Files(NamedTuple):
    """What a worktree says about its packages. Names are relative to the worktree."""

    data: dict[str, bytes]
    programs: list[str]
    changed: set[str]     # by this task, deleted ones too
    since_start: set[str]  # since the starting commit of the run


def _read_files(run: Run, attempt: Mapping) -> _Files:
    worktree = Path(attempt["path"])
    krun_git.match_worktree(run.repo, worktree, attempt["branch"])

    def names(*command: str) -> list[str]:
        return [name for name in krun_git.git(run.repo, *command, "-z", worktree=worktree).out.split("\0") if name]

    untracked = names("ls-files", "--others", "--exclude-standard")
    data, programs = {}, []
    for name in sorted({*names("ls-files", "--cached"), *untracked}):
        path = PurePosixPath(name)
        if path.name in _PROGRAMS or ".yarn" in path.parts[:-1]:
            programs.append(name)
        elif path.name in _NODE_FILES | _PYTHON_FILES:
            try:
                data[name] = krun_env.read_in(worktree, name)
            except FileNotFoundError:  # deleted and not staged
                pass
    changed, since_start = (
        {name for name in (*names("diff", "--name-only", commit), *untracked)
         if PurePosixPath(name).name in _NODE_FILES | _PYTHON_FILES}
        for commit in (attempt["base"], run.record["start"]["commit"])
    )
    return _Files(data, programs, changed, since_start)


def _text(files: _Files, name: str) -> str:
    try:
        return files.data[name].decode("utf-8")
    except UnicodeDecodeError as error:
        raise Refusal("packages-refused", f"{name} is not UTF-8 text", (name,)) from error


def _join(folder: str, name: str) -> str:
    return (PurePosixPath(folder) / name).as_posix()


def _is_below(name: str, folder: str) -> bool:
    return PurePosixPath(name).is_relative_to(folder)


def _above(name: str, folders: Iterable[str]) -> str | None:
    """The deepest of ``folders`` that holds ``name``."""
    holding = (folder for folder in folders if _is_below(name, folder))
    return max(holding, key=lambda folder: len(PurePosixPath(folder).parts), default=None)


def _folders_with(files: _Files, names: Collection[str]) -> set[str]:
    return {PurePosixPath(name).parent.as_posix() for name in files.data if PurePosixPath(name).name in names}


def _node_roots(files: _Files) -> list[str]:
    """The folders to install in: each with a lockfile, and an outermost ``package.json`` without one.

    A lockfile in a member of another project's workspace is not used by any manager.
    """
    packages = _folders_with(files, {_PACKAGE})
    locked = packages & _folders_with(files, lockfiles.MANAGER_LOCKS)
    roots = locked | {folder for folder in packages if _above(folder, packages - {folder}) is None}
    members = {_join(root, member) for root in roots for member in _workspace(files, root)}
    return sorted(roots - members)


def _workspace(files: _Files, root: str) -> set[str]:
    """The project's own packages in the workspace of ``root``, relative to it."""
    patterns = lockfiles.workspace_patterns(_as_mapping(files, _join(root, _PACKAGE), json.loads))
    more = _as_mapping(files, _join(root, _PNPM_WORKSPACE), yaml.safe_load).get("packages")
    patterns += [str(pattern) for pattern in more] if isinstance(more, list) else []
    found = set()
    for folder in _folders_with(files, {_PACKAGE}) - {root}:
        if _is_below(folder, root):
            rel = PurePosixPath(folder).relative_to(root).as_posix()
            if _matches(rel, [pattern for pattern in patterns if not pattern.startswith("!")]) and not _matches(
                rel, [pattern[1:] for pattern in patterns if pattern.startswith("!")]
            ):
                found.add(rel)
    return found


def _as_mapping(files: _Files, name: str, load) -> dict:
    """The content of a file, or ``{}`` when it is missing or not a mapping. Who uses the file refuses a damaged one."""
    try:
        value = load(files.data[name].decode("utf-8"))
    except (KeyError, ValueError, RecursionError, yaml.YAMLError):
        return {}
    return value if isinstance(value, dict) else {}


def _matches(folder: str, patterns: Iterable[str]) -> bool:
    """True when a workspace pattern names ``folder``. Knows ``*``, ``**``, ``?``, ``[...]`` and ``{a,b}``."""

    def fits(names: tuple[str, ...], parts: tuple[str, ...]) -> bool:
        if not parts:
            return not names
        if parts[0] == "**":
            return any(fits(names[count:], parts[1:]) for count in range(len(names) + 1))
        return bool(names) and fnmatchcase(names[0], parts[0]) and fits(names[1:], parts[1:])

    return any(fits(PurePosixPath(folder).parts, PurePosixPath(each).parts) for pattern in patterns for each in _spelled_out(pattern))


def _spelled_out(pattern: str) -> list[str]:
    choice = re.search(r"\{([^{}]*,[^{}]*)\}", pattern)
    if not choice:
        return [pattern]
    return [each for part in choice[1].split(",") for each in _spelled_out(pattern[:choice.start()] + part + pattern[choice.end():])]


# --------------------------------------------------------------------------- #
# What has to be provided
# --------------------------------------------------------------------------- #


def _parts(run: Run, task: str, files: _Files) -> list[_Part]:
    """One part for the JavaScript packages, one for each Python project. Refused when there is nothing to provide."""
    node, python = _node_roots(files), _python_roots(files)
    by_task = {
        "node": {_above(name, node) for name in files.changed if PurePosixPath(name).name in _NODE_FILES} - {None},
        "python": {_above(name, python) for name in files.changed if PurePosixPath(name).name in _PYTHON_FILES} - {None},
    }
    everything = not (by_task["node"] or by_task["python"])
    main = Path(run.record["main"]["path"])
    source = Path(run.record["packages"]["set"] or main)

    def chosen(kind: str, roots: list[str], installed: Collection[str]) -> list[str]:
        """A set replaces the old one as a whole, so what is installed now belongs to it. Samples in a test folder do not."""
        if not everything and not by_task[kind]:
            return []
        return [root for root in roots if root in by_task[kind] or root in installed] or roots

    node = chosen("node", node, {root for root in node if (source / root / "node_modules").is_dir()})
    python = chosen("python", python, {root for root in python if (main / root / ".venv").is_dir()})
    parts: list[_Part] = []
    if node:
        managers = {root: _manager(files, root) for root in node}
        kind = _Npm if set(managers.values()) == {"npm"} else _Operator
        parts.append(kind(run, task, files, managers))
    locked = [root for root in python if _join(root, lockfiles.UV_LOCK) in files.data]
    if locked and len(python) > 1:
        raise Refusal("several-python-projects", "all checks of a run use one approved environment, and this project has "
                      f"more than one Python project: {', '.join(python)}", python)
    parts += [(_Uv if root in locked else _PlainPython)(run, task, files, {root: "uv"}) for root in python]
    if not parts:
        raise Refusal("nothing-to-install", f"the worktree of task {task} has no {_PACKAGE} and no {_PYPROJECT}")
    return parts


def _python_roots(files: _Files) -> list[str]:
    """Each folder with a ``uv.lock``, and an outermost ``pyproject.toml`` that belongs to none of these."""
    projects = _folders_with(files, {_PYPROJECT})
    locked = projects & _folders_with(files, {lockfiles.UV_LOCK})
    return sorted(locked | {folder for folder in projects if _above(folder, (projects - {folder}) | locked) is None})


def _manager(files: _Files, root: str) -> str:
    present = [name for name in lockfiles.MANAGER_LOCKS if _join(root, name) in files.data]
    name = _join(root, _PACKAGE)
    try:
        return lockfiles.manager_of(_text(files, name), present)
    except lockfiles.LockError as error:
        raise Refusal("packages-refused", f"{name}: {error}", (name,)) from error


class _Part:
    """Packages that one program installs into one folder."""

    gives: str | None = None  # "set" or "python"

    def __init__(self, run: Run, task: str, project: _Files, managers: Mapping[str, str]) -> None:
        self.run, self.project, self.managers = run, project, managers
        self.roots = list(managers)
        self.files = self._wanted()  # name in the worktree -> name in the folder
        self.hosts: list[str] = []
        self.label = f"{self.program()} packages for task {task}"

    def program(self) -> str:
        return "npm"

    def _wanted(self) -> dict[str, str]:
        """For JavaScript: the files beside each root's ``package.json``, and the ``package.json`` of its own packages."""
        names = [_join(root, name) for root in self.roots for name in sorted(_NODE_FILES)]
        names += [_join(folder, _PACKAGE) for folder in self.package_folders()]
        return {name: name for name in names if name in self.project.data}

    def package_folders(self) -> list[str]:
        own = {root: sorted(_workspace(self.project, root)) for root in self.roots}
        return [folder for root in self.roots for folder in [root, *(_join(root, each) for each in own[root])]]

    def check(self) -> None:
        """Refuse what can be refused before anything is made or started."""

    def text(self, folder: Path) -> str:
        """What the operator is asked. Refuses the rest of what is refused, and sets ``hosts``."""
        raise NotImplementedError

    def install(self, folder: Path) -> Completed | None:
        """Install after the approval. Returns the call that failed, or None."""
        raise NotImplementedError

    def scripts(self, folder: Path) -> list[str]:
        """Installed packages with an install script that was not run."""
        return []

    def notes(self, folder: Path) -> list[str]:
        return []

    def changed_text(self) -> str:
        names = sorted(name for name in self.files if name in self.project.since_start)
        if not names:
            return "No copied file differs from the run's starting commit."
        return f"These files differ from the run's starting commit: {', '.join(names)}."


class _Npm(_Part):
    gives = "set"

    def check(self) -> None:
        for root in self.roots:
            if not self._locks(root):
                name = _join(root, _PACKAGE)
                raise Refusal("no-lockfile", f"{name} has no package-lock.json, and npm installs only what a lockfile names", (name,))
        krun_env.find_program("npm", self.run.record, environ=self.run.deps.environ, os_name=self.run.deps.os_name)
        self._refuse(self._bad_files(None))

    def _locks(self, root: str) -> list[str]:
        return [_join(root, name) for name in lockfiles.NPM_LOCKS if _join(root, name) in self.files]

    def _bad_files(self, registries: Mapping[str, list[str]] | None) -> list[str]:
        """Every refusal with its file. ``registries`` None looks only at what needs no answer from npm."""
        refused = []
        for root in self.roots:
            workspace = _workspace(self.project, root)
            for name in self._locks(root):
                known = None if registries is None else registries[root]
                refused += [f"{name}: {each}" for each in lockfiles.check_lock(name, _text(self.project, name), workspace, known)]
            for own in [".", *sorted(workspace)]:
                name = _join(_join(root, own), _PACKAGE)
                refused += [f"{name}: {each}" for each in lockfiles.check_package(_text(self.project, name), own, workspace)]
            settings = _join(root, _NPMRC)
            if settings in self.files:
                refused += [f"{settings}: {each}" for each in lockfiles.check_npmrc(_text(self.project, settings))]
        return refused

    def _refuse(self, refused: list[str]) -> None:
        if refused:
            raise Refusal("packages-refused", f"npm is not started because of: {'; '.join(refused)}", refused)

    def text(self, folder: Path) -> str:
        registries = {root: self._registries(folder / root, root) for root in self.roots}
        self._refuse(self._bad_files(registries))
        locks = [name for root in self.roots for name in self._locks(root)]
        self.hosts = sorted({*lockfiles.hosts_of(address for each in registries.values() for address in each),
                             *(host for name in locks for host in lockfiles.hosts(name, _text(self.project, name)))})
        places = ", ".join(str(folder / root) for root in self.roots)
        return (
            f"May Kata install npm packages? It runs `npm {' '.join(_NPM_INSTALL)}` in {places}, outside the project, and then "
            f"links the packages into the worktrees. It contacts: {', '.join(self.hosts)}.\n"
            f"Kata checked {', '.join(self.files)}: every package is an archive from one of these registries with an integrity "
            f"value. No script of a package runs. Kata does not judge the packages themselves.\n{self.changed_text()}"
        )

    def _registries(self, folder: Path, root: str) -> list[str]:
        """The registries in use: npm's own, those of the project, and those that npm reports for this folder."""
        done = self._npm(folder, _NPM_LOOK, READ_WAIT)
        if done.exit != 0:
            raise Refusal("npm-unusable", f"npm does not tell its settings (exit code {done.exit})", ("npm",))
        if not re.search(r"^(?:; )?allow-git = ", done.out, re.MULTILINE):
            raise Refusal("npm-too-old", "this npm has no setting allow-git, so Kata cannot keep it from fetching with Git. "
                          "Update npm.", ("npm",))
        # A line that starts with ";" is a value that another file overrides.
        reported = [json.loads(value) for value in re.findall(r'^(?:@[^\s:]+:)?registry = (".*")$', done.out, re.MULTILINE)]
        if bad := lockfiles.hosts_of(address for address in reported if not lockfiles.is_web_address(address)):
            raise Refusal("registry-refused", f"npm is set to a registry that is not a plain https address: {', '.join(bad)}", bad)
        settings = _join(root, _NPMRC)
        own = lockfiles.npmrc_registries(_text(self.project, settings)) if settings in self.files else []
        return list(dict.fromkeys([lockfiles.NPM_REGISTRY, *own, *reported]))

    def _npm(self, folder: Path, arguments: Iterable[str], timeout: float) -> Completed:
        return _start(self.run, "npm", arguments, folder, timeout)

    def install(self, folder: Path) -> Completed | None:
        for root in self.roots:
            done = self._npm(folder / root, _NPM_INSTALL, INSTALL_WAIT)
            if done.exit != 0:
                return done
        return None

    def scripts(self, folder: Path) -> list[str]:
        packages = (each for own in self.package_folders() for each in _installed(folder / own / "node_modules"))
        return sorted({name for name, place in packages if _has_install_script(place)})


def _installed(modules: Path) -> Iterator[tuple[str, Path]]:
    """Every installed package below one ``node_modules``, at any depth, with its folder. Links are left out."""
    if not modules.is_dir():
        return
    for entry in sorted(modules.iterdir()):
        inner = sorted(entry.iterdir()) if entry.name.startswith("@") and entry.is_dir() else [entry]
        for place in inner:
            if place.name.startswith(".") or place.is_symlink() or place.is_junction() or not place.is_dir():
                continue
            yield (place.name if place is entry else f"{entry.name}/{place.name}"), place
            yield from _installed(place / "node_modules")


def _package_json(folder: Path) -> dict:
    try:
        value = json.loads((folder / _PACKAGE).read_bytes())
    except (OSError, ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def _has_install_script(folder: Path) -> bool:
    """npm would run one of these scripts, or build a package that has a ``binding.gyp``."""
    scripts = _package_json(folder).get("scripts")
    named = isinstance(scripts, dict) and any(scripts.get(name) for name in ("preinstall", "install", "postinstall"))
    return named or (folder / "binding.gyp").is_file()


class _Operator(_Part):
    """A project of another manager. Kata starts none (AM-52): it prepares the folder, and later looks at the result."""

    gives = "set"

    def program(self) -> str:
        return " and ".join(sorted(set(self.managers.values()) - {"npm"}))

    def text(self, folder: Path) -> str:
        places = ", ".join(f"{folder / root} ({manager})" for root, manager in self.managers.items())
        own = [name for name in self.project.programs if any(_is_below(name, root) for root in self.roots)]
        left = f" It did not copy these, because {self.program()} would run them: {', '.join(own)}." if own else ""
        return (
            f"This project uses {self.program()}, and Kata installs JavaScript packages with npm only. Please install them "
            f"yourself in {places}, outside the project, and then answer. Install there and not in the "
            "project. Kata then links the packages into the worktrees.\n"
            f"Kata copied {', '.join(self.files)} to that folder and did not check these files, so look at them first.{left}\n"
            f"{self.changed_text()}"
        )

    def install(self, folder: Path) -> Completed | None:
        """Refuses an incomplete install. The folder stays, so the operator can finish it."""
        missing = [] if self._without_folders(folder) else self._missing(folder)
        if missing:
            raise Refusal("packages-missing", f"not installed in {folder}: {', '.join(missing)}. Finish the install there with "
                          f"{self.program()}, then repeat this call", missing)
        return None

    def _without_folders(self, folder: Path) -> bool:
        """Yarn Plug'n'Play has no package folders to look for. ``link_tree`` refuses it and says what to set."""
        return any((folder / root / name).is_file() for root in self.roots for name in (".pnp.cjs", ".pnp.js"))

    def _missing(self, folder: Path) -> list[str]:
        """Dependencies that a ``package.json`` names and Node would not find from there.

        Optional and peer dependencies may be absent from a complete install, so they do not count.
        """
        missing = set()
        for own in self.package_folders():
            package = _package_json(folder / own)
            optional = package.get("optionalDependencies")
            levels = [folder / level / "node_modules" for level in (PurePosixPath(own), *PurePosixPath(own).parents)]
            for kind in ("dependencies", "devDependencies"):
                wanted = package.get(kind)
                for name in wanted if isinstance(wanted, dict) else ():
                    there = lockfiles.is_package_name(name) and any((level / name / _PACKAGE).is_file() for level in levels)
                    if not there and name not in (optional if isinstance(optional, dict) else ()):
                        missing.add(f"{name} ({_join(own, _PACKAGE)})")
        return sorted(missing)

    def notes(self, folder: Path) -> list[str]:
        other = []
        for name in self.files:
            if PurePosixPath(name).name in lockfiles.MANAGER_LOCKS:
                try:
                    same = krun_env.read_in(folder, name) == self.project.data[name]
                except FileNotFoundError:
                    same = False
                if not same:
                    other.append(name)
        if not other:
            return []
        return [f"The install changed {', '.join(other)} in {folder}, so the task's own copy no longer matches what is installed."]


class _Uv(_Part):
    gives = "python"

    def program(self) -> str:
        return "uv"

    def _wanted(self) -> dict[str, str]:
        """``uv.lock``, and every ``pyproject.toml`` of the project, because uv reads those of a workspace's members too."""
        [root] = self.roots
        names = [_join(root, lockfiles.UV_LOCK)]
        folders = sorted(_folders_with(self.project, {_PYPROJECT}))
        names += [_join(folder, _PYPROJECT) for folder in folders if _is_below(folder, root)]
        return {name: _join("project", PurePosixPath(name).relative_to(root).as_posix()) for name in names}

    def check(self) -> None:
        krun_env.find_program("uv", self.run.record, environ=self.run.deps.environ, os_name=self.run.deps.os_name)
        self._base_python()
        self._read_lock()

    def _read_lock(self) -> list[str]:
        name = _join(self.roots[0], lockfiles.UV_LOCK)
        try:
            text = _text(self.project, name)
            self.hosts = lockfiles.hosts(name, text)
            return lockfiles.uv_indexes(text)
        except lockfiles.LockError as error:
            raise Refusal("packages-refused", f"{name}: {error}", error.items or (name,)) from error

    def _base_python(self) -> str:
        """The interpreter that ``begin`` stored, before a worker could edit the environment (AM-41)."""
        [root] = self.roots
        python = self.run.record["basePythons"].get(root)
        if not python:
            raise Refusal("no-base-python", f"at the start of the run {_join(root, _PYPROJECT)} had no environment in the main "
                          "checkout, so Kata knows no Python for a new one", (root,))
        exposed = (*krun_env.project_folders(self.run.repo, self.run.record), *self.run.deps.temp_dirs)
        if not os.path.isabs(python) or lies_in(python, exposed):
            raise Refusal("base-python-exposed", f"the base Python {python} lies in the project or in a temporary folder, where "
                          "a worker can write", (python,))
        if not os.path.isfile(python):
            raise Refusal("no-base-python", f"the base Python {python} no longer exists", (python,))
        return python

    def text(self, folder: Path) -> str:
        lock = _join(self.roots[0], lockfiles.UV_LOCK)
        return (
            f"May Kata install Python packages? It uses uv to make a new environment in {folder / 'venv'}, outside the project, "
            f"with the Python {self._base_python()}. Later checks use that environment. "
            f"It contacts: {', '.join(self.hosts) or 'no host'}.\n"
            f"It installs what {lock} names and `uv sync` takes by default, as prebuilt packages with their recorded hashes only. "
            "Extras and other groups are left out. The project itself is not installed, and no Python is downloaded. "
            "Kata does not judge the packages themselves.\n"
            f"{self.changed_text()}"
        )

    def install(self, folder: Path) -> Completed | None:
        base, indexes = self._base_python(), self._read_lock()
        exported = _start(self.run, "uv", _UV_EXPORT, folder / "project", READ_WAIT)
        if exported.exit != 0:
            return exported
        if refused := lockfiles.check_requirements(exported.out):
            raise Refusal("packages-refused", f"nothing is installed because of these packages: {'; '.join(refused)}", refused)
        krun_env.write_in(folder, "requirements.txt", exported.out.encode("utf-8", "surrogateescape"), new=True)
        done = _start(self.run, "uv", ("venv", *_UV_ALONE, "--python", base, "venv"), folder, READ_WAIT)
        python = _environment_python(folder / "venv", self.run.deps.os_name)
        if done.exit != 0 or not python.is_file():
            return done if done.exit != 0 else Completed(done.argv, 1, "", "uv reported success, but the new environment has no Python")
        if not indexes:  # a project without any dependency
            return None
        first, *others = indexes
        more = [part for index in others for part in ("--index", index)]
        command = ("pip", "install", "--only-binary", ":all:", "--require-hashes", *_UV_ALONE, "--python", str(python),
                   "--default-index", first, *more, "-r", "requirements.txt")
        done = _start(self.run, "uv", command, folder, INSTALL_WAIT)
        return done if done.exit != 0 else None


class _PlainPython(_Part):
    """A Python project without ``uv.lock``. The operator installs into the environment that the checks use (L29)."""

    def program(self) -> str:
        return "Python"

    def _wanted(self) -> dict[str, str]:
        return {}

    def _environment(self) -> Path:
        [root] = self.roots
        main = Path(self.run.record["main"]["path"])
        known = None
        if (main / root).is_dir():
            env = krun_env.check_env(self.run.record, main, {"cwd": root}, environ=self.run.deps.environ)
            known = env.get("UV_PROJECT_ENVIRONMENT")
        return Path(known) if known else main / root / ".venv"

    def text(self, folder: Path) -> str:
        [root] = self.roots
        return (
            f"{_join(root, _PYPROJECT)} belongs to a Python project without {lockfiles.UV_LOCK}, so Kata installs nothing for it. "
            f"The checks use the environment {self._environment()}. Please install there what the task needs, and then answer."
        )

    def install(self, folder: Path) -> Completed | None:
        environment = self._environment()
        if not _environment_python(environment, self.run.deps.os_name).is_file():
            raise Refusal("no-environment", f"there is no Python environment at {environment}", (str(environment),))
        return None


def _environment_python(environment: Path, os_name: str) -> Path:
    return environment.joinpath(*(("Scripts", "python.exe") if os_name == "nt" else ("bin", "python")))


# --------------------------------------------------------------------------- #
# Starting npm and uv
# --------------------------------------------------------------------------- #

_LANGUAGE = re.compile(r"LANG|LANGUAGE|LC_[A-Z]+")
_PROXY = re.compile(r"(?:https?|all|no)_proxy", re.IGNORECASE)


def _manager_env(run: Run) -> dict[str, str]:
    """The whole environment of npm and uv (L28). Their own variables and every token stay out.

    ``SYSTEMROOT`` is Windows' own: without it no program there can open a connection.
    """
    given, windows = run.deps.environ, run.deps.os_name == "nt"
    kept = {"TMPDIR", "TEMP", "TMP", *(("SYSTEMROOT",) if windows else ())}
    env = {name: value for name, value in given.items()
           if name.upper() in kept or _LANGUAGE.fullmatch(name) or _PROXY.fullmatch(name)}
    env["PATH"] = krun_env.program_path(run.record, environ=given)
    env["USERPROFILE" if windows else "HOME"] = str(run.deps.home)
    return env


def _start(run: Run, name: str, arguments: Iterable[str], folder: Path, timeout: float) -> Completed:
    program = krun_env.find_program(name, run.record, environ=run.deps.environ, os_name=run.deps.os_name)
    return run.deps.run([program, *arguments], cwd=folder, env=_manager_env(run), timeout=timeout)


# --------------------------------------------------------------------------- #
# The run's package folder (L28)
# --------------------------------------------------------------------------- #

#: How far a folder is, kept in the ``why`` of its item: ``<label>: <stage> <digest>``. A folder in use has only the label.
_ASKED, _INSTALLED, _SCRIPTS = "asked", "installed", "asked about scripts"


class _Prepared:
    """A part with its folder. ``fresh`` means that the operator has not seen its text yet."""

    def __init__(self, part: _Part, folder: Path, item: int | None, stage: str, text: str, *, fresh: bool) -> None:
        self.part, self.folder, self.item, self.stage, self.text, self.fresh = part, folder, item, stage, text, fresh


def _prepare(run: Run, place: Path, part: _Part) -> _Prepared:
    """The folder that an earlier call prepared for exactly these files, or a new one.

    The digest covers the files and the text, so an answer never holds for something that was not shown.
    """
    if not part.files:  # nothing to copy: the operator installs into an environment that exists already
        return _Prepared(part, place, None, _ASKED, part.text(place), fresh=False)
    for item in reversed(run.record["items"]):
        known = re.fullmatch(rf"{re.escape(part.label)}: ({_ASKED}|{_INSTALLED}|{_SCRIPTS}) ([0-9a-f]{{64}})", item["why"])
        if item["type"] != "packages" or item["state"] != "created" or not known or Path(item["name"]).parent != place:
            continue
        folder = Path(item["name"])
        if folder.is_dir() and known[2] == _digest(part, text := part.text(folder)):
            return _Prepared(part, folder, item["id"], known[1], text, fresh=False)
        _drop(run, item["id"], folder)
        break
    folder = place / str(_next_number(run, place))
    number = krun_record.plan_item(run, "packages", str(folder), part.label)
    try:
        folder.mkdir(parents=True)
    except OSError as error:
        krun_record.set_item(run, number, "removed")
        raise Refusal("install-root-unwritable", f"{folder} cannot be made: {error.strerror}", (str(folder),)) from error
    krun_record.set_item(run, number, "created")
    try:
        for name, copy in part.files.items():
            krun_env.write_in(folder, copy, part.project.data[name], new=True)
        text = part.text(folder)
    except Refusal:
        _drop(run, number, folder)
        raise
    _set_stage(run, part, number, _ASKED, text)
    return _Prepared(part, folder, number, _ASKED, text, fresh=True)


def _digest(part: _Part, text: str) -> str:
    whole = hashlib.sha256(text.encode("utf-8", "surrogateescape"))
    for name in part.files:
        whole.update(f"\0{name}\0{hashlib.sha256(part.project.data[name]).hexdigest()}".encode("utf-8", "surrogateescape"))
    return whole.hexdigest()


def _set_stage(run: Run, part: _Part, item: int, stage: str, text: str) -> None:
    krun_record.set_item(run, item, "created", f"{part.label}: {stage} {_digest(part, text)}")


def _next_number(run: Run, place: Path) -> int:
    """A number that no folder of this run had, so that a link never leads into another set than recorded."""
    used = {Path(item["name"]).name for item in run.record["items"] if item["type"] == "packages"}
    if place.is_dir():
        used.update(os.listdir(place))
    return max((int(name) for name in used if name.isdecimal()), default=0) + 1


def _drop(run: Run, item: int, folder: Path) -> None:
    """Remove a folder that nothing links to. One that cannot be removed stays recorded for ``close``."""
    krun_record.set_item(run, item, "removing")
    shutil.rmtree(folder, ignore_errors=True)
    if not os.path.lexists(folder):
        krun_record.set_item(run, item, "removed")


def _install(run: Run, each: _Prepared) -> Completed | None:
    """Install one part. What a failure leaves is removed; only an install of the operator's own stays."""
    try:
        failed = each.part.install(each.folder)
    except BaseException:
        if each.item is not None and not isinstance(each.part, _Operator):
            _drop(run, each.item, each.folder)
        raise
    if each.item is not None:
        if failed is not None:
            _drop(run, each.item, each.folder)
        else:
            each.stage = _INSTALLED
            _set_stage(run, each.part, each.item, each.stage, each.text)
    return failed


def _ask_about_scripts(run: Run, task: str, each: _Prepared, approved: str | None) -> None:
    """Name the packages whose install script did not run. The set is used only after the answer to this question."""
    if each.stage == _SCRIPTS and approved is not None:
        return
    names = each.part.scripts(each.folder)
    if not names:
        return
    _set_stage(run, each.part, each.item, _SCRIPTS, each.text)
    _ask(run, task, "package-scripts",
         f"These packages are installed, but have an install script, which Kata never runs: {', '.join(names)}. Some work without "
         f"it. If one does not, you can run its script yourself, for example with `npm rebuild <name>` in {each.folder}. The "
         "packages are not in use yet. Shall Kata use them?",
         ("use them", "stop"), names)


# --------------------------------------------------------------------------- #
# Links to a new set (L28, AM-53)
# --------------------------------------------------------------------------- #


def _replace_links(run: Run, worktrees: Iterable[str], source: Path) -> None:
    """Make the package links of these worktrees lead to ``source``, or leave all of them as they were.

    The record is saved after each step and never names a link that was removed, so the call can be repeated.
    """
    links = run.record["packages"]["links"]
    before = {path: dict(links.get(path, {})) for path in worktrees}
    altered = [str(Path(path, rel)) for path, old in before.items() for rel, target in old.items()
               if os.path.lexists(Path(path, rel)) and not _leads_to(Path(path, rel), target)]
    if altered:
        raise Refusal("link-changed", f"no longer the package links that Kata made: {', '.join(altered)}", altered)
    begun = []
    try:
        for path, old in before.items():
            begun.append(path)
            package_links.unlink_tree(path, old)
            links[path] = {}
            run.save()
            links[path] = package_links.link_tree(source, path)
            run.save()
    except package_links.LinkError as error:
        for path in begun:
            if links.get(path) != before[path]:
                package_links.unlink_tree(path, links[path])
            _link_again(Path(path), before[path])
            links[path] = before[path]
        run.save()
        raise Refusal("cannot-link", f"the packages in {source} are not used: {error}", error.items) from error


def _leads_to(path: Path, target: str) -> bool:
    if not path.is_symlink() and not path.is_junction():
        return False
    return os.path.normcase(os.readlink(path).removeprefix("\\\\?\\")) == os.path.normcase(target)


def _link_again(worktree: Path, links: Mapping[str, str]) -> None:
    for rel, target in links.items():
        path = worktree / rel
        if not os.path.lexists(path):
            path.parent.mkdir(parents=True, exist_ok=True)
            os.symlink(target, path, target_is_directory=os.path.isdir(target))


# --------------------------------------------------------------------------- #
# Base interpreters, for ``begin`` (L29, AM-41)
# --------------------------------------------------------------------------- #


def base_pythons(main: str | os.PathLike[str], deps: Deps = DEFAULT_DEPS) -> dict[str, str]:
    """The Python behind the environment of each ``pyproject.toml`` in ``<main>``, for ``record["basePythons"]``.

    The key is the folder of the ``pyproject.toml`` (``"."`` at the top), the value an absolute path with its links
    resolved. It is read from ``pyvenv.cfg``; no Python is started. The environment is the nearest ``.venv`` beside a
    ``pyproject.toml`` at or above the folder. A project without a usable one is left out. A path that a worker could
    write to is kept here, and refused by ``op_install_packages``, so that a run that installs nothing goes on.
    """
    top = Path(os.path.realpath(main))
    projects = []
    for folder, names, files in os.walk(top):
        names[:] = sorted(name for name in names if name not in (".git", ".kata", *REBUILDABLE_DIRS)
                          and not os.path.isfile(os.path.join(folder, name, "pyvenv.cfg")))
        if _PYPROJECT in files:
            projects.append(Path(folder).relative_to(top).as_posix())
    found = {}
    for project in sorted(projects):
        own = PurePosixPath(project)
        for level in (own, *own.parents):
            if level.as_posix() in projects and (top / level / ".venv").is_dir():
                python = _base_of(Path(os.path.realpath(top / level / ".venv")), deps.os_name)
                if python is not None:
                    found[project] = python
                break
    return found


def _base_of(environment: Path, os_name: str) -> str | None:
    try:
        lines = krun_env.read_in(environment, "pyvenv.cfg").decode("utf-8", "replace").splitlines()
    except (OSError, Refusal):
        return None
    settings = {key.strip().lower(): value.strip() for key, _, value in (line.partition("=") for line in lines)}
    home, version = settings.get("home", ""), settings.get("version_info") or settings.get("version") or ""
    if not os.path.isabs(home):
        return None
    names = ["python.exe"] if os_name == "nt" else [f"python{'.'.join(version.split('.')[:2])}", "python3", "python"]
    candidates = [settings.get("executable", ""), *(os.path.join(home, name) for name in names)]
    if os_name == "nt":  # there ``executable`` can be the starter of another environment
        candidates.append(candidates.pop(0))
    for candidate in candidates:
        if os.path.isabs(candidate) and os.path.isfile(candidate):
            return os.path.realpath(candidate)
    return None
