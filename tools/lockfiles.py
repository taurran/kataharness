"""lockfiles.py - what an approved package install may fetch, decided from the text of the project's files.

A worker can write these files, and a package manager acts on what they say: npm runs a program that a Git
dependency's ``.npmrc`` names, even with package scripts off. So Kata reads them first and refuses everything that is
not a package archive from a registry in use, with an integrity value. The functions take text and touch no file. The
``check_`` functions return what is refused, one line for each thing, by name and never with the value of an
``.npmrc`` key. An empty list means that nothing is refused. What is not recognised is refused.

Kata installs with npm and uv only. ``manager_of`` tells whether a project belongs to another manager.

Contract: DESIGN codex-host-parity, L28, L29, AM-31, AM-52.
"""
from __future__ import annotations

import json
import posixpath
import re
import tomllib
from collections.abc import Collection, Iterable, Iterator, Mapping
from urllib.parse import urlsplit

NPM_REGISTRY = "https://registry.npmjs.org/"
NPM_LOCKS = ("package-lock.json", "npm-shrinkwrap.json")
UV_LOCK = "uv.lock"

#: The lockfiles that show which manager a JavaScript project uses.
MANAGER_LOCKS = {
    **dict.fromkeys(NPM_LOCKS, "npm"),
    "pnpm-lock.yaml": "pnpm", "yarn.lock": "yarn", "bun.lock": "bun", "bun.lockb": "bun",
}


class LockError(ValueError):
    """A file cannot be read as what it should be, or names something that is refused. ``items`` are the names."""

    def __init__(self, message: str, items: Iterable[str] = ()) -> None:
        super().__init__(message)
        self.items = tuple(items)


# --------------------------------------------------------------------------- #
# Names, paths and addresses
# --------------------------------------------------------------------------- #

_PART = r"[A-Za-z0-9_~-][A-Za-z0-9._~-]*"
_NAME = rf"(?:@{_PART}/)?{_PART}"
_INTEGRITY = re.compile(r"sha(?:1|256|384|512)-[A-Za-z0-9+/]+={0,2}(?:\s+sha(?:1|256|384|512)-[A-Za-z0-9+/]+={0,2})*")
_WEB_ADDRESS = re.compile(r"https://[A-Za-z0-9.-]+(?::[0-9]+)?(?:/[A-Za-z0-9._~%/@+-]*)?")


def is_package_name(name: object) -> bool:
    """True for ``name`` and ``@scope/name``, so for nothing that is a path."""
    return isinstance(name, str) and re.fullmatch(_NAME, name) is not None


def _leaves(path: str) -> bool:
    """True when a path or pattern in a package file can lead out of the project's folder."""
    return path.startswith(("/", "~")) or "\\" in path or ":" in path or "\0" in path or ".." in path.split("/")


def is_web_address(text: object) -> bool:
    """A plain ``https`` address: no user, no query, no way up."""
    return isinstance(text, str) and _WEB_ADDRESS.fullmatch(text) is not None and ".." not in text


def _shown(text: object) -> str:
    """An address or specification for a message, without a user name or password in it."""
    return re.sub(r"//[^/@\s]*@", "//", str(text))[:200]


def _json_object(text: str) -> dict:
    try:
        value = json.loads(text)
    except (ValueError, RecursionError) as error:
        raise LockError(f"it is not valid JSON: {error}") from error
    if not isinstance(value, dict):
        raise LockError("it holds no JSON object")
    return value


# --------------------------------------------------------------------------- #
# package.json
# --------------------------------------------------------------------------- #

_DEPENDENCIES = ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies")


def manager_of(package_json: str, files: Iterable[str]) -> str:
    """The package manager of a project: ``"npm"``, or the name of another one.

    ``package_json`` is the text of the project's ``package.json`` and ``files`` are the names beside it. Another
    manager than npm counts wherever it is named, also when an npm lockfile lies beside it.
    """
    package = _json_object(package_json)
    named = []
    if package.get("packageManager") is not None:
        named.append(str(package["packageManager"]).strip().partition("@")[0])
    engines = package.get("devEngines")
    wanted = engines.get("packageManager") if isinstance(engines, dict) else None
    for entry in wanted if isinstance(wanted, list) else [wanted]:
        if entry is not None:
            named.append(str(entry.get("name") if isinstance(entry, dict) else entry))
    present = set(files)
    named += [manager for name, manager in MANAGER_LOCKS.items() if name in present]
    return next((name for name in named if name != "npm"), "npm")


