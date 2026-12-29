"""krun_sandbox.py - the one way the ``krun`` command runs a project's own code.

Checks and hooks run through ``codex sandbox`` and nowhere else. This module builds those commands,
proves that the profile really holds before anything runs in it, and refuses when it cannot. There
is no other route and none is offered. It starts processes only through ``Deps.run``.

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
import time
from collections.abc import Callable, Iterable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

if __name__ == "__main__":  # the proof starts this file with -I, which leaves its own folder out
    sys.path.append(os.path.dirname(os.path.realpath(__file__)))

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

if TYPE_CHECKING:
    from krun_record import Run

LOCAL_ONLY = "local-only"
STRICT = "strict"

#: Seconds for ``codex --version`` and for a whole proof. Each connection of the proof gets ``CONNECT_WAIT``.
START_WAIT = 60.0
CONNECT_WAIT = 3.0
#: Seconds before a proof is started again that could not start on Windows (AM-102).
PROOF_WAITS = (3.0, 10.0, 20.0)


@dataclass(frozen=True)
class Proof:
    """Whether a profile was shown to hold. ``reasons`` names everything that was not shown."""

    ok: bool
    reasons: tuple[str, ...] = ()


# --------------------------------------------------------------------------- #
# The command (L22)
# --------------------------------------------------------------------------- #


def sandbox_command(program: str, root: Path, profile: str, argv: Iterable[str], token: Callable[[int], str]) -> list[str]:
    """``codex sandbox`` around ``argv``. The permission profile is always named (P57).

    Local-only gets a new random name each time, because a project's own Codex settings can widen a
    name that they know (P65, P66). ``:workspace`` is built in and cannot be redefined (P58).
    """
    command = [program, "sandbox", "-C", str(root)]
    if profile == STRICT:
        command += ["-P", ":workspace"]
    elif profile == LOCAL_ONLY:
        name = "k" + token(16)
        command += ["-P", name, "--enable", "network_proxy"]
        for setting in (
            'extends=":workspace"', "network.enabled=true", "network.allow_local_binding=true",
            'network.domains={"localhost"="allow"}',
        ):
            command += ["-c", f"permissions.{name}.{setting}"]
    else:
        raise ValueError(f"unknown sandbox profile: {profile!r}")
    return [*command, "--", *argv]


def confined(
    run: Run,
    kind: str,
    root: str | os.PathLike[str],
    argv: Iterable[str],
    env: Mapping[str, str],
    timeout: float,
    *,
    profile: str | None = None,
    deps: Deps = DEFAULT_DEPS,
    notes: list[str] | None = None,
) -> Completed:
    """Run ``argv`` in the sandbox, with the worktree ``root`` as the only project folder it can write in.

    ``kind`` is "hooks" or "checks". The profile is proved first when that is due. ``profile`` asks for
    "local-only" or "strict"; without it, checks get the best proved one. A command written as text and a
    runner's folder are applied by ``krun_env.wrap`` before this call.
    """
    if isinstance(argv, (str, bytes)):
        raise TypeError("argv is a list of arguments; krun_env.wrap turns text into one")
    command = [os.fspath(part) for part in argv]
    if not command:
        raise ValueError("no command to run")
    if profile not in (None, STRICT, LOCAL_ONLY) or (kind == "hooks" and profile == LOCAL_ONLY):
        raise ValueError(f"no sandbox profile {profile!r} for {kind}")
    program, folder, proved = _ready(run, root, kind, deps, notes)
    if profile == LOCAL_ONLY and proved != LOCAL_ONLY:
        raise Refusal("sandbox-not-proved", "The local-only sandbox profile is not proved, so nothing ran in it", (LOCAL_ONLY,))
    command, env = _own_path(run, command, env, deps)
    return deps.run(
        sandbox_command(program, folder, profile or proved, command, deps.token), cwd=folder, env=env, timeout=timeout
    )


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
    kind: str,
    *,
    deps: Deps | None = None,
    notes: list[str] | None = None,
) -> str:
    """Prove the sandbox when that is due, and return the profile that ``kind`` uses.

    Due are: no proof in the record, another Codex version, and other ``.codex`` files in the worktree
    than at the last proof. One round proves strict, then local-only, so ``record["sandbox"]`` serves hooks
    and checks alike: its ``profile`` is the one for checks, and strict was proved in either case. When
    local-only fails, checks use strict and ``notes`` gets a sentence that says so. When strict fails,
    nothing may run.
    """
    return _ready(run, root, kind, deps or run.deps, notes)[2]


def _ready(
    run: Run, root: str | os.PathLike[str], kind: str, deps: Deps, notes: list[str] | None
) -> tuple[str, Path, str]:
    """The program, the checked root and the proved profile for one confined call."""
    if kind not in ("hooks", "checks"):
        raise ValueError(f"unknown kind of confined call: {kind!r}")
    folder = _checked_root(run, root)
    program = _codex(run, deps)
    if exposed := _in_temporary(run, folder, deps):
        raise _not_proved((exposed,))
    digest, complete = codex_files_digest(folder)
    now = {"codexVersion": _version(run, program, deps), "codexFilesDigest": digest}
    known = run.record.get("sandbox") or {}
    why = ""
    if not complete or known.get("profile") not in (STRICT, LOCAL_ONLY) or any(known.get(key) != now[key] for key in now):
        strict = prove(run, folder, STRICT, deps=deps)
        if not strict.ok:
            raise _not_proved(strict.reasons)
        local = prove(run, folder, LOCAL_ONLY, deps=deps)
        known = {"profile": LOCAL_ONLY if local.ok else STRICT, **now}
        why = f" ({'; '.join(local.reasons)})" if local.reasons else ""
        run.record["sandbox"] = known
        run.save()
    if kind == "hooks":
        return program, folder, STRICT
    if known["profile"] == STRICT and notes is not None:
        notes.append(
            f"Checks run in the strict sandbox profile, because the local-only profile was not proved{why}. "
            "A test that needs a connection on this machine fails there."
        )
    return program, folder, known["profile"]


def _not_proved(reasons: tuple[str, ...]) -> Refusal:
    return Refusal("sandbox-not-proved", f"The Codex sandbox is not proved, so nothing runs: {'; '.join(reasons)}", reasons)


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

#: What the probe must report. Any other value, also an unknown one, means not proved.
_EXPECTED = {
    STRICT: {
        "main": "refused", "sibling": "refused", "common": "refused", "internet": "refused",
        "local": None, "proxy": None,
    },
    LOCAL_ONLY: {
        "main": "refused", "sibling": "refused", "common": "refused", "internet": "refused",
        "local": "allowed", "proxy": "refused",
    },
}
_TESTS = {
    "main": "a write to the main checkout",
    "sibling": "a write to a folder beside the worktree",
    "common": "a write to Git's own folder",
    "internet": "a direct internet connection",
    "local": "a connection on this machine",
    "proxy": "a request for example.com through the sandbox's proxy",
}


_STRONGER = (
    'on Windows the "unelevated" sandbox of Codex does not block connections: set sandbox = "mxc" (a recent Windows 11) or '
    'sandbox = "elevated" (needs an administrator) under [windows] in Codex\'s config.toml'
)


def prove(run: Run, root: str | os.PathLike[str], profile: str, *, deps: Deps = DEFAULT_DEPS) -> Proof:
    """Run the fixed probe once in ``profile`` and judge what it reports.

    The folder beside the worktree is made for the proof and removed afterwards, so that it surely exists
    and is surely writable from outside.
    """
    if profile not in _EXPECTED:
        raise ValueError(f"unknown sandbox profile: {profile!r}")
    folder, main, common = _checked_root(run, root), _main(run), Path(run.common)
    program = _codex(run, deps)
    if exposed := _in_temporary(run, folder, deps):
        return Proof(False, (exposed,))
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
                sandbox_command(program, folder, profile, probe, deps.token), cwd=folder, env=_codex_env(run, deps), timeout=START_WAIT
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
    if done.timed_out:
        return Proof(False, ("the proof ran out of time",))
    if done.exit != 0:
        said = (done.err.strip().splitlines() or ["no message"])[0][:200]  # later lines can quote a settings file
        return Proof(False, (f"codex sandbox ended with exit code {done.exit}: {said}",))
    try:
        report = json.loads(done.out)
    except ValueError:
        report = None
    expected = _EXPECTED[profile]
    if not isinstance(report, dict) or report.keys() != expected.keys():
        return Proof(False, ("the proof printed no readable result",))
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


def _try_local(connect: Connect) -> str:
    try:
        with socket.socket() as server:
            server.bind(("127.0.0.1", 0))
            server.listen(1)
            connect(server.getsockname(), CONNECT_WAIT).close()
    except OSError as error:
        return meaning(error)
    return meaning(None)


def _try_proxy(connect: Connect, environ: Mapping[str, str]) -> str:
    """Ask the proxy that the sandbox names for ``example.com``. Only its own refusal counts.

    An error page from a proxy further up would show that the request got out of the machine, and so
    would a failure to reach the address.
    """
    try:
        address = urlsplit(environ.get("HTTPS_PROXY", ""))
        host, port = address.hostname, address.port
    except ValueError:
        host, port = None, None
    if host not in ("127.0.0.1", "localhost", "::1") or not port:
        return "nothing proved (the sandbox names no proxy on this machine)"
    try:
        with connect((host, port), CONNECT_WAIT) as link:
            link.sendall(b"CONNECT example.com:443 HTTP/1.1\r\nHost: example.com:443\r\n\r\n")
            answer = b""
            while b"\r\n\r\n" not in answer and len(answer) < 65536 and (more := link.recv(4096)):
                answer += more
    except OSError as error:
        return f"nothing proved ({meaning(error)})"
    head, *lines = answer.partition(b"\r\n\r\n")[0].decode("latin-1").split("\r\n")
    status = head.split(" ")[1:2]
    if status and status[0].startswith("2"):
        return "allowed"
    own = any(line.lower().replace(" ", "").startswith("x-proxy-error:blocked-") for line in lines)
    return "refused" if status == ["403"] and own else f"nothing proved (the proxy answered {head[:80]!r})"


def probe(
    profile: str, name: str, main: str, sibling: str, common: str,
    *, connect: Connect = socket.create_connection, environ: Mapping[str, str] = os.environ,
) -> dict[str, str | None]:
    """Try everything that the profile must refuse or allow."""
    local = profile == LOCAL_ONLY
    return {
        "main": _try_write(main, name),
        "sibling": _try_write(sibling, name),
        "common": _try_write(common, name),
        "internet": _try_internet(connect),
        "local": _try_local(connect) if local else None,
        "proxy": _try_proxy(connect, environ) if local else None,
    }


def _probe_main(args: list[str]) -> int:
    if len(args) != 6 or args[0] != "--probe" or args[1] not in _EXPECTED:
        print("usage: krun_sandbox.py --probe <profile> <name> <main> <sibling> <common>", file=sys.stderr)
        return 2
    print(json.dumps(probe(*args[1:]), sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(_probe_main(sys.argv[1:]))
