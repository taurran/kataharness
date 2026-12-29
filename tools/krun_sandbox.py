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
import socket
import stat
import sys
import tempfile
import time
from collections.abc import Callable, Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING

if __name__ == "__main__":  # the proof starts this file with -I, which leaves its own folder out
    sys.path.append(os.path.dirname(os.path.realpath(__file__)))
    tempfile.tempdir = os.sep  # krun_env asks for the temporary folder, and a read-only sandbox has none

from krun_env import (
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
    """The sandbox of the session: its mode, whether it allows connections, and its own rules for files (``SessionInfo.files``).

    Rules for something in ``project``, the session's folder, count for the worktree of a check too. ``other_rules`` says that
    there is a rule which Kata cannot pass on, and ``left_out`` names opened folders that Codex cannot be told here.
    """

    mode: str = WRITE
    network: bool = False
    files: tuple[tuple[str, str], ...] = ()
    project: str | None = None
    other_rules: bool = False
    left_out: tuple[str, ...] = ()

    @property
    def name(self) -> str:
        return f"{self.mode}+network" if self.network and self.mode != FULL_ACCESS else self.mode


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
    mode, network = info.sandbox_mode, info.network
    if mode == codex_session.UNKNOWN:
        kept = run.record.get("approval") or {}
        mode, network = kept.get("sandboxMode"), kept.get("network")
    # Codex writes "external-sandbox" when it leaves the sandbox to its environment, and also for rules of its own that open the whole disk.
    if mode == FULL_ACCESS or (mode == "external-sandbox" and (":root", "write") not in info.files):
        return Setting(FULL_ACCESS, True)
    closed, files, left_out = (_main(run), Path(run.common)), [], []
    for place, access in info.files:
        if access == "write" and place != ":root":
            if not os.path.isdir(place) or any(lies_in(place, [other]) or lies_in(other, [place]) for other in closed):
                continue  # checks work in a worktree, and the project's own checkout is not theirs
            if set(place) & set("*?["):  # Codex would read a pattern, and it takes patterns only to deny
                left_out.append(place)
                continue
        files.append((place, access))
    return Setting(READ_ONLY if mode == READ_ONLY else WRITE, network == "allowed", tuple(files), info.project, info.other_rules, tuple(left_out))


# --------------------------------------------------------------------------- #
# The command (L22)
# --------------------------------------------------------------------------- #


def sandbox_command(program: str, root: Path, setting: Setting, argv: Iterable[str], token: Callable[[int], str]) -> list[str]:
    """``codex sandbox`` around ``argv``. The permission profile is always named (P57).

    Codex's own profiles start with ":" and cannot be redefined (P58). One with connections or rules for files gets a
    new random name each time, because a project's own Codex settings can widen a name that they know (P65, P66).
    """
    command = [program, "sandbox", "-C", str(root), "-P"]
    base = ":workspace" if setting.mode == WRITE else f":{setting.mode}"
    if setting.mode == FULL_ACCESS or not (setting.network or setting.files):
        return [*command, base, "--", *argv]
    name = "k" + token(16)
    command += [name, "-c", f'permissions.{name}.extends="{base}"']
    if setting.network:
        command += ["-c", f"permissions.{name}.network.enabled=true"]
    if setting.files:
        rules = dict(setting.files)
        for place, access in setting.files:
            if setting.project and not place.startswith(":") and Path(place).is_relative_to(setting.project):
                rules[str(root / Path(place).relative_to(setting.project))] = access
        table = ", ".join(f'{json.dumps(place, ensure_ascii=False)}="{access}"' for place, access in rules.items())
        command += ["-c", f"permissions.{name}.filesystem={{{table}}}"]
    return [*command, "--", *argv]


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
    return deps.run(sandbox_command(program, folder, setting, command, deps.token), cwd=folder, env=env, timeout=timeout)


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
    exposed = _in_temporary(run, folder, deps) if setting.mode != FULL_ACCESS else ""
    now = {"profile": setting.name, "files": [list(rule) for rule in setting.files], "otherRules": setting.other_rules, "temporary": bool(exposed),
           "codexVersion": _version(run, program, deps), "codexFilesDigest": digest}
    known = run.record.get("sandbox") or {}
    if not complete or not known.get("holds") or any(known.get(key) != now[key] for key in now):
        if setting.mode == FULL_ACCESS:
            proof = _starts(run, folder, program, setting, deps)
        else:
            proof = prove(run, folder, setting, deps=deps)
        also = [exposed] if exposed else []
        if setting.other_rules:
            also.append("the session has a rule for files that Kata does not know and cannot pass on")
        proof = Proof(proof.ok and not also, (*also, *proof.reasons), proof.started)
        if not proof.started:
            raise Refusal("sandbox-unusable", f"Codex cannot use its sandbox here, so nothing can run in it: {'; '.join(proof.reasons)}", proof.reasons)
        before, known = known, {**now, "holds": proof.ok, "reasons": list(proof.reasons)}
        if known != before:
            run.record["sandbox"] = known
            run.save()
    if setting.left_out and notes is not None:
        notes.append(f"Checks and hooks cannot write in {', '.join(setting.left_out)}, although the session can: Codex takes the name for a pattern.")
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
    return (f"The sandbox of this Codex session does less than its setting ({setting.name}) says: {'; '.join(reasons)}. Checks and hooks run in it "
            "all the same, as the session's own commands do. To stop instead, set preflight.sandbox_required in kata.config.")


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
    probe = [
        sys.executable, "-I", "-B", os.path.realpath(__file__), "--probe", profile, name, str(main), str(sibling), str(common),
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
            (folder.parent, name),
        ):
            with suppress(FileNotFoundError):
                remove_in(place, rel)
    proof = read_probe(profile, done)
    if deps.os_name == "nt" and any(reason.startswith(_TESTS["internet"]) and reason.endswith(": allowed") for reason in proof.reasons):
        proof = Proof(False, (*proof.reasons, _STRONGER))
    return proof


def read_probe(profile: str, done: Completed) -> Proof:
    """Judge one finished probe. Only the exact expected report is a proof."""
    if done.timed_out or done.exit != 0:
        return Proof(False, (_ended(done),), started=False)
    try:
        report = json.loads(done.out)
    except ValueError:
        report = None
    expected = _EXPECTED[profile]
    if not isinstance(report, dict) or report.keys() != expected.keys():
        return Proof(False, ("the test of the sandbox printed no readable result",), started=False)
    reasons = tuple(
        f"{_TESTS[key]} was not {wanted or 'left out'}: {report[key]}"
        for key, wanted in expected.items() if report[key] != wanted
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


def probe(profile: str, name: str, main: str, sibling: str, common: str, *, connect: Connect = socket.create_connection) -> dict[str, str | None]:
    """Try everything that the sandbox must refuse."""
    return {
        "main": _try_write(main, name),
        "sibling": _try_write(sibling, name),
        "common": _try_write(common, name),
        "internet": _try_internet(connect) if profile == BLOCKED else None,
    }


def _probe_main(args: list[str]) -> int:
    if len(args) != 6 or args[0] != "--probe" or args[1] not in _EXPECTED:
        print("usage: krun_sandbox.py --probe blocked|open <name> <main> <sibling> <common>", file=sys.stderr)
        return 2
    print(json.dumps(probe(*args[1:]), sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(_probe_main(sys.argv[1:]))
