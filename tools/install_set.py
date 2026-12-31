"""install_set.py - Kata's versioned installed copy (``<set>``) and the check of installed skill files.

``<set>`` is ``<install-root>/sets/<platform>-<commit>/``: the runtime files of one commit and an
environment with Kata's own dependencies. The ``krun`` command and the Codex hooks run only from there, and
Codex skills link into it. Everything is compared with hashes recorded at install, never with a checkout.

    <install-root>/current.json              which set each platform uses (``read_current``)
    <install-root>/host-codex.json           what was installed into the Codex skills folder
    <set>/kata-set.json                      the hash of every other file of the set

``kata-set.json`` is ``{schema, commit, platform, python: {version, base}, files: {rel: sha256}}``. ``rel`` uses
forward slashes. The value of a link is the SHA-256 of the text ``link:<target>``; no link is followed. A set that
was built is never changed: a damaged one is replaced as a whole.

Contract: DESIGN L30, L31 (``--program-dir``), L33, L37.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tomllib
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

import krun_env
from fs_atomic import atomic_write_text, patiently
from krun_env import DEFAULT_DEPS, Deps, Problem, Refusal

#: Version of the set and of its record. Skill text can ask for a newer one (L30).
SCHEMA = 1

MANIFEST = "kata-set.json"
CURRENT = "current.json"

#: What a set holds. ``tools/tests`` stays out.
_SHARED = ("tools", "adapters", "protocol", "AGENTS.md", "docs")
_CONTENTS = {"claude": _SHARED, "codex": (*_SHARED, "skills", "modules")}

#: An exported commit holds none of these; a working checkout may.
_NOT_KATAS = frozenset({*krun_env.REBUILDABLE_DIRS, ".venv", ".kata"})

#: The only settings of ``uv`` that are passed on. The others could change what is built, or where.
_UV_KEPT = ("UV_CACHE_DIR", "UV_OFFLINE", "UV_HTTP_TIMEOUT", "UV_NATIVE_TLS", "UV_SYSTEM_CERTS")
_UV_TIMEOUT = 900

#: Where each host reads skills, below its host folder. Only Codex stops on altered skills (L37).
_SKILLS_DIR = {"codex": ".agents/skills"}

#: Kata's notes in a copied skill folder (``kata_install``). They are not skill text.
_MARKER = ".kata-managed"
_MARKERS = frozenset({_MARKER, ".kata-overlay-materialized"})


class SetError(ValueError):
    """The set cannot be built or read. The message says why and names what is missing."""


@dataclass(frozen=True)
class Finding:
    """One installed entry that is not as Kata left it. ``path`` is absolute."""

    path: str
    kind: str  # "altered" | "foreign" | "missing" | "stale"


# --------------------------------------------------------------------------- #
# Hashes and records
# --------------------------------------------------------------------------- #


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _files(folder: Path) -> Iterator[tuple[str, Path]]:
    """Every file and every link below ``folder``, by its name with forward slashes. Follows no link."""

    def fail(error: OSError) -> None:
        raise error

    for here, folders, names in os.walk(folder, onerror=fail):
        linked = [name for name in folders if _is_link(Path(here, name))]
        folders[:] = sorted(set(folders) - set(linked))
        for name in sorted(names + linked):
            path = Path(here, name)
            yield path.relative_to(folder).as_posix(), path


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _hash(path: Path, *, as_text: bool = False) -> str:
    """The hash of a file or link. ``as_text`` ignores the line endings of a file without NUL bytes."""
    if _is_link(path):
        return _sha256(b"link:" + os.fsencode(os.readlink(path)))
    if not path.is_file():
        return "not a file"
    data = path.read_bytes()
    if as_text and b"\0" not in data:
        data = data.replace(b"\r\n", b"\n")
    return _sha256(data)


def _read_json(path: Path) -> dict:
    """A JSON object, or ``{}`` when the file does not exist."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        raise SetError(f"{path} cannot be read ({error}). Move it away and install Kata again.") from error
    if not isinstance(value, dict):
        raise SetError(f"{path} is not a JSON object. Move it away and install Kata again.")
    return value


def _write_json(path: Path, value: dict) -> None:
    atomic_write_text(path, json.dumps(value, sort_keys=True, indent=2) + "\n")


def _manifest(set_path: Path) -> dict:
    """The set's record, checked for the fields that are used here."""
    value = _read_json(set_path / MANIFEST)
    if not isinstance(value.get("files"), dict) or not isinstance(value.get("commit"), str):
        raise SetError(f"{set_path} has no usable {MANIFEST}. Install Kata again.")
    return value


def set_python(set_path: str | os.PathLike[str], os_name: str = os.name) -> Path:
    """The Python of a set's own environment."""
    return Path(set_path, "venv", *(("Scripts", "python.exe") if os_name == "nt" else ("bin", "python")))