def workspace_patterns(package: Mapping) -> list[str]:
    """The ``workspaces`` of a ``package.json``, as patterns. Text that is no pattern stays, so that it can be refused."""
    value = package.get("workspaces")
    if isinstance(value, dict):  # Yarn's older form
        value = value.get("packages")
    if value is None:
        return []
    return [str(pattern) for pattern in value] if isinstance(value, list) else [str(value)]


def check_package(text: str, folder: str = ".", workspace: Collection[str] = ()) -> list[str]:
    """What npm would fetch from elsewhere than a registry because of a ``package.json``.

    npm asks for a dependency that its lockfile lacks before it notices the difference. ``folder`` is where the file
    lies and ``workspace`` holds the folders of the project's own packages, both relative to the lockfile's folder.
    """
    try:
        package = _json_object(text)
    except LockError as error:
        return [str(error)]
    refused = [*_bad_patterns(package), *_bad_dependencies(package, folder, workspace)]
    refused += [f"overrides: {_shown(spec)}" for spec in _texts(package.get("overrides"))
                if not spec.startswith("$") and not _from_registry(spec)]
    return refused


def _bad_patterns(package: Mapping) -> list[str]:
    return [f"workspace {pattern}" for pattern in workspace_patterns(package) if _leaves(pattern.removeprefix("!"))]


def _bad_dependencies(package: Mapping, folder: str, workspace: Collection[str]) -> list[str]:
    refused = []
    for kind in _DEPENDENCIES:
        wanted = package.get(kind)
        if wanted is None:
            continue
        if not isinstance(wanted, dict):
            refused.append(f"{kind} is not a list of names")
            continue
        for name, spec in wanted.items():
            if not is_package_name(name) or not (_from_registry(spec) or _own_package(spec, folder, workspace)):
                refused.append(f"{kind} {name}: {_shown(spec)}")
    return refused


def _from_registry(spec: object) -> bool:
    """A version, a range or a tag, also behind ``npm:<name>@``. Everything else is Git, a file, a folder or an address."""
    if not isinstance(spec, str):
        return False
    alias = re.fullmatch(rf"npm:{_NAME}(?:@(.*))?", spec)
    wanted = ((alias[1] or "") if alias else spec).strip()
    return not (set(wanted) & set(":/\\") or wanted.startswith(".") or re.search(r"\.(tgz|tar|tar\.gz)$", wanted, re.IGNORECASE))


def _own_package(spec: object, folder: str, workspace: Collection[str]) -> bool:
    if not isinstance(spec, str) or not spec.startswith("file:"):
        return False
    path = spec.removeprefix("file:")
    return not path.startswith(("/", "~")) and posixpath.normpath(posixpath.join(folder, path)) in workspace


def _texts(value: object) -> Iterator[str]:
    """Every text at any depth of ``overrides``."""
    waiting = [value]
    while waiting:
        each = waiting.pop()
        if isinstance(each, dict):
            waiting += each.values()
        elif each is not None:
            yield str(each)


# --------------------------------------------------------------------------- #
# .npmrc
# --------------------------------------------------------------------------- #

_NPMRC_KEYS = frozenset({
    "registry", "save-exact", "save-prefix", "engine-strict", "legacy-peer-deps", "strict-peer-dependencies",
    "auto-install-peers", "fund", "audit",
})
_REGISTRY_KEY = re.compile(rf"registry|@{_PART}:registry")


def _npmrc_lines(text: str) -> Iterator[tuple[str, str]]:
    for line in re.split(r"[\r\n]+", text):  # as npm does; other line characters are part of a value
        line = line.strip()
        if line and line[0] not in ";#":
            key, _, value = line.partition("=")
            yield key.strip(), value.strip()


