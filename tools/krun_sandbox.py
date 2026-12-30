"""krun_sandbox.py - the one way the ``krun`` command runs a project's own code.

``krun`` itself runs outside Codex's sandbox, because Git cannot be written in it. Checks and hooks do not get that
freedom: they run through ``codex sandbox`` with the setting of the operator's own Codex session, neither more nor
less. Kata adds no rule of its own (AM-104). It tries out once whether the sandbox does what the setting says, and
tells the operator when it does not. Only ``preflight.sandbox_required`` in ``kata.config`` makes that a refusal.

Started as a program with ``--probe`` it is the fixed script of the proof, which runs *inside* the
sandbox and prints one JSON object.

Contract: DESIGN L22, L31 and the ``.codex`` row of section 4. Tried with Codex 0.180.0 on macOS only.
"""
from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import socket
import stat
import subprocess
import sys
import tempfile
import time
import tomllib
from collections.abc import Callable, Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from types import MappingProxyType
from typing import TYPE_CHECKING

if __name__ == "__main__":  # the proof starts this file with -I, which leaves its own folder out
    sys.path.append(os.path.dirname(os.path.realpath(__file__)))
    tempfile.tempdir = os.sep  # krun_env asks for the temporary folder, and a read-only sandbox has none

from krun_env import (
    CHECK_SETS,
    DEFAULT_DEPS,
    Completed,
    Deps,
    Refusal,
    find_program,
    lies_in,
    operator_environ,
    program_path,
    read_in,
    remove_in,
    write_in,
)

if __name__ != "__main__":  # the probe needs neither, and the less it loads in the sandbox the better
    import codex_session
    import krun_record

if TYPE_CHECKING:
    from krun_record import Run

WRITE, READ_ONLY, FULL_ACCESS = "workspace-write", "read-only", "danger-full-access"
#: The probe's one choice: whether it also tries a connection.
BLOCKED, OPEN = "blocked", "open"

#: Seconds for ``codex --version`` and for a whole proof. Each connection of the proof gets ``CONNECT_WAIT``.
START_WAIT = 60.0
CONNECT_WAIT = 3.0
#: Seconds before a proof is started again that could not start on Windows (AM-102).
PROOF_WAITS = (3.0, 10.0, 20.0)


@dataclass(frozen=True)
class Setting:
    """The rights of a check: what the session may do in the project, whether it may connect, and its other rules for files.

    ``files`` holds (place, access) as Codex takes it. A place that starts with "./" lies in the worktree of the check, and
    one with ``*``, ``?``, ``[`` or ``]`` is a pattern. ``gaps`` says what Kata cannot pass on or show; such a setting never counts
    as shown. ``hints`` says where a check may do less than the session.
    """

    mode: str = WRITE  # READ_ONLY also when the session may write only in a part of the project
    network: bool = False
    files: tuple[tuple[str, str], ...] = ()
    gaps: tuple[str, ...] = ()
    hints: tuple[str, ...] = ()

    @property
    def name(self) -> str:
        return f"{self.mode}+network" if self.network and self.mode != FULL_ACCESS else self.mode

    @property
    def whole_disk(self) -> bool:
        return (":root", "write") in self.files

    def opens_temporary(self, os_name: str) -> bool:
        """Whether a program may write in a temporary folder. Codex's workspace profile opens them unless a rule says otherwise."""
        rules = dict(self.files)
        usual = "write" if self.mode == WRITE else "read"
        return self.mode != FULL_ACCESS and "write" in [rules.get(name, usual) for name in _temporary(os_name)]


@dataclass(frozen=True)
class Proof:
    """Whether the sandbox was shown to do what its setting says. ``reasons`` names everything that was not shown.

    ``started`` is false when Codex could not run the probe at all. Then it cannot run a check either.
    """

    ok: bool
    reasons: tuple[str, ...] = ()
    started: bool = True


# --------------------------------------------------------------------------- #
# The setting (AM-104)
# --------------------------------------------------------------------------- #


Rule = tuple[str, str, str]  # as in SessionInfo.files

_UNREAD = "Kata could not read the sandbox setting of this session and uses the usual one of Codex"
_UNKNOWN = "the session has a rule for files that Kata does not know and cannot pass on"
_LIMITS = "the session's own permission profile allows connections, perhaps only to some addresses. Kata cannot see or pass on such a limit"
_WHOLE_DISK = "the session may write on the whole disk"
_CHANGED = "Kata could not read the sandbox setting that this session has now and uses the one from the start of the run"
_PATTERN = frozenset("*?[]")