def read_current(install_root: str | os.PathLike[str]) -> dict:
    """``current.json``: ``{platform: {commit, path, manifestSha256, python, programDirs}}``, or ``{}``.

    ``python`` is the program that starts files of the set.
    """
    return _read_json(Path(install_root) / CURRENT)


# --------------------------------------------------------------------------- #
# Building a set (L30)
# --------------------------------------------------------------------------- #


def _copy(source: Path, target: Path, platform: str) -> None:
    """Copy Kata's runtime files. A missing part or a link is an error, so a set is never incomplete."""

    def fail(error: OSError) -> None:
        raise SetError(f"{error.filename} cannot be read: {error.strerror}")

    def one(rel: Path) -> None:
        if _is_link(source / rel) or not (source / rel).is_file():
            raise SetError(f"{rel.as_posix()} in the source folder is not a plain file")
        (target / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(source / rel, target / rel)

    for name in _CONTENTS[platform]:
        top = source / name
        if not top.is_dir() or _is_link(top):
            one(Path(name))
            continue
        for here, folders, names in os.walk(top, onerror=fail):
            rel = Path(here).relative_to(source)
            links = [folder for folder in folders if _is_link(Path(here, folder))]
            folders[:] = [
                folder for folder in folders
                if folder not in _NOT_KATAS and folder not in links and rel / folder != Path("tools", "tests")
            ]
            for entry in [*names, *links]:
                one(rel / entry)


def _find_uv(deps: Deps) -> tuple[str, str]:
    """``uv`` and the search path without relative and temporary folders, where a worker could plant one."""
    entries = [
        entry for entry in deps.environ.get("PATH", "").split(os.pathsep)
        if os.path.isabs(entry) and not krun_env.lies_in(entry, deps.temp_dirs)
    ]
    path = os.pathsep.join(entries)
    program = shutil.which("uv", path=path) if entries else None
    if program is None or not os.path.isabs(program):
        raise SetError("uv was not found on PATH. Kata's installed copy needs it for its environment.")
    return program, path


def _refuse_workspace_above(source: Path) -> None:
    """A uv workspace in a folder above would replace the commit's own ``uv.lock``."""
    for folder in (source, *source.parents):
        try:
            settings = tomllib.loads((folder / "pyproject.toml").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if "workspace" in settings.get("tool", {}).get("uv", {}):
            raise SetError(f"{folder / 'pyproject.toml'} is a uv workspace above Kata's files. Export them elsewhere.")


def _make_environment(source: Path, staging: Path, tools_python: str | os.PathLike[str], deps: Deps) -> dict:
    """Build ``venv/`` from the commit's own lockfile. Returns ``{version, base}`` of its Python."""
    _refuse_workspace_above(source)
    uv, path = _find_uv(deps)
    dropped = ("VIRTUAL_ENV", "PYTHONHOME", "PYTHONPATH")
    env = {
        name: value for name, value in deps.environ.items()
        if name not in dropped and (name in _UV_KEPT or not name.startswith("UV_"))
    }
    env.update(
        PATH=path, UV_PROJECT_ENVIRONMENT=str(staging / "venv"), UV_LINK_MODE="copy",
        UV_NO_CONFIG="1", UV_COMPILE_BYTECODE="0",
    )
    argv = [uv, "sync", "--frozen", "--no-dev", "--project", str(source / "tools"), "--python", str(tools_python)]
    try:
        done = deps.run(argv, cwd=staging, env=env, timeout=_UV_TIMEOUT)
    except Refusal as error:
        raise SetError(error.message) from error
    if done.exit != 0:
        why = "it took too long" if done.timed_out else (done.err.strip() or done.out.strip())[-2000:]
        raise SetError(f"Kata's environment could not be built with uv (exit {done.exit}): {why}")
    if not set_python(staging, deps.os_name).is_file():
        raise SetError("uv reported success, but the new environment has no Python")
    lines = (staging / "venv" / "pyvenv.cfg").read_text(encoding="utf-8").splitlines()
    settings = {key.strip(): value.strip() for key, _, value in (line.partition("=") for line in lines)}
    return {"version": settings.get("version_info", ""), "base": settings.get("home", "")}


def _put_in_place(staging: Path, final: Path, token: str) -> None:
    """Rename the finished set. A damaged set of the same commit is moved away first, and back on failure."""
    if not os.path.lexists(final):
        patiently(os.rename, staging, final)
        return
    aside = final.with_name(f".replaced-{final.name}-{token}")
    patiently(os.rename, final, aside)
    try:
        patiently(os.rename, staging, final)
    except BaseException:
        patiently(os.rename, aside, final)
        raise
    shutil.rmtree(aside, ignore_errors=True)


def _make(source: Path, final: Path, platform: str, commit: str, tools_python: str | os.PathLike[str], deps: Deps) -> None:
    token = deps.token(8)
    staging = final.with_name(f".building-{final.name}-{token}")
    staging.mkdir(parents=True)
    try:
        _copy(source, staging, platform)
        python = _make_environment(source, staging, tools_python, deps)
        files = {rel: _hash(path) for rel, path in _files(staging)}
        _write_json(staging / MANIFEST, {
            "schema": SCHEMA, "commit": commit, "platform": platform, "python": python, "files": files,
        })
        _put_in_place(staging, final, token)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def _checked_program_dirs(folders: Iterable[str | os.PathLike[str]], deps: Deps) -> list[str]:
    """The folders of ``--program-dir``. A relative, missing or temporary one is refused (AM-43)."""
    checked = []
    for folder in folders:
        if not os.path.isabs(folder) or not os.path.isdir(folder):
            raise SetError(f"--program-dir {os.fspath(folder)}: not the full path of a folder")
        if krun_env.lies_in(folder, deps.temp_dirs):
            raise SetError(f"--program-dir {os.fspath(folder)}: a worker can write in a temporary folder")
        checked.append(os.fspath(folder))
    return list(dict.fromkeys(checked))


def build(
    source: str | os.PathLike[str],
    commit: str,
    platform: str,
    tools_python: str | os.PathLike[str],
    install_root: str | os.PathLike[str],
    *,
    program_dirs: Iterable[str | os.PathLike[str]] | None = None,
    deps: Deps = DEFAULT_DEPS,
) -> Path:
    """Build ``<set>`` from the exported files of ``commit`` in ``source``, make it the current one, return it.

    A set of this commit that is still as recorded is used again. On any failure the old set, if there is one,
    and ``current.json`` stay as they were. ``program_dirs`` None keeps the recorded folders.
    """
    if platform not in _CONTENTS:
        raise SetError(f"no installed copy exists for platform {platform!r}")
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit or ""):
        raise SetError(f"{commit!r} is not a full commit id")
    folders = None if program_dirs is None else _checked_program_dirs(program_dirs, deps)
    root = Path(os.path.realpath(install_root))
    current = read_current(root)
    final = root / "sets" / f"{platform}-{commit}"
    if not os.path.lexists(final) or verify(final, os_name=deps.os_name):
        _make(Path(os.path.realpath(source)), final, platform, commit, tools_python, deps)
    if folders is None:
        folders = (current.get(platform) or {}).get("programDirs") or []
    current[platform] = {
        "commit": commit, "path": str(final), "manifestSha256": _sha256((final / MANIFEST).read_bytes()),
        "python": str(set_python(final, deps.os_name)), "programDirs": folders,
    }
    _write_json(root / CURRENT, current)
    return final


# --------------------------------------------------------------------------- #
# Checking a set (L30)
# --------------------------------------------------------------------------- #


def verify(set_path: str | os.PathLike[str], *, os_name: str = os.name) -> list[Problem]:
    """What differs from the set's record. An empty list means that the set is as it was built.

    When ``current.json`` names this set, the record itself is compared with the hash kept there.
    """
    top = Path(os.path.realpath(set_path))
    try:
        manifest = _manifest(top)
        entry = read_current(top.parent.parent).get(manifest.get("platform")) or {}
        found = {rel: _hash(path) for rel, path in _files(top) if rel != MANIFEST}
        record = _sha256((top / MANIFEST).read_bytes())
    except (SetError, OSError) as error:
        return [Problem("set-unreadable", str(error), (str(top),))]
    problems = []
    name = f"{manifest.get('platform')}-{manifest['commit']}"
    if manifest.get("schema") != SCHEMA or top.name != name:
        problems.append(Problem("set-mismatch", f"{MANIFEST} describes {name}, not this folder", (top.name,)))
    if entry.get("path") == str(top) and entry.get("manifestSha256") != record:
        problems.append(Problem("record-changed", f"{MANIFEST} is not the one that was installed", (MANIFEST,)))
    known = manifest["files"]
    for code, what, names in (
        ("file-changed", "changed", [rel for rel in found if rel in known and found[rel] != known[rel]]),
        ("file-added", "added", [rel for rel in found if rel not in known]),
        ("file-missing", "removed", [rel for rel in known if rel not in found]),
    ):
        if names:
            problems.append(Problem(code, f"{len(names)} file(s) of the installed copy were {what}", tuple(sorted(names))))
    python = set_python(top, os_name)
    if not python.is_file():
        problems.append(Problem("python-missing", "the Python of the installed copy no longer exists", (str(python),)))
    return problems


# --------------------------------------------------------------------------- #
# Installed skill files (L37)
# --------------------------------------------------------------------------- #


def _skills_dir(platform: str, host_dir: str | os.PathLike[str]) -> Path:
    if platform not in _SKILLS_DIR:
        raise ValueError(f"installed skills are not checked for platform {platform!r}")
    return Path(os.path.realpath(host_dir)) / _SKILLS_DIR[platform]


def _skill_folders(set_path: Path) -> dict[str, Path]:
    """Every folder of the set that gets a place in the skills folder, by its name there."""
    from kata_install import iter_shared_base_dirs, iter_skill_dirs  # it imports this module

    folders = (*iter_skill_dirs(set_path), *iter_shared_base_dirs(set_path))
    return {folder.name: Path(os.path.realpath(folder)) for folder in folders}


def _host_hashes(folder: Path, os_name: str) -> dict[str, str]:
    return {rel: _hash(path, as_text=os_name == "nt") for rel, path in _files(folder) if rel not in _MARKERS}


def _recorded(platform: str, skills: Path, set_path: Path) -> tuple[str | None, dict[str, dict[str, str]]]:
    """The commit and the hashes, by installed name, of the last install into this skills folder."""
    record = _read_json(set_path.parent.parent / f"host-{platform}.json")
    if record.get("skillsDir") != str(skills):
        return None, {}
    entries: dict[str, dict[str, str]] = {}
    for path, value in (record.get("files") or {}).items():
        name, _, rel = path.partition("/")
        entries.setdefault(name, {})[rel] = value
    return record.get("commit"), entries


def _leads_to_kata(target: Path, name: str) -> bool:
    """True for a skill folder of another set or of a Kata checkout, also when that is gone."""
    for root in target.parents[1:3]:
        if target.name == name and target.relative_to(root).parts[0] in ("skills", "modules"):
            return (root / "tools" / "kata_install.py").is_file() or not root.exists()
    return False


def _differences(place: Path, have: Mapping[str, str], wanted: Mapping[str, str]) -> list[Finding]:
    return [
        Finding(str(place / rel), "altered" if rel in have else "missing")
        for rel in sorted({*have, *wanted}) if have.get(rel) != wanted.get(rel)
    ]


def check_host_files(
    platform: str, host_dir: str | os.PathLike[str], set_path: str | os.PathLike[str], *, os_name: str = os.name
) -> list[Finding]:
    """What is wrong with the installed skills. Reads only; an empty list means that all is as installed.

    ``altered`` and ``foreign`` hold something that is not Kata's and are never overwritten without the
    operator. ``missing`` and ``stale`` (Kata's own, from another commit) are put right by an install.
    Hashes come from the last install; overlays that Kata applied are therefore no finding.
    """
    top = Path(os.path.realpath(set_path))
    skills = _skills_dir(platform, host_dir)
    folders = _skill_folders(top)
    commit, recorded = _recorded(platform, skills, top)
    same_commit = commit == _manifest(top)["commit"]
    found: list[Finding] = []
    for name in sorted({*folders, *recorded}):
        place, wanted, base = skills / name, folders.get(name), recorded.get(name)
        if not os.path.lexists(place):
            if wanted or same_commit:
                found.append(Finding(str(place), "missing"))
        elif _is_link(place):
            target = Path(os.path.realpath(place))
            # An altered skill may no longer refer to a shared folder, so a name of this set can be unknown here.
            if target == wanted or (wanted is None and target.is_relative_to(top)):
                if same_commit and base is not None:
                    found += _differences(place, _host_hashes(place, os_name) if place.is_dir() else {}, base)
            elif _leads_to_kata(target, name):
                found.append(Finding(str(place), "stale"))
            elif wanted:
                found.append(Finding(str(place), "foreign"))
        elif not (place / _MARKER).is_file():
            if wanted:
                found.append(Finding(str(place), "foreign"))
        else:
            have = _host_hashes(place, os_name)
            new = _host_hashes(wanted, os_name) if wanted else None
            if same_commit and base is not None:
                found += _differences(place, have, base)
            elif have == new:
                continue
            elif have == base:
                found.append(Finding(str(place), "stale"))
            else:
                found += _differences(place, have, base if base is not None else new or {})
    return found


def record_host_files(
    platform: str, host_dir: str | os.PathLike[str], set_path: str | os.PathLike[str], *, os_name: str = os.name
) -> None:
    """Write the hash of every installed skill file to ``host-<platform>.json``. Call it after the overlays."""
    top = Path(os.path.realpath(set_path))
    skills = _skills_dir(platform, host_dir)
    files = {
        f"{name}/{rel}": value
        for name in _skill_folders(top) if (skills / name).is_dir()
        for rel, value in _host_hashes(skills / name, os_name).items()
    }
    _write_json(top.parent.parent / f"host-{platform}.json", {
        "schema": SCHEMA, "platform": platform, "commit": _manifest(top)["commit"],
        "hostDir": os.path.realpath(host_dir), "skillsDir": str(skills), "files": files,
    })