def check_npmrc(text: str) -> list[str]:
    """The keys of an ``.npmrc`` that are not on the short list of L28, or whose value is refused. Never a value."""
    refused = []
    for key, value in _npmrc_lines(text):
        if key not in _NPMRC_KEYS and not _REGISTRY_KEY.fullmatch(key):
            refused.append(f"{_shown(key)} is not a setting that Kata allows")
        elif "${" in value:
            refused.append(f"{key} takes its value from the environment")
        elif _REGISTRY_KEY.fullmatch(key) and not is_web_address(value):
            refused.append(f"{key} is not a plain https address")
    return refused


def npmrc_registries(text: str) -> list[str]:
    """The registries that a checked ``.npmrc`` names."""
    return [value for key, value in _npmrc_lines(text) if _REGISTRY_KEY.fullmatch(key)]


# --------------------------------------------------------------------------- #
# npm's lockfiles
# --------------------------------------------------------------------------- #


def check_lock(name: str, text: str, workspace: Collection[str], registries: Iterable[str] | None) -> list[str]:
    """Every entry of an npm lockfile that is not an archive from a registry in use, with an integrity value.

    ``workspace`` holds the folders of the project's own packages, relative to the lockfile's. Allowed besides are
    links to those, and packages that lie inside a checked archive. ``registries`` None accepts any registry: that is
    the look before npm has said which ones it uses.
    """
    try:
        packages = _npm_packages(name, text)
    except LockError as error:
        return [str(error)]
    bases = None if registries is None else [f"{registry.rstrip('/')}/" for registry in registries]
    refused = []
    for place, entry in packages.items():
        why = _bad_entry(place, entry, packages, workspace, bases)
        if why:
            refused.append(f"{place or 'the project'}: {why}")
        elif not place or _MODULES not in place:
            refused += [f"{place or 'the project'}: {each}" for each in _bad_patterns(entry)]
            refused += [f"{place or 'the project'}: {each}" for each in _bad_dependencies(entry, place or ".", workspace)]
        else:  # a folder that a published package names lies in that package's archive, not in the project
            refused += [f"{place}: {each}" for each in _bad_dependencies(entry, place, ())]
    return refused


_MODULES = "node_modules/"


def _npm_packages(name: str, text: str) -> dict[str, dict]:
    """The entries by their place. Version 1 has none; npm would fill the gap from the network."""
    if posixpath.basename(name) not in NPM_LOCKS:
        raise LockError(f"{name} is not a lockfile that Kata can check")
    lock = _json_object(text)
    version, packages = lock.get("lockfileVersion"), lock.get("packages")
    if version not in (2, 3) or not isinstance(packages, dict):
        raise LockError(f"its version {version!r} is not 2 or 3. npm 7 or later writes these")
    if odd := [place for place, entry in packages.items() if not isinstance(entry, dict)]:
        raise LockError(f"{odd[0] or 'the project'} is not a package entry")
    return packages


def _bad_entry(
    place: str, entry: Mapping, packages: Mapping[str, Mapping], workspace: Collection[str], bases: list[str] | None
) -> str | None:
    """Why one entry is refused, or None."""
    if not place:
        return None
    if _leaves(place) or posixpath.normpath(place) != place:
        return "its path leaves the project or is not in its plain form"
    owner, _, package = place.rpartition(_MODULES)
    owner = owner.rstrip("/")
    if _MODULES not in place:
        return None if place in workspace and not entry.get("link") else "is a folder, and not one of the project's own packages"
    if not is_package_name(package):
        return "is not a package name"
    top = place.partition(_MODULES)[0].rstrip("/")
    if top and top not in workspace:
        return "lies in a folder that is not one of the project's own packages"
    resolved = entry.get("resolved")
    if entry.get("link"):
        if isinstance(resolved, str) and resolved in workspace:
            return None
        return f"is a link to {_shown(resolved)}, not to one of the project's own packages"
    if resolved is None and entry.get("inBundle") is True:
        # It comes out of the archive of the package above it, which has an entry of its own.
        return None if owner != top and owner in packages and not packages[owner].get("link") else "is in no archive"
    if why := _bad_archive(resolved, entry.get("name", package), bases):
        return why
    if not isinstance(entry.get("integrity"), str) or not _INTEGRITY.fullmatch(entry["integrity"].strip()):
        return f"{_shown(resolved)} has no integrity value"
    return None