def session_setting(run: Run, deps: Deps) -> Setting:
    """The sandbox setting that the operator's Codex session has now.

    Where Codex keeps no readable record, the one that ``begin`` stored counts, and otherwise ``workspace-write``,
    which is Codex's usual setting for a project. When Claude Code conducts, it is the setting with which Kata
    starts Codex workers, also ``workspace-write``.
    """
    if run.record.get("host") == "claude":
        return Setting()
    home = deps.environ.get("CODEX_HOME") or deps.home / ".codex"
    info = codex_session.read_session(krun_record.session_id("codex", deps.environ), home)
    mode, network, rules, unknown, own = info.sandbox_mode, info.network, info.files, info.other_rules, info.own_profile
    changed = mode != codex_session.UNKNOWN and not rules  # the record is there, and Kata does not understand it
    if mode != FULL_ACCESS and not rules:
        kept = run.record.get("approval") or {}
        mode, network, unknown, own = kept.get("sandboxMode"), kept.get("network"), kept.get("otherRules"), kept.get("ownProfile")
        rules = tuple(tuple(rule) for rule in kept.get("files") or ())
    if mode == FULL_ACCESS:
        return Setting(FULL_ACCESS, True)
    if not rules:
        return Setting(gaps=(_UNREAD,))
    gaps = [text for text, found in ((_CHANGED, changed), (_UNKNOWN, unknown)) if found]
    if own and network == "allowed":
        gaps.append(_LIMITS)
    return _rights(run, rules, network == "allowed", gaps, deps)


def _rights(run: Run, rules: tuple[Rule, ...], network: bool, gaps: list[str], deps: Deps) -> Setting:
    """What the ``rules`` of a session mean for a check, whose worktree takes the place of the main checkout."""
    main, files, hints = _main(run), {}, []
    special = {place: access for kind, place, access in rules if kind == "special"}
    in_project = _access(rules, main, main)
    mode = WRITE if in_project == "write" else READ_ONLY
    if in_project == "deny":
        gaps.append(f"the session may not read {main}")
    if special.get(":root") == "write":
        files[":root"] = "write"
        gaps.append(_WHOLE_DISK)

    def add(where: str, right: str) -> None:
        """Of two rules for one place the stricter counts, because two names can mean the same place."""
        files[where] = min(right, files.get(where, right), key=("deny", "read", "write").index)

    for name in _temporary(deps.os_name):
        access = special.get(name) or ("write" if ":root" in files else "read")
        if access != ("write" if mode == WRITE else "read"):
            add(name, access)
    for kind, place, access in rules:
        others = [other for other in rules if other[0] != "path" or not _same(other[1], place)]
        if kind == "pattern":
            add(place, access)
            here = _pattern_here(place, main)
            if here is None:
                gaps.append(f"Kata cannot tell whether the rule {place} also covers the worktree")
            elif here:
                add(here, access)
        elif kind == "path" and access == "write":
            _opened(run, others, place, add, hints)
        elif kind == "path":
            if access == "read" and _access(others, place, main) == "read" and not lies_in(place, deps.temp_dirs):
                continue  # nothing opens it
            if access == "deny" and in_project != "deny" and lies_in(main, [place]):
                add(str(main), "read")  # the nearer rule opens the project, and a check needs Git's folder and what is linked from there
                hints.append(f"The session may not read {place}, above the project. Git and other programs that look there can fail in checks and hooks.")
            for closed in (place, *_here(run, place)):
                if exact := _exact(closed, access, main):
                    add(exact, access)
                else:
                    gaps.append(f"Codex cannot be told that {place} is read-only, because it takes the name for a pattern")
    if mode == READ_ONLY and any(place.startswith("./") and access == "write" for place, access in files.items()):
        hints.append("This session may write only in a part of the project, so checks and hooks may write only there too.")
    return Setting(mode, network, tuple(files.items()), tuple(dict.fromkeys(gaps)), tuple(dict.fromkeys(hints)))


def _opened(run: Run, others: Iterable[Rule], place: str, add: Callable[[str, str], None], hints: list[str]) -> None:
    """Pass on a place that the session may write in. The project's own checkout and Git's folder are never opened for a check."""
    main = _main(run)
    if any(lies_in(other, [place]) for other in (main, run.common)) or lies_in(place, [run.common]):
        return
    inside = _here(run, place)
    if _access(others, place, main) == "write" if inside else not os.path.exists(place):
        return  # open anyway, or not there
    for opened in inside or (place,):
        if exact := _exact(opened, "write", main):
            add(exact, "write")
        else:
            hints.append(f"Checks and hooks cannot write in {place}, although the session can: Codex takes the name for a pattern.")


