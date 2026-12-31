"""package_links.py: a ``node_modules`` folder of links to packages that are already installed.

A new worktree or mutation copy has no ``node_modules``. :func:`link_tree` gives it a real one whose
entries link to the packages installed in another checkout (DESIGN codex-host-parity, L28), and
:func:`unlink_tree` takes exactly those links away again. No package is copied, installed or started,
and nothing in the source or behind a link is ever written, moved or deleted.

``target_root`` decides which package folders count: it holds the tracked files, so each of its
folders with a ``package.json`` gets links when the same folder of the source has a ``node_modules``.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterable, Mapping
from pathlib import Path, PurePosixPath

_MODULES = "node_modules"
#: Folders of the target that are never searched for packages.
_NOT_SEARCHED = frozenset({_MODULES, ".git", ".kata", ".venv"})
_PNP_FILES = (".pnp.cjs", ".pnp.js")
_LOCKFILES = ("package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "yarn.lock", "bun.lock", "bun.lockb")


class LinkError(ValueError):
    """Links cannot be made or removed. ``items`` names the paths, relative to the root and sorted."""

    def __init__(self, message: str, items: Iterable[str] = ()):
        self.items = tuple(sorted(items))
        super().__init__(f"{message}: {', '.join(self.items)}" if self.items else message)


def _is_link(path: Path) -> bool:
    return path.is_symlink() or os.path.isjunction(path)


def _points_to(path: Path, target: str) -> bool:
    if not _is_link(path):
        return False
    return os.path.normcase(os.readlink(path).removeprefix("\\\\?\\")) == os.path.normcase(target)


def _bad_parent(root: Path, rel: str) -> str | None:
    """The first folder between *root* and *rel* that exists but is a link or no folder."""
    for parent in reversed(PurePosixPath(rel).parents[:-1]):
        path = root / parent
        if os.path.lexists(path) and (_is_link(path) or not path.is_dir()):
            return parent.as_posix()
    return None


def _package_folders(target: Path) -> list[str]:
    found = []
    for folder, dirs, files in os.walk(target):  # does not enter links
        dirs[:] = sorted(d for d in dirs if d not in _NOT_SEARCHED)
        if "package.json" in files:
            found.append(Path(folder).relative_to(target).as_posix())
    return sorted(found)


def _entries(modules: Path) -> list[str]:
    """The packages and programs in one ``node_modules``: ``name``, ``@scope/name`` and ``.bin/name``.

    Other names that start with a dot are the manager's store and records or a tool's cache, never a
    package. A link to a cache would let a tool in the worktree write into the source.
    """
    found = []
    for name in os.listdir(modules):
        if name == ".bin" or (name.startswith("@") and (modules / name).is_dir()):
            found += [f"{name}/{inner}" for inner in os.listdir(modules / name)]
        elif not name.startswith("."):
            found.append(name)
    return found


def _wants_packages(folder: Path) -> bool:
    """True for a folder that an install would fill: it has a lockfile and names dependencies."""
    if not any((folder / name).is_file() for name in _LOCKFILES):
        return False
    try:
        data = json.loads((folder / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict):
        return True
    return (any(data.get(key) for key in ("dependencies", "devDependencies", "workspaces"))
            or (folder / "pnpm-workspace.yaml").is_file())


def _link_target(entry: Path, source: Path, target: Path) -> str | None:
    """Where the link for the installed *entry* leads, or None when the target has no such package.

    A package of the project itself lies in *source* outside every ``node_modules``.
    """
    real = Path(os.path.realpath(entry))
    if not real.is_relative_to(source) or _MODULES in real.relative_to(source).parts:
        return str(real)
    rel = real.relative_to(source)
    copy = target / rel
    if copy.exists():
        return str(copy)
    if entry.parent.name == ".bin":  # a program that a build has yet to make
        owner = next((p for p in rel.parents if (source / p / "package.json").is_file()), None)
        if owner is not None and (target / owner / "package.json").is_file():
            return str(copy)
    return None


def _skipped(rel: str, skip: tuple[PurePosixPath, ...]) -> bool:
    return any(PurePosixPath(rel).is_relative_to(item) for item in skip)


def _plan(source: Path, target: Path, skip: tuple[PurePosixPath, ...]) -> dict[str, str]:
    links: dict[str, str] = {}
    installed = False
    folders = _package_folders(target)
    pnp = [(PurePosixPath(folder) / name).as_posix() for folder in folders for name in _PNP_FILES
           if (source / folder / name).is_file()]
    if pnp:
        raise LinkError("Yarn Plug'n'Play keeps packages in archives, so they cannot be linked. Set "
                        '"nodeLinker: node-modules" in .yarnrc.yml and install again', pnp)
    for folder in folders:
        base = (PurePosixPath(folder) / _MODULES).as_posix()
        modules = source / base
        if not modules.exists():
            continue
        if not modules.is_dir():
            raise LinkError("this layout cannot be linked, because node_modules is not a folder", [base])
        for name in _entries(modules):
            installed = True
            rel = f"{base}/{name}"
            leads_to = None if _skipped(rel, skip) else _link_target(modules / name, source, target)
            if leads_to is not None:
                links[rel] = leads_to
    missing = [] if installed else [folder for folder in folders if _wants_packages(target / folder)]
    if missing:
        raise LinkError(f"no packages are installed in {source}. Install them with the project's own "
                        "package manager first", missing)
    return dict(sorted(links.items()))


def link_tree(source_root: str | Path, target_root: str | Path, skip: Iterable[str] = ()) -> dict[str, str]:
    """Link the packages installed in *source_root* into *target_root* and return the links made.

    The map goes from the link's path, relative to *target_root* with ``/``, to its absolute target.
    ``node_modules``, ``@scope`` and ``.bin`` are real folders. An entry that is a package of the project
    itself leads to the copy in *target_root*; without a copy there it is left out, never linked to the
    source. Every other entry leads to its resolved target. A repeated call gives the same map.

    *skip* names entries or folders to leave out, relative to *target_root*, for example
    ``node_modules/@types``.

    Raises:
        LinkError: a source that cannot be linked (Yarn Plug'n'Play, nothing installed), or something in
            the target that is not one of these links. Nothing has been changed then.
    """
    source, target = Path(os.path.realpath(source_root)), Path(os.path.realpath(target_root))
    for root in (source, target):
        if not root.is_dir():
            raise LinkError(f"no folder at {root}")
    if source == target:
        raise LinkError(f"packages cannot be linked into the same folder: {source}")
    links = _plan(source, target, tuple(PurePosixPath(item) for item in skip))

    blocked, new = set(), []
    for rel, leads_to in links.items():
        bad = _bad_parent(target, rel)
        if bad is not None:
            blocked.add(bad)
        elif not os.path.lexists(target / rel):
            new.append(rel)
        elif not _points_to(target / rel, leads_to):
            blocked.add(rel)
    if blocked:
        raise LinkError(f"something else is already in {target}", blocked)

    made: dict[str, str] = {}
    try:
        for rel in new:
            made[rel] = links[rel]
            (target / rel).parent.mkdir(parents=True, exist_ok=True)
            os.symlink(links[rel], target / rel, target_is_directory=os.path.isdir(links[rel]))
    except OSError as exc:
        unlink_tree(target, made)
        hint = ". On Windows, switch on Developer Mode: without it, only an administrator can make links" if getattr(exc, "winerror", None) == 1314 else ""
        raise LinkError(f"package links could not be made in {target} ({exc}){hint}") from exc
    return links


def _check_name(rel: str) -> None:
    path = PurePosixPath(rel)
    if (path.is_absolute() or Path(rel).is_absolute() or "\\" in rel or ".." in path.parts
            or _MODULES not in path.parts[:-1]):
        raise LinkError("not a package link", [rel])


def unlink_tree(target_root: str | Path, links: Mapping[str, str]) -> None:
    """Remove the *links* that :func:`link_tree` returned, and the folders that are empty afterwards.

    Only a link that still leads to its recorded target is removed. No link is followed, so targets keep
    every file. A link that is already gone is fine, so an interrupted removal can be repeated.

    Raises:
        LinkError: naming each recorded path that now holds something else. It is kept; all other links
            have been removed.
    """
    target = Path(os.path.realpath(target_root))
    for rel in links:
        _check_name(rel)
    kept, folders = set(), set()
    for rel, leads_to in links.items():
        path = target / rel
        if _bad_parent(target, rel) is not None:
            kept.add(rel)
            continue
        if _points_to(path, leads_to):
            path.unlink()
        elif os.path.lexists(path):
            kept.add(rel)
        parents = PurePosixPath(rel).parents
        last = max(i for i, parent in enumerate(parents) if parent.name == _MODULES)
        folders.update(parents[: last + 1])
    for folder in sorted(folders, key=lambda f: len(f.parts), reverse=True):
        try:
            (target / folder).rmdir()
        except OSError:  # it holds something else, or is already gone
            pass
    if kept:
        raise LinkError(f"no longer the recorded package link in {target}, so it was kept", kept)
