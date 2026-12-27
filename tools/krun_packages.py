"""krun_packages.py - where a check's Python would load the project's own modules from.

An editable install points at the main checkout, so a check in a worktree could test the wrong copy.
``import_origins`` finds that out before anything is built. The project's folders are only listed here;
the environment's own Python runs in the sandbox and looks the modules up there. This module starts
no process itself.

Contract: DESIGN L29 and L23.
"""
from __future__ import annotations

import ast
import os
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from krun_env import DEFAULT_DEPS, REBUILDABLE_DIRS, Completed, Deps, Problem, lies_in, source_folders
from krun_sandbox import STRICT, confined

if TYPE_CHECKING:
    from krun_record import Run

#: Seconds for one look-up, which starts Python once.
LOOK_WAIT = 120.0

#: Characters of module names in one call. Windows allows 32,767 for a whole command line.
NAMES_PER_CALL = 16_000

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
    for group in _groups(names):
        argv = [python, "-E", "-S", "-B", "-c", _FINDER, str(run.record["main"]["path"]), os.fspath(root), *group]
        done = confined(run, "checks", root, argv, env, LOOK_WAIT, profile=STRICT, deps=deps)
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