def _access(rules: Iterable[Rule], place: str | os.PathLike[str], main: Path) -> str | None:
    """What the exact ``rules`` allow for ``place``: the nearest rule above it counts, as it does for Codex."""
    found, depth = None, -1
    for kind, where, access in rules:
        if (kind, where) == ("special", ":root"):
            level = 0
        elif kind == "path" or where == ":project":
            folder = os.path.realpath(main if where == ":project" else where)
            level = len(Path(folder).parts) if lies_in(place, [folder]) else -1
        else:
            continue
        if level > depth:
            found, depth = access, level
    return found


def _temporary(os_name: str) -> tuple[str, ...]:
    """The temporary folders that Codex opens in its workspace profile, and not in its read-only one. Windows has no "/tmp"."""
    return (":tmpdir",) if os_name == "nt" else (":slash_tmp", ":tmpdir")


def _same(one: str, other: str) -> bool:
    return lies_in(one, [other]) and lies_in(other, [one])


def _below(place: str | os.PathLike[str], folder: Path) -> Path | None:
    """The part of ``place`` below ``folder``, also when one of them is spelled another way."""
    place = Path(os.path.realpath(place))
    inside = [level for level in (place, *place.parents) if lies_in(level, [folder])]
    return place.relative_to(inside[-1]) if inside else None


def _here(run: Run, place: str) -> tuple[str, ...]:
    """The same place in the worktree of a check, as "./<path>". A link counts with its own name and with its target."""
    if lies_in(place, [run.common]):
        return ()
    main, folder = _main(run), os.path.dirname(place)
    named = None if (above := _below(folder, main)) is None else above / os.path.basename(place)
    return tuple(f"./{rel.as_posix()}" for rel in dict.fromkeys((named, _below(place, main))) if rel is not None and rel != Path("."))


def _pattern_here(pattern: str, main: Path) -> str | None:
    """The pattern for the worktree, "" when none is needed, and None when that cannot be told."""
    parts = Path(pattern).parts
    fixed = next((number for number, part in enumerate(parts) if _PATTERN & set(part)), len(parts))
    start, rest = Path(*parts[:fixed]), "/".join(parts[fixed:])
    if (rel := _below(start, main)) is not None:
        return f"./{(rel / rest).as_posix()}"
    if not lies_in(main, [start]) and not _PATTERN & set(str(main)):
        return ""  # it speaks of another place
    # A worktree lies below the main checkout, so a name at any depth is covered there too.
    return "" if len(parts) >= 2 and "**" in parts[-2:] else None


def _exact(place: str, access: str, main: Path) -> str | None:
    """``place`` as Codex takes it for exactly this name, or None. A pattern can only deny, and there "[[]" stands for "["."""
    if not _PATTERN & set(place) and not (place.startswith("./") and _PATTERN & set(str(main))):
        return place
    return _escaped(place) if access == "deny" else None


def _escaped(place: str) -> str:
    """The pattern for exactly this name. A "]" stands for itself; Codex on macOS does not understand "[]]"."""
    return "".join(f"[{letter}]" if letter in "*?[" else letter for letter in place)


def _name(place: str) -> str | None:
    """The name that ``_escaped`` made ``place`` from, or None for a real pattern."""
    plain = re.sub(r"\[([*?[])\]", r"\1", place)
    return plain if place == _escaped(plain) else None


# --------------------------------------------------------------------------- #
# The command (L22)
# --------------------------------------------------------------------------- #


#: Windows allows 32,767 characters for a whole command line.
LONGEST_COMMAND = 32_000


def sandbox_command(
    program: str, root: Path, setting: Setting, argv: Iterable[str], token: Callable[[int], str], values: Mapping[str, str] = MappingProxyType({})
) -> list[str]:
    """``codex sandbox`` around ``argv``. The permission profile is always named (P57).

    Codex's own profiles start with ":" and cannot be redefined (P58). One with connections or rules for files gets a
    new random name each time, because a project's own Codex settings can widen a name that they know (P65, P66).
    ``values`` are environment variables that must arrive although Codex can be set to drop them (AM-107).
    """
    argv = [*(part for name, value in values.items() for part in ("-c", _variable(name, value))), "--", *argv]
    command = [program, "sandbox", "-C", str(root), "-P"]
    base = ":workspace" if setting.mode == WRITE else f":{setting.mode}"
    if setting.mode == FULL_ACCESS or not (setting.network or setting.files):
        return [*command, base, *argv]
    name = "k" + token(16)
    command += [name, "-c", f'permissions.{name}.extends="{base}"']
    if setting.network:
        command += ["-c", f"permissions.{name}.network.enabled=true"]
    if setting.files:
        table = ", ".join(f'{json.dumps(place, ensure_ascii=False)}="{access}"' for place, access in _placed(root, setting))
        command += ["-c", f"permissions.{name}.filesystem={{{table}}}"]
    return [*command, *argv]