def _bad_archive(address: object, package: object, bases: list[str] | None) -> str | None:
    """``address`` must be ``<registry>/<name>/-/<file>.tgz`` and name that package."""
    if address is None:
        return "names no archive"
    if not is_web_address(address) or not is_package_name(package) or not re.search(r"[^/]/-/[^/]+\.tgz$", str(address)):
        return f"{_shown(address)} is not a package archive of a registry"
    name = re.escape(str(package)).replace("/", "(?:/|%2[fF])")
    form = re.fullmatch(rf"(https://.+/){name}/-/[^/]+", str(address))
    if form is None:
        return f"{_shown(address)} is not an archive of {package}"
    if bases is not None and form[1] not in bases:
        return f"{_shown(address)} is not below a registry in use"
    return None


# --------------------------------------------------------------------------- #
# uv.lock and what uv exports from it
# --------------------------------------------------------------------------- #


def _uv_packages(text: str) -> list[dict]:
    try:
        lock = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, RecursionError) as error:
        raise LockError(f"{UV_LOCK} is not valid TOML: {error}") from error
    if lock.get("version") != 1:
        raise LockError(f"{UV_LOCK} has version {lock.get('version')!r}, and only version 1 is known")
    packages = lock.get("package", [])
    if not isinstance(packages, list) or not all(isinstance(package, dict) for package in packages):
        raise LockError(f"{UV_LOCK} holds no list of packages")
    return packages


def uv_indexes(text: str) -> list[str]:
    """The package indexes that a ``uv.lock`` names, in its order. Raises ``LockError`` for any that is not ``https``.

    Packages from elsewhere have no index. They show up in the export, where ``check_requirements`` refuses them.
    """
    found: dict[str, None] = {}
    for package in _uv_packages(text):
        source = package.get("source")
        if isinstance(source, dict) and "registry" in source:
            found[str(source["registry"])] = None
    if bad := [_shown(index) for index in found if not is_web_address(index)]:
        raise LockError(f"{UV_LOCK} names a package index that is not a plain https address: {', '.join(bad)}", bad)
    return list(found)


def hosts(name: str, text: str) -> list[str]:
    """Every host that the entries of a checked ``uv.lock`` or npm lockfile name, sorted."""
    if posixpath.basename(name) == UV_LOCK:
        addresses = uv_indexes(text)
        for package in _uv_packages(text):
            archives = [package.get("sdist"), *(package.get("wheels") or ())]
            addresses += [str(archive["url"]) for archive in archives if isinstance(archive, dict) and "url" in archive]
    else:
        addresses = [str(entry["resolved"]) for entry in _npm_packages(name, text).values()
                     if entry.get("resolved") and not entry.get("link")]
    return hosts_of(addresses)


def hosts_of(addresses: Iterable[str]) -> list[str]:
    """The hosts of web addresses, each once and sorted, with the port when there is one."""
    return sorted({urlsplit(address).netloc.rpartition("@")[2] for address in addresses} - {""})


_REQUIREMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*(?:\[[A-Za-z0-9._, -]+\])?==[A-Za-z0-9.!+_-]+(?:\s*;[^@]*)?")
_HASH = re.compile(r"--hash=sha(?:256|384|512):[0-9a-f]{64,128}")


def check_requirements(text: str) -> list[str]:
    """Every line of exported requirements that is not ``name==version`` with a hash: a path, an address, an option."""
    refused = []
    for line in _requirement_lines(text):
        wanted, *hashes = re.split(r"\s+(?=--hash=)", line)
        if not _REQUIREMENT.fullmatch(wanted) or "://" in wanted or "--" in wanted:
            refused.append(_shown(wanted))
        elif not hashes or not all(_HASH.fullmatch(each) for each in hashes):
            refused.append(f"{_shown(wanted)} has no hash")
    return refused


def _requirement_lines(text: str) -> Iterator[str]:
    """The lines with their continuations joined, without comments."""
    joined = re.sub(r"\\\r?\n", " ", text)
    for line in joined.splitlines():
        line = re.sub(r"(?:^|\s)#.*", "", line).strip()
        if line:
            yield line