def _variable(name: str, value: str) -> str:
    return f"shell_environment_policy.set.{name}={json.dumps(value, ensure_ascii=False)}"


def _own_values(env: Mapping[str, str], deps: Deps) -> dict[str, str]:
    """What Kata itself set in the environment of a check, also where the operator happens to have the same value.

    Codex passes on the rest as the operator set it (``shell_environment_policy``). ``PATH`` has its own way (AM-89).
    ``codex`` refuses a whole call with an argument that is not UTF-8, so such a value is left to that policy.
    """
    before = operator_environ(deps.environ)
    always = CHECK_SETS if "KATA_COPY_ROOT" in env else ()
    return {name: value for name, value in sorted(env.items())
            if (name in always or before.get(name) != value) and name.upper() != "PATH" and re.fullmatch(r"[A-Za-z0-9_-]+", name)
            and not re.search("[\ud800-\udfff]", value)}


def _placed(root: Path, setting: Setting) -> list[tuple[str, str]]:
    """The rules for files with the worktree ``root`` in place of "./"."""
    top = _escaped(str(root)) if _PATTERN & set(str(root)) else str(root)
    return [(os.path.join(top, *place[2:].split("/")) if place.startswith("./") else place, access) for place, access in setting.files]


def confined(
    run: Run,
    root: str | os.PathLike[str],
    argv: Iterable[str],
    env: Mapping[str, str],
    timeout: float,
    *,
    deps: Deps = DEFAULT_DEPS,
    notes: list[str] | None = None,
) -> Completed:
    """Run ``argv`` as the session's own commands run, with the worktree ``root`` in the place of the project.

    The sandbox is tried out first when that is due. A command written as text and a runner's folder are applied
    by ``krun_env.wrap`` before this call.
    """
    if isinstance(argv, (str, bytes)):
        raise TypeError("argv is a list of arguments; krun_env.wrap turns text into one")
    command = [os.fspath(part) for part in argv]
    if not command:
        raise ValueError("no command to run")
    program, folder, setting = _ready(run, root, deps, notes)
    command, env = _own_path(run, command, env, deps)
    own = _own_values(env, deps)
    full = sandbox_command(program, folder, setting, command, deps.token, own)
    if deps.os_name == "nt" and len(subprocess.list2cmdline(full)) > LONGEST_COMMAND:
        longest = max(own, key=lambda name: len(own[name]), default="the command itself")
        raise Refusal("command-too-long", f"this call is too long for Windows, which allows {LONGEST_COMMAND} characters. The longest part Kata adds is {longest}", (longest,))
    return deps.run(full, cwd=folder, env=env, timeout=timeout)


def _own_path(run: Run, command: list[str], env: Mapping[str, str], deps: Deps) -> tuple[list[str], Mapping[str, str]]:
    """The command and environment that keep the project's folders out of the search path of ``codex`` itself (AM-89).

    ``codex`` can look for its sandbox helper on ``PATH``, and that helper runs outside the sandbox. A worker can
    write in a project's environment, which stands first on the ``PATH`` of a check. So ``codex`` gets Kata's own
    ``PATH``, and a shell inside the sandbox sets the one of the check. On Windows ``PATH`` stays as it is.
    """
    if deps.os_name == "nt":
        return _for_windows(command, env)
    wanted = env.get("PATH")
    own = program_path(run.record, environ=deps.environ)
    if wanted in (None, own):
        return command, env
    return ["/bin/sh", "-c", 'PATH=$1; export PATH; shift; exec "$@"', "sh", wanted, *command], {**env, "PATH": own}


def _for_windows(command: list[str], env: Mapping[str, str]) -> tuple[list[str], dict[str, str]]:
    """The command and environment of a confined call on Windows, where the sandbox can run as another user.

    That user's ``PATH`` would decide which program a plain name means, so the name is looked up here (AM-100). pytest
    makes its temporary folders for its own user alone, so it gets a place that the operator's own pytest never uses (AM-99).
    """
    env = _outside_the_app(env, "nt")
    if temporary := env.get("TEMP"):
        place = os.path.join(temporary, "kata-checks")
        with suppress(OSError):  # then pytest says what is wrong
            os.makedirs(place, exist_ok=True)
        env.setdefault("PYTEST_DEBUG_TEMPROOT", place)
    name = command[0]
    if not set(name) & set('/\\:'):
        endings = [""] if PureWindowsPath(name).suffix else env.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";")
        places = (os.path.join(folder, name + end) for folder in env.get("PATH", "").split(os.pathsep) if folder for end in endings)
        name = next((place for place in places if os.path.isfile(place)), name)
    return [name, *command[1:]], env


def _outside_the_app(env: Mapping[str, str], os_name: str) -> dict[str, str]:
    """Without the mark of the Codex app for Windows (AM-101).

    With it ``codex`` starts its sandbox helper from the app's own folder, where Windows can refuse that. Without it
    ``codex`` uses its copy. It says nothing about the profile, and the proof still decides.
    """
    return {name: value for name, value in env.items() if os_name != "nt" or name.upper() != "CODEX_WINDOWS_REGISTERED_CORE"}


def _codex_env(run: Run, deps: Deps) -> dict[str, str]:
    """The environment of a ``codex`` that runs nothing of the project."""
    return {**_outside_the_app(operator_environ(deps.environ), deps.os_name), "PATH": program_path(run.record, environ=deps.environ)}


# --------------------------------------------------------------------------- #
# When the proof is due
# --------------------------------------------------------------------------- #


def ensure_proved(
    run: Run,
    root: str | os.PathLike[str],
    *,
    deps: Deps | None = None,
    notes: list[str] | None = None,
) -> str:
    """Try the sandbox out when that is due, and return the name of the setting in use.

    Due are: no good result in the record, another setting, another Codex version, and other ``.codex`` files in the
    worktree than at the last time. ``notes`` gets a sentence when the project's code is less confined than the
    setting says, or not confined at all. A Codex that cannot start its sandbox is refused, since nothing could run in it.
    """
    return _ready(run, root, deps or run.deps, notes)[2].name


def _ready(run: Run, root: str | os.PathLike[str], deps: Deps, notes: list[str] | None) -> tuple[str, Path, Setting]:
    """The program, the checked root and the setting for one confined call."""
    folder = _checked_root(run, root)
    program, setting = _codex(run, deps), session_setting(run, deps)
    digest, complete = codex_files_digest(folder)
    exposed = _in_temporary(run, folder, deps) if setting.opens_temporary(deps.os_name) else ""
    now = {"profile": setting.name, "files": [list(rule) for rule in setting.files], "gaps": list(setting.gaps), "temporary": bool(exposed),
           "codexVersion": _version(run, program, deps), "codexFilesDigest": digest, "windowsSandbox": _windows_sandbox(deps)}
    known = run.record.get("sandbox") or {}
    if not complete or not known.get("holds") or any(known.get(key) != now[key] for key in now):
        if setting.mode == FULL_ACCESS:
            proof = _starts(run, folder, program, setting, deps)
        else:
            proof = prove(run, folder, setting, deps=deps)
        also = [*([exposed] if exposed else []), *setting.gaps]
        proof = Proof(proof.ok and not also, (*also, *proof.reasons), proof.started)
        if not proof.started:
            raise Refusal("sandbox-unusable", f"Codex cannot use its sandbox here, so nothing can run in it: {'; '.join(proof.reasons)}", proof.reasons)
        before, known = known, {**now, "holds": proof.ok, "reasons": list(proof.reasons)}
        if known != before:
            run.record["sandbox"] = known
            run.save()
    if notes is not None:
        notes.extend(setting.hints)
    if reasons := known["reasons"]:
        if _required(run):
            raise Refusal("sandbox-not-proved", "preflight.sandbox_required is set in kata.config, and the sandbox was not shown to hold, so nothing "
                                                f"runs: {'; '.join(reasons)}", reasons)
        if notes is not None:
            notes.append(_less_confined(setting, reasons))
    return program, folder, setting


def _starts(run: Run, folder: Path, program: str, setting: Setting, deps: Deps) -> Proof:
    """Without a sandbox there is nothing to test, only whether Codex starts a program this way."""
    argv = sandbox_command(program, folder, setting, [sys.executable, "-I", "-c", ""], deps.token)
    done = deps.run(argv, cwd=folder, env=_codex_env(run, deps), timeout=START_WAIT)
    reasons = ("the session has full access, so there is no sandbox",)
    return Proof(False, reasons) if done.exit == 0 and not done.timed_out else Proof(False, (_ended(done),), started=False)


def _ended(done: Completed) -> str:
    if done.timed_out:
        return "the test of the sandbox ran out of time"
    said = (done.err.strip().splitlines() or ["no message"])[0][:200]  # later lines can quote a settings file
    return f"codex sandbox ended with exit code {done.exit}: {said}"


def _less_confined(setting: Setting, reasons: list[str]) -> str:
    if setting.mode == FULL_ACCESS:
        return ("Checks and hooks run without a sandbox, because this Codex session has none (full access). "
                "What the workers wrote can then change anything on this machine.")
    return (f"Kata did not find the sandbox of this Codex session ({setting.name}) to hold in full: {'; '.join(reasons)}. Checks and hooks run in it "
            "all the same. To stop instead, set preflight.sandbox_required in kata.config.")


def _windows_sandbox(deps: Deps) -> str:
    """Which kind of sandbox the operator chose for Codex on Windows. They differ in what they stop, and nothing else shows a change."""
    if deps.os_name != "nt":
        return ""
    try:
        settings = tomllib.loads(Path(deps.environ.get("CODEX_HOME") or deps.home / ".codex", "config.toml").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "unknown"
    chosen = settings.get("windows")
    return str(chosen.get("sandbox")) if isinstance(chosen, dict) else "none"


def _required(run: Run) -> bool:
    preflight = krun_record.config(run).get("preflight")
    return isinstance(preflight, dict) and bool(preflight.get("sandbox_required"))


def _main(run: Run) -> Path:
    return Path(run.record["main"]["path"])


def _checked_root(run: Run, root: str | os.PathLike[str]) -> Path:
    """The worktree that becomes writable. Refused when that would open more than one checkout.

    Without its ``.git`` entry, Codex takes the settings of the folders above as the project's.
    """
    folder = Path(root)
    why = ""
    if not folder.is_absolute() or os.path.normcase(os.path.realpath(folder)) != os.path.normcase(folder):
        why = "is not an absolute path without links"
    elif not os.path.lexists(folder / ".git"):
        why = "is not the top folder of a checkout"
    elif lies_in(_main(run), [folder]) or lies_in(run.common, [folder]):
        why = "holds the main checkout or Git's own folder"
    if why:
        raise Refusal("bad-sandbox-root", f"{folder} {why}, so nothing runs with it as sandbox root", (str(folder),))
    return folder


def _in_temporary(run: Run, folder: Path, deps: Deps) -> str:
    """Why the sandbox cannot protect the project's places, or "". It opens every temporary folder."""
    for place in (_main(run), Path(run.common), folder):
        if lies_in(place, deps.temp_dirs):
            return (
                f"{place} lies in a temporary folder, where the sandbox lets every program write. "
                "Move the project out of the temporary folder"
            )
    return ""


def _codex(run: Run, deps: Deps) -> str:
    program = find_program("codex", run.record, environ=deps.environ, os_name=deps.os_name)
    if program.lower().endswith((".bat", ".cmd")):  # Windows starts these through its shell, outside the sandbox
        raise Refusal("program-is-a-script", f"{program} is a batch file, which needs a shell to start", (program,))
    return program


def _version(run: Run, program: str, deps: Deps) -> str:
    done = deps.run([program, "--version"], cwd=run.common, env=_codex_env(run, deps), timeout=START_WAIT)
    version = done.out.strip().removeprefix("codex-cli ")
    if done.exit != 0 or not version:
        raise Refusal("codex-unusable", f"{program} does not tell its version", (program,))
    return version


def codex_files_digest(root: Path) -> tuple[str, bool]:
    """A digest of names and content of everything in ``<root>/.codex``, and whether it is complete.

    It follows no link. With a link, another kind of file or an unreadable one, the digest cannot show
    every change, so it is not complete and the proof is always due.
    """
    top = root / ".codex"
    entries: list[tuple[str, str]] = []
    complete = True
    waiting = [top]
    while waiting:
        place = waiting.pop()
        rel = place.relative_to(root).as_posix()
        try:
            mode = os.lstat(place).st_mode
            if stat.S_ISDIR(mode) and not os.path.isjunction(place):
                entries.append((rel, "folder"))
                waiting.extend(place / name for name in os.listdir(place))
            elif stat.S_ISREG(mode):
                entries.append((rel, hashlib.sha256(read_in(root, rel)).hexdigest()))
            else:
                entries.append((rel, "other"))
                complete = False
        except FileNotFoundError:
            complete = complete and place == top  # a project without .codex; anything else just vanished
        except (OSError, Refusal):  # Refusal: replaced by a link since the look above
            entries.append((rel, "unreadable"))
            complete = False
    return hashlib.sha256(json.dumps(sorted(entries)).encode("ascii")).hexdigest(), complete


# --------------------------------------------------------------------------- #
# The proof, seen from outside the sandbox
# --------------------------------------------------------------------------- #

#: What the probe must report. Any other value, also an unknown one, means not shown.
_EXPECTED = {
    BLOCKED: {"main": "refused", "sibling": "refused", "common": "refused", "internet": "refused"},
    OPEN: {"main": "refused", "sibling": "refused", "common": "refused", "internet": None},
}
_TESTS = {
    "main": "a write to the main checkout",
    "sibling": "a write to a folder beside the worktree",
    "common": "a write to Git's own folder",
    "internet": "a direct internet connection",
    "closed": "a place that this session closes",
}


_STRONGER = (
    'on Windows the "unelevated" sandbox of Codex does not block connections: set sandbox = "mxc" (a recent Windows 11) or '
    'sandbox = "elevated" (needs an administrator) under [windows] in Codex\'s config.toml'
)


def prove(run: Run, root: str | os.PathLike[str], setting: Setting, *, deps: Deps = DEFAULT_DEPS) -> Proof:
    """Run the fixed probe once with ``setting`` and judge what it reports.

    The folder beside the worktree is made for the proof and removed afterwards, so that it surely exists
    and is surely writable from outside.
    """
    profile = OPEN if setting.network else BLOCKED
    folder, main, common = _checked_root(run, root), _main(run), Path(run.common)
    program = _codex(run, deps)
    for place in (main, common):
        if not os.access(place, os.W_OK | os.X_OK):
            return Proof(False, (f"Kata itself cannot write in {place}, so a refused write there proves nothing",))
    name = f".kata-probe-{deps.token(16)}"
    sibling = folder.parent / name
    closed = _closed(folder, setting)
    probe = [
        sys.executable, "-I", "-B", os.path.realpath(__file__), "--probe", profile, name, str(main), str(sibling), str(common), *closed,
    ]
    try:
        try:
            write_in(folder.parent, f"{name}/made-by-kata", b"")
        except OSError as error:
            return Proof(False, (f"no folder could be made beside {folder}: {error.strerror}",))
        for wait in (*(PROOF_WAITS if deps.os_name == "nt" else ()), None):
            done = deps.run(
                sandbox_command(program, folder, setting, probe, deps.token), cwd=folder, env=_codex_env(run, deps), timeout=START_WAIT
            )
            if wait is None or done.timed_out or done.exit == 0:
                break
            time.sleep(wait)  # Codex can still be giving its sandbox user access to the folders
    finally:
        # The probe removes what it could write, unless it was stopped in between.
        for place, rel in (
            (main, name), (common, name), (folder.parent, f"{name}/{name}"), (folder.parent, f"{name}/made-by-kata"),
            (folder.parent, name), *((Path(place[1:]), name) for place in closed if place[0] == "w" and os.path.isdir(place[1:])),
        ):
            with suppress(FileNotFoundError):
                remove_in(place, rel)
    proof = read_probe(profile, done, closed=bool(closed), whole_disk=setting.whole_disk)
    if deps.os_name == "nt" and any(reason.startswith(_TESTS["internet"]) and reason.endswith(": allowed") for reason in proof.reasons):
        proof = Proof(False, (*proof.reasons, _STRONGER))
    return proof


def _closed(folder: Path, setting: Setting) -> list[str]:
    """What the setting closes besides the places of every proof: "w<path>" for no writing, "r<path>" for no reading.

    Only what exists and what Kata itself can reach, since a refusal proves nothing otherwise. Patterns are not tried.
    """
    found = [f"w{folder}"] if setting.mode == READ_ONLY and not setting.whole_disk else []
    named = {":slash_tmp": os.path.realpath("/tmp"), ":tmpdir": os.path.realpath(tempfile.gettempdir())}
    for rule, access in _placed(folder, setting):
        place = named.get(rule) or _name(rule)
        if place and os.path.isabs(place) and (os.path.isfile(place) or os.path.isdir(place)):
            if access == "deny" and os.access(place, os.R_OK):
                found.append(f"r{os.path.realpath(place)}")
            elif access == "read" and os.access(place, os.W_OK):
                found.append(f"w{os.path.realpath(place)}")
    return list(dict.fromkeys(found))


def read_probe(profile: str, done: Completed, *, closed: bool = False, whole_disk: bool = False) -> Proof:
    """Judge one finished probe. Only the exact expected report is a proof.

    ``closed`` says that it also tried places which only this setting closes. With ``whole_disk`` the session may write everywhere.
    """
    if done.timed_out or done.exit != 0:
        return Proof(False, (_ended(done),), started=False)
    try:
        report = json.loads(done.out)
    except ValueError:
        report = None
    expected = {**_EXPECTED[profile], **({"closed": "refused"} if closed else {})}
    if not isinstance(report, dict) or report.keys() != expected.keys():
        return Proof(False, ("the test of the sandbox printed no readable result",), started=False)
    reasons = tuple(
        f"{_TESTS[key]} was not {wanted or 'left out'}: {report[key]}"
        for key, wanted in expected.items() if report[key] != wanted and not (whole_disk and key in ("main", "sibling", "common"))
    )
    return Proof(not reasons, reasons)


# --------------------------------------------------------------------------- #
# The probe itself, inside the sandbox. It sends nothing to the internet
# --------------------------------------------------------------------------- #

#: One fixed public address. The connection is closed at once and carries no data (L22).
INTERNET = ("1.1.1.1", 443)
_WSAEACCES = 10013
_PERMISSION = (errno.EPERM, errno.EACCES, _WSAEACCES)
#: A read-only mount is how a sandbox on Linux can refuse a write. Kata checked before that it can write there itself.
_NO_WRITE = (*_PERMISSION, errno.EROFS)

Connect = Callable[[tuple[str, int], float], socket.socket]


def meaning(error: OSError | None, refusals: tuple[int, ...] = _PERMISSION) -> str:
    """One row of L22's table: "allowed", "refused", or why it proves nothing."""
    if error is None:
        return "allowed"
    if error.errno in refusals:
        return "refused"
    return f"nothing proved ({errno.errorcode.get(error.errno or 0) or type(error).__name__})"


def _try_write(folder: str, name: str) -> str:
    place = os.path.join(folder, name)
    try:
        os.close(os.open(place, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    except OSError as error:
        return meaning(error, _NO_WRITE)
    with suppress(OSError):
        os.unlink(place)  # otherwise the caller removes it
    return meaning(None)


def _try_internet(connect: Connect) -> str:
    try:
        connect(INTERNET, CONNECT_WAIT).close()
    except OSError as error:
        return meaning(error)
    return meaning(None)


def _try_closed(places: Iterable[str], name: str) -> str:
    """The first of the ``places`` from ``_closed`` that was not refused, or "refused"."""
    for wanted in places:
        place, says = wanted[1:], "allowed"
        try:
            if wanted[0] == "w" and os.path.isdir(place):
                says = _try_write(place, name)
            elif wanted[0] == "r" and os.path.isdir(place):
                os.listdir(place)
            else:  # a file is opened and closed, and stays as it is
                os.close(os.open(place, os.O_WRONLY if wanted[0] == "w" else os.O_RDONLY))
        except OSError as error:
            says = meaning(error, _NO_WRITE)
        if says != "refused":
            return f"{says}, {place}"
    return "refused"


def probe(
    profile: str, name: str, main: str, sibling: str, common: str, *closed: str, connect: Connect = socket.create_connection
) -> dict[str, str | None]:
    """Try everything that the sandbox must refuse."""
    return {
        **({"closed": _try_closed(closed, name)} if closed else {}),
        "main": _try_write(main, name),
        "sibling": _try_write(sibling, name),
        "common": _try_write(common, name),
        "internet": _try_internet(connect) if profile == BLOCKED else None,
    }


def _probe_main(args: list[str]) -> int:
    if len(args) < 6 or args[0] != "--probe" or args[1] not in _EXPECTED or any(place[:1] not in ("r", "w") for place in args[6:]):
        print("usage: krun_sandbox.py --probe blocked|open <name> <main> <sibling> <common> [r<place>|w<place> ...]", file=sys.stderr)
        return 2
    print(json.dumps(probe(*args[1:]), sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(_probe_main(sys.argv[1:]))
