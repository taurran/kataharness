"""krun_env.py - processes, environments, programs and paths for the ``krun`` command.

Everything ``krun`` starts, and every file it touches in a project, goes through this module or
through ``krun_git``. It imports no other ``krun`` module. The threat it answers is a worker that can
write anywhere in the repository except Git's own folders (DESIGN section 9), so nothing in a project
is trusted: not a program, not a link, not a name.

Contract: DESIGN L12, L19, L20, L22, L23, L28, L29, L31, L33 and the table of L38.
"""
from __future__ import annotations

import ctypes
import errno
import hashlib
import os
import queue
import re
import secrets
import shlex
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, MutableMapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath

from fs_atomic import patiently

# --------------------------------------------------------------------------- #
# Results and refusals
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Completed:
    """One finished process. ``exit`` is never 0 when ``timed_out`` is true."""

    argv: tuple[str, ...]
    exit: int
    out: str
    err: str
    timed_out: bool = False


@dataclass(frozen=True)
class Problem:
    """One thing that is wrong, reported by name. Never holds file contents."""

    code: str
    message: str
    items: tuple[str, ...] = ()


class Refusal(Exception):
    """A rule forbids this. Leaves with exit 2, or 4 when Git cannot be written."""

    def __init__(self, code: str, message: str, items: Iterable[str] = (), *, exit: int = 2) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.items = tuple(items)
        self.exit = exit


class Question(Exception):
    """Only the operator can decide this. Leaves with exit 3."""

    exit = 3

    def __init__(
        self, code: str, text: str, options: Iterable[str] = (), items: Iterable[str] = ()
    ) -> None:
        super().__init__(text)
        self.code = code
        self.text = text
        self.options = tuple(options)
        self.items = tuple(items)


@dataclass(frozen=True)
class OpResult:
    """What an operation returns. ``exit`` is 0, 1 or 5."""

    data: dict
    exit: int = 0
    notes: tuple[str, ...] = ()


# --------------------------------------------------------------------------- #
# Starting and stopping processes (L33, L38)
# --------------------------------------------------------------------------- #

#: Seconds that a process group gets after SIGTERM, before SIGKILL (L38).
STOP_WAIT = 5.0

#: ``Completed.exit`` of a process that ended with 0 although it ran out of time.
TIMEOUT_EXIT = 124


def group_kwargs(os_name: str) -> dict:
    """The ``Popen`` arguments that start a process in its own group."""
    if os_name == "nt":
        return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)}
    return {"start_new_session": True}


def _taskkill() -> str:
    """The system's own ``taskkill``, never one from ``PATH`` or named by a variable."""
    folder = r"C:\Windows\System32"
    windll = getattr(ctypes, "windll", None)
    if windll is not None:
        buffer = ctypes.create_unicode_buffer(260)
        if windll.kernel32.GetSystemDirectoryW(buffer, 260):
            folder = buffer.value
    return folder + r"\taskkill.exe"


def _signal_group(group: int, number: int) -> bool:
    """Signal a process group. False when it no longer exists."""
    try:
        os.killpg(group, number)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass  # macOS answers this while the group holds only ended, not yet collected processes
    return True


def stop_group(proc: subprocess.Popen, os_name: str) -> None:
    """Stop a process started with ``group_kwargs`` and everything in its group.

    A group that is already empty is not an error, so this also works after the first process ended.
    """
    if os_name == "nt":
        try:
            subprocess.run(
                [_taskkill(), "/T", "/F", "/PID", str(proc.pid)],
                stdin=subprocess.DEVNULL, capture_output=True, timeout=STOP_WAIT * 2, check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            proc.kill()
        return
    for number in (signal.SIGTERM, signal.SIGKILL):
        if not _signal_group(proc.pid, number):
            return
        deadline = time.monotonic() + STOP_WAIT
        while time.monotonic() < deadline:
            proc.poll()  # collects the first process; until then its group exists
            if not _signal_group(proc.pid, 0):
                return
            time.sleep(0.02)


def run(
    argv: Iterable[str | os.PathLike[str]],
    *,
    cwd: str | os.PathLike[str],
    env: Mapping[str, str],
    timeout: float,
    stdin: str | bytes | None = None,
) -> Completed:
    """Run a program without a shell, in its own process group, and wait for it.

    Standard input is closed unless ``stdin`` is given. Output is UTF-8; other bytes survive a round
    trip through ``surrogateescape``. On timeout the whole group is stopped.
    """
    command = tuple(os.fspath(part) for part in argv)
    data = stdin.encode("utf-8", "surrogateescape") if isinstance(stdin, str) else stdin
    try:
        proc = subprocess.Popen(
            command, cwd=cwd, env=dict(env),
            stdin=subprocess.DEVNULL if data is None else subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, **group_kwargs(os.name),
        )
    except (OSError, ValueError) as error:  # ValueError: a NUL character in an argument
        why = getattr(error, "strerror", None) or error
        raise Refusal("cannot-start", f"{command[0]} could not be started: {why}", (command[0],)) from error
    timed_out = False
    try:
        out, err, timed_out = _wait(proc, data, timeout)
    except BaseException:
        stop_group(proc, os.name)
        raise
    code = proc.returncode
    if timed_out:
        code = code or TIMEOUT_EXIT
    return Completed(command, code, _text(out), _text(err), timed_out)


def converse(argv: Iterable[str | os.PathLike[str]], first: bytes, reply: Callable[[bytes], bytes | None], *, cwd: str | os.PathLike[str],
             env: Mapping[str, str], timeout: float, os_name: str) -> None:
    """Start a program that answers line by line, and stop it with its group at the end.

    ``first`` is sent at once. ``reply`` gets each line of its output and returns what to send, or None when it has heard enough. The input stays
    open until then, because some programs leave without an answer when it closes. It never takes much longer than ``timeout``.
    """
    proc = subprocess.Popen([os.fspath(part) for part in argv], cwd=cwd, env=dict(env), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, **group_kwargs(os_name))
    lines: queue.SimpleQueue[bytes] = queue.SimpleQueue()

    def read() -> None:
        with suppress(OSError, ValueError):
            for line in proc.stdout:
                lines.put(line)
        lines.put(b"")

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    deadline = time.monotonic() + timeout
    try:
        _send(proc, first)
        while line := lines.get(timeout=max(0.0, deadline - time.monotonic())):
            answer = reply(line)
            if answer is None:
                return
            _send(proc, answer)
    except queue.Empty:
        return
    finally:
        stop_group(proc, os_name)
        with suppress(OSError):
            proc.stdin.close()
        proc.wait()
        reader.join(STOP_WAIT)
        if not reader.is_alive():  # a program that left the group may still hold the pipe, and closing would wait for it
            proc.stdout.close()


def _send(proc: subprocess.Popen, data: bytes) -> None:
    proc.stdin.write(data)
    proc.stdin.flush()


def _wait(proc: subprocess.Popen, data: bytes | None, timeout: float) -> tuple[bytes, bytes, bool]:
    """The output, and whether the time was up. A program that the ended command left behind is stopped when it holds the output open."""
    deadline, ended = time.monotonic() + timeout, None
    while True:
        now = time.monotonic()
        try:
            return *proc.communicate(data, timeout=max(0.0, min(deadline - now, 1.0))), False
        except subprocess.TimeoutExpired:
            data = None  # it is on its way already
        now = time.monotonic()
        if proc.poll() is not None:
            ended = ended or now
        late = ended is None and now >= deadline
        if late or (ended is not None and now - ended >= STOP_WAIT):
            stop_group(proc, os.name)
            return *_last_output(proc, os.name), late


def _last_output(proc: subprocess.Popen, os_name: str) -> tuple[bytes, bytes]:
    """What a stopped process had written. A program that left the group may still hold the pipes.

    On Windows a thread reads each pipe, and closing one waits for that read without end. There they stay open (AM-97).
    """
    try:
        return proc.communicate(timeout=STOP_WAIT)
    except subprocess.TimeoutExpired as late:
        for pipe in (proc.stdin, proc.stdout, proc.stderr):
            if pipe is not None and os_name != "nt":
                pipe.close()
        return late.output or b"", late.stderr or b""


def _text(data: bytes) -> str:
    return data.decode("utf-8", "surrogateescape")


# --------------------------------------------------------------------------- #
# Everything an operation takes from outside
# --------------------------------------------------------------------------- #

FAULT_POINTS = (
    "run-folder-made", "start-result-saved", "item-planned", "item-created", "check-recorded",
    "commit-made", "merge-started", "merge-made", "remove-started", "record-saved",
)


def _token(length: int) -> str:
    return secrets.token_hex((length + 1) // 2)[:length]


def _temp_dirs() -> tuple[Path, ...]:
    """Every temporary folder a sandboxed worker can write in, with links resolved."""
    names = ["/tmp", os.environ.get("TMPDIR"), tempfile.gettempdir()]
    if sys.platform == "darwin":
        try:
            names.append(os.confstr(65537))  # the user's own folder, also when TMPDIR names another
        except (OSError, ValueError):
            pass
    return tuple(sorted({Path(os.path.realpath(name)) for name in names if name}))


def _install_root() -> Path:
    """The folder above the running set's ``sets/``; the default place when this is a checkout."""
    sets = Path(__file__).resolve().parents[2]
    return sets.parent if sets.name == "sets" else Path.home() / ".kata-install"


@dataclass(frozen=True)
class Deps:
    """The runner, clock, tokens and places an operation uses. Tests replace them."""

    run: Callable[..., Completed] = run
    now: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))
    token: Callable[[int], str] = _token
    fault: Callable[[str], None] = field(default=lambda point: None)
    temp_dirs: tuple[Path, ...] = field(default_factory=_temp_dirs)
    environ: Mapping[str, str] = field(default_factory=lambda: os.environ)
    os_name: str = os.name
    home: Path = field(default_factory=Path.home)
    install_root: Path = field(default_factory=_install_root)
    sleep: Callable[[float], None] = time.sleep


DEFAULT_DEPS = Deps()


# --------------------------------------------------------------------------- #
# Paths (L33)
# --------------------------------------------------------------------------- #


def _is_link(info: os.stat_result) -> bool:
    """A symbolic link, or on Windows any reparse point (junctions included)."""
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & reparse)


def _parts(rel: str | os.PathLike[str], os_name: str = os.name) -> tuple[str, ...]:
    """The components of a relative name. Refuses an absolute name, ``..`` and Windows' special names."""
    text = os.fspath(rel)
    windows = os_name == "nt"
    pure: PurePath = PureWindowsPath(text) if windows else PurePosixPath(text)
    bad = not text or "\0" in text or pure.anchor or ".." in pure.parts
    if windows:  # "a:stream" names another stream, and "a." or "a " is the same file as "a"
        bad = bad or any(":" in part or part != part.rstrip(". ") for part in pure.parts)
    if bad:
        raise Refusal("bad-path", f"{text!r} is not a plain relative path", (text,))
    return pure.parts


class Places:
    """Folders with their links resolved once, for many questions to ``lies_in``. A repository can have hundreds of worktrees."""

    def __init__(self, folders: Iterable[str | os.PathLike[str]]) -> None:
        self.names = {os.path.realpath(folder) for folder in folders}
        self.identities = {_identity(real) for real in self.names} - {None}


def lies_in(path: str | os.PathLike[str], folders: Iterable[str | os.PathLike[str]] | Places) -> bool:
    """True when ``path``, with links resolved, is one of ``folders`` or below one.

    Folders are also compared by identity, because a file system may accept another spelling of the
    same name (letter case, Unicode form).
    """
    places = folders if isinstance(folders, Places) else Places(folders)
    real_path = Path(os.path.realpath(path))
    return any(str(level) in places.names or _identity(level) in places.identities for level in (real_path, *real_path.parents))


def _identity(path: str | os.PathLike[str]) -> tuple[int, int] | None:
    try:
        info = os.stat(path)
    except (OSError, ValueError):
        return None
    return (info.st_dev, info.st_ino)


def contained(
    root: str | os.PathLike[str],
    rel: str | os.PathLike[str],
    links: Mapping[str, str] | Iterable[tuple[str, str]] = (),
) -> Path:
    """``root / rel``, refused when it is not a plain relative path or a link on the way leads out of ``root``.

    ``links`` is the recorded map of package links, relative link to target. Such a link may lead out,
    but only to its recorded target. The file itself need not exist.
    """
    recorded = dict(links)
    parts = _parts(rel)
    result = Path(root).joinpath(*parts)
    current = Path(root)
    for count, part in enumerate(parts, start=1):
        current = current / part
        try:
            info = os.lstat(current)
        except (FileNotFoundError, NotADirectoryError):
            break
        if not _is_link(info):
            continue
        name = "/".join(parts[:count])
        target = os.path.realpath(current)
        if name in recorded:
            if target != os.path.realpath(recorded[name]):
                raise Refusal("link-changed", f"{name} no longer leads to its recorded package", (name,))
            if parts[count:]:
                contained(target, "/".join(parts[count:]))
            break
        if not lies_in(target, [root]):
            raise Refusal("link-leads-out", f"{name} is a link that leads out of {root}", (name,))
    return result


# --------------------------------------------------------------------------- #
# File access that follows no link at any level (L33)
# --------------------------------------------------------------------------- #

#: POSIX opens each folder relative to the one above it. Windows cannot, so it checks each level first.
_BY_FOLDER = hasattr(os, "O_NOFOLLOW") and {os.open, os.stat, os.mkdir, os.unlink, os.rmdir} <= os.supports_dir_fd
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_FILE = _NOFOLLOW | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
#: O_PATH (Linux) and O_SEARCH (macOS) need no right to list a folder, only to pass through it.
_FOLDER = (
    _NOFOLLOW | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_DIRECTORY", 0)
    | getattr(os, "O_PATH", getattr(os, "O_SEARCH", 0))
)


def _refuse_level(info: os.stat_result, shown: str) -> None:
    """Refuse when a level of a path is a link or is not a folder."""
    if _is_link(info):
        raise Refusal("link-in-path", f"{shown} is a link; Kata's own file access follows none", (shown,))
    if not stat.S_ISDIR(info.st_mode):
        raise Refusal("not-a-folder", f"{shown} is not a folder", (shown,))


@contextmanager
def _parent(root: str | os.PathLike[str], rel: str | os.PathLike[str], *, create: bool = False) -> Iterator[tuple[str, dict]]:
    """Open the folder that holds ``rel``. Yields the last name and the ``dir_fd`` argument to use with it.

    Every level counts, also those of ``root``: a worker can replace ``<main>/.kata``, which lies above
    its worktree. So ``root`` must be a path with its links already resolved.
    """
    parts = _parts(rel)
    if not parts:
        raise Refusal("bad-path", f"{os.fspath(rel)!r} names no file", (os.fspath(rel),))
    base = Path(os.path.abspath(root))
    levels = [(name, False) for name in base.parts[1:]] + [(name, create) for name in parts[:-1]]
    here = Path(base.anchor)
    folder = os.open(here, _FOLDER) if _BY_FOLDER else None
    try:
        for name, make in levels:
            here = here / name
            place, at = (name, {"dir_fd": folder}) if _BY_FOLDER else (str(here), {})
            if make:
                try:
                    os.mkdir(place, **at)
                except FileExistsError:
                    pass
            _refuse_level(os.stat(place, follow_symlinks=False, **at), str(here))
            if _BY_FOLDER:
                try:
                    below = os.open(name, _FOLDER, dir_fd=folder)
                except OSError as error:
                    if error.errno in (errno.ELOOP, errno.ENOTDIR):  # swapped since the look above
                        raise Refusal("link-in-path", f"{here} was replaced by a link", (str(here),)) from error
                    raise
                os.close(folder)
                folder = below
        if _BY_FOLDER:
            yield parts[-1], {"dir_fd": folder}
        else:
            yield str(here / parts[-1]), {}
    finally:
        if folder is not None:
            os.close(folder)


def _look(place: str, at: dict, shown: str) -> os.stat_result | None:
    """The file's own entry, or None when there is none. Refuses a link and anything but a plain file."""
    try:
        info = os.stat(place, follow_symlinks=False, **at)
    except FileNotFoundError:
        return None
    if _is_link(info):
        raise Refusal("link-in-path", f"{shown} is a link; Kata's own file access follows none", (shown,))
    if not stat.S_ISREG(info.st_mode):
        raise Refusal("not-a-file", f"{shown} is not a plain file", (shown,))
    return info


def read_in(root: str | os.PathLike[str], rel: str | os.PathLike[str]) -> bytes:
    """Read a plain file below ``root``. A missing file raises ``FileNotFoundError``."""
    shown = os.fspath(rel)
    with _parent(root, rel) as (place, at):
        if _look(place, at, shown) is None:
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), shown)
        try:
            handle = os.open(place, os.O_RDONLY | _FILE, **at)
        except OSError as error:
            if error.errno == errno.ELOOP:
                raise Refusal("link-in-path", f"{shown} was replaced by a link", (shown,)) from error
            raise
        try:
            if not stat.S_ISREG(os.fstat(handle).st_mode):
                raise Refusal("not-a-file", f"{shown} is not a plain file", (shown,))
            with os.fdopen(handle, "rb", closefd=False) as file:
                return file.read()
        finally:
            os.close(handle)


def write_in(root: str | os.PathLike[str], rel: str | os.PathLike[str], data: bytes, *, new: bool = False) -> None:
    """Write a file below ``root``, making missing folders below it. ``new`` refuses an existing name.

    An existing file is replaced as a whole, never written into, so another name of the same file
    (a hard link) keeps its content. Its permissions stay.
    """
    shown = os.fspath(rel)
    with _parent(root, rel, create=True) as (place, at):
        info = None if new else _look(place, at, shown)
        made = place if new else os.path.join(os.path.dirname(place), f".kata-{_token(16)}.tmp")
        try:
            handle = os.open(made, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _FILE, 0o666, **at)
        except FileExistsError as error:
            raise Refusal("file-exists", f"{shown} already exists", (shown,)) from error
        try:
            with os.fdopen(handle, "wb") as file:
                file.write(data)
                if info is not None and hasattr(os, "fchmod"):
                    os.fchmod(file.fileno(), stat.S_IMODE(info.st_mode) & 0o777)
            if not new:
                ends = {"src_dir_fd": at["dir_fd"], "dst_dir_fd": at["dir_fd"]} if at else {}
                patiently(os.replace, made, place, **ends)
        except BaseException:
            os.unlink(made, **at)
            raise


def remove_in(root: str | os.PathLike[str], rel: str | os.PathLike[str]) -> None:
    """Remove a file, a link itself (never its target) or an empty folder below ``root``.

    A missing name raises ``FileNotFoundError``.
    """
    shown = os.fspath(rel)
    with _parent(root, rel) as (place, at):
        info = os.stat(place, follow_symlinks=False, **at)
        if _is_link(info) or not stat.S_ISDIR(info.st_mode):
            os.unlink(place, **at)
            return
        try:
            os.rmdir(place, **at)
        except OSError as error:
            if error.errno in (errno.ENOTEMPTY, errno.EEXIST):
                raise Refusal("folder-not-empty", f"{shown} is not empty", (shown,)) from error
            raise


# --------------------------------------------------------------------------- #
# Rebuildable folders (L20). The one copy of the list
# --------------------------------------------------------------------------- #

#: Rebuildable wherever they are. A folder that holds ``pyvenv.cfg`` counts too.
REBUILDABLE_DIRS = ("node_modules", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache")

#: Rebuildable only when Git ignores the folder, and in an owned set only when the plan declares it.
REBUILDABLE_IF_IGNORED = ("dist", "build", "coverage", ".next")


@dataclass(frozen=True)
class _Made:
    """What a build tool puts into its own folder. ``beside`` are its project files, one of which lies next to the folder.

    ``files`` and ``folders`` are the names that the tool gives to what lies directly in it. ``inside`` names a folder that shows the same for a
    folder with another name. Anything else was put there by somebody.
    """

    beside: tuple[str, ...]
    files: tuple[str, ...] = ()
    folders: tuple[str, ...] = ("*",)
    inside: str = ""


_NET = ("*.csproj", "*.fsproj", "*.vbproj")
_NET_FOLDERS = ("Debug", "Release", "x64", "x86", "ARM64")
_GRADLE = ("settings.gradle", "settings.gradle.kts", "build.gradle", "build.gradle.kts")
#: In these folders everything that the tool made is rebuildable when Git ignores the folder (bounded-disk B1). No plan has to declare it.
BUILD_FOLDERS = {
    "target": (
        _Made(("Cargo.toml",), ("CACHEDIR.TAG", ".rustc_info.json", ".rustdoc_fingerprint.json", ".future-incompat-report.json"), ("debug", "release", "doc", "tmp", "package"), ".fingerprint"),
        _Made(("pom.xml",), ("*.jar", "*.jar.original", "*.war"), (
            "classes", "test-classes", "generated-sources", "generated-test-sources", "maven-archiver", "maven-status", "surefire-reports", "failsafe-reports")),
    ),
    "build": (_Made(_GRADLE, folders=(
        "classes", "distributions", "docs", "generated", "install", "intermediates", "kotlin", "libs", "outputs", "reports", "resources", "scripts", "test-results", "tmp")),),
    ".gradle": (_Made(_GRADLE, ("*.lock", "*.probe")),),
    ".godot": (_Made(("project.godot",), (".gdignore", "*.cfg", "*.cache", "*.bin")),),
    "bin": (_Made(_NET, folders=_NET_FOLDERS),),
    "obj": (_Made(_NET, ("project.assets.json", "project.nuget.cache", "*.nuget.g.props", "*.nuget.g.targets", "*.nuget.dgspec.json"), _NET_FOLDERS),),
}
#: What the operating system puts into folders by itself.
_SYSTEM_FILES = (".DS_Store", "Thumbs.db", "desktop.ini")


def is_rebuildable(
    rel: str | os.PathLike[str],
    root: str | os.PathLike[str],
    *,
    ignored: Collection[str],
    declared: Iterable[str] | None = None,
    extra: Collection[str] = (),
    tree: Collection[str] = (),
) -> bool:
    """True when ``rel`` is, or lies in, a folder that can be made again.

    ``ignored`` holds the paths that Git lists as ignored, whole folders as one entry
    (``git ls-files --others --ignored --exclude-standard --directory``). ``declared`` is the task's
    ``build_outputs`` when ``rel`` lies in its owned set, otherwise None. ``extra`` holds the folder
    names of ``rebuildable`` in the run's copy of ``kata.config``. ``tree`` names files of the commit, for a checkout
    that has lost some. A link never counts as a folder.
    """
    if isinstance(ignored, str) or isinstance(extra, str) or isinstance(declared, str):
        raise TypeError("ignored, declared and extra are collections of names, not one name")
    parts = _parts(rel)
    hidden = {"/".join(_parts(name)) for name in ignored}
    outputs = None if declared is None else {"/".join(_parts(name)) for name in declared}
    folder = Path(root)
    for count, name in enumerate(parts, start=1):
        folder = folder / name
        try:
            info = os.lstat(folder)
        except OSError:
            return False
        if _is_link(info) or not stat.S_ISDIR(info.st_mode):
            return False
        if name in REBUILDABLE_DIRS or name in extra or os.path.isfile(folder / "pyvenv.cfg"):
            return True
        above = {"/".join(parts[:n]) for n in range(1, count + 1)}
        if above & hidden and (made := made_in(root, "/".join(parts[:count]), tree)) is not None:
            return parts[count] in made[0] if len(parts) > count else not made[1]
        if name in REBUILDABLE_IF_IGNORED:
            if above & hidden and (outputs is None or above & outputs):
                return True
    return False


def made_in(root: str | os.PathLike[str], rel: str, tree: Collection[str] = ()) -> tuple[list[str], list[str]] | None:
    """What lies directly in the output folder of a build tool: the names that the tool made, and the others. None for any other folder.

    The tool makes the first ones from the source alone, without a network (bounded-disk B1). The caller makes sure that Git ignores the folder.
    """
    folder, above = Path(root, rel), PurePosixPath(rel).parent.as_posix()
    for made in BUILD_FOLDERS.get(folder.name, ()):
        if _lies_beside(folder, "" if above == "." else above, made.beside, tree):
            with os.scandir(folder) as entries:
                known = {entry.name: _is_made(entry, made) for entry in entries}
            return sorted(name for name, is_made in known.items() if is_made), sorted(name for name, is_made in known.items() if not is_made)
    return None


def _is_made(entry: os.DirEntry, made: _Made) -> bool:
    if not entry.is_dir(follow_symlinks=False):
        return entry.is_file(follow_symlinks=False) and any(fnmatchcase(entry.name, name) for name in (*made.files, *_SYSTEM_FILES))
    if any(fnmatchcase(entry.name, name) for name in made.folders):
        return True
    # Cargo's folder for another profile, or for another platform with the profiles in it
    return bool(made.inside) and any(os.path.isdir(os.path.join(entry.path, *between, made.inside)) for between in ((), ("debug",), ("release",)))


def _lies_beside(folder: Path, above: str, patterns: tuple[str, ...], tree: Collection[str]) -> bool:
    """True when a file that fits one of ``patterns`` lies in the same folder as ``folder``, on the disk or in the commit."""
    with os.scandir(folder.parent) as entries:
        if any(fnmatchcase(entry.name, pattern) and entry.is_file(follow_symlinks=False) for entry in entries for pattern in patterns):
            return True
    start = f"{above}/" if above else ""
    return any(name.startswith(start) and "/" not in name[len(start):] and fnmatchcase(name[len(start):], pattern) for name in tree for pattern in patterns)


# --------------------------------------------------------------------------- #
# The project's folders, read without Git
# --------------------------------------------------------------------------- #


def common_dir(repo: str | os.PathLike[str]) -> Path:
    """``<common>``: the Git folder that all worktrees of ``repo`` share, with links resolved."""
    top = Path(repo)
    entry = top / ".git"
    try:
        if entry.is_file():
            text = entry.read_text(encoding="utf-8").strip()
            if not text.startswith("gitdir: "):
                raise ValueError(text)
            entry = top / text.removeprefix("gitdir: ")
        shared = entry / "commondir"
        if shared.is_file():
            entry = entry / shared.read_text(encoding="utf-8").strip()
    except (OSError, ValueError) as error:
        raise Refusal("not-a-repository", f"{top} has no readable .git", (str(top),)) from error
    common = Path(os.path.realpath(entry))
    if not (common / "HEAD").is_file() or not (common / "objects").is_dir():
        raise Refusal("not-a-repository", f"{top} is not the top folder of a Git repository", (str(top),))
    return common


def worktree_entries(common: Path) -> dict[str, Path]:
    """Every entry of ``<common>/worktrees/`` by id, with the worktree path that its ``gitdir`` file names."""
    entries: dict[str, Path] = {}
    try:
        names = sorted(os.listdir(common / "worktrees"))
    except FileNotFoundError:
        return entries
    for name in names:
        folder = common / "worktrees" / name
        try:
            pointer = (folder / "gitdir").read_text(encoding="utf-8", errors="surrogateescape")
        except (FileNotFoundError, NotADirectoryError):
            continue
        entries[name] = Path(os.path.normpath(folder / pointer.removesuffix("\n"))).parent
    return entries


def project_folders(repo: str | os.PathLike[str], record: Mapping | None = None) -> tuple[Path, ...]:
    """``<main>``, ``<common>`` and every worktree of the project, from Git's folder and the run record."""
    common = common_dir(repo)
    folders = [Path(repo), common, *worktree_entries(common).values()]
    if common.name == ".git":  # the main checkout, also when ``repo`` is a linked worktree
        folders.append(common.parent)
    if record:
        folders.append((record.get("integration") or {}).get("path"))
        for task in (record.get("tasks") or {}).values():
            folders.extend(attempt.get("path") for attempt in task.get("attempts") or ())
    return tuple(dict.fromkeys(Path(folder) for folder in folders if folder))


def repo_key(repo: str | os.PathLike[str]) -> str:
    """The first 16 hex characters of the SHA-256 of the ``<common>`` path (L28)."""
    return hashlib.sha256(os.fsencode(common_dir(repo))).hexdigest()[:16]


_RUN_ID = re.compile(r"[a-z0-9][a-z0-9-]{2,60}")


def outside_folder(repo: str | os.PathLike[str], run_id: str, kind: str, deps: Deps) -> Path:
    """``<install-root>/<kind>/<repo-key>/<run-id>``, with links resolved. The folder is not made.

    Refused inside this project or a temporary folder, because a worker can write there (L28, L19).
    """
    if kind not in ("packages", "checks"):
        raise ValueError(f"unknown kind of folder: {kind!r}")
    if not _RUN_ID.fullmatch(run_id):
        raise Refusal("bad-run-id", f"{run_id!r} is not a run id", (run_id,))
    folder = Path(os.path.realpath(Path(deps.install_root) / kind / repo_key(repo) / run_id))
    for folders, what in ((project_folders(repo), "the project"), (deps.temp_dirs, "a temporary folder")):
        if lies_in(folder, folders):
            raise Refusal(
                "install-root-exposed",
                f"{folder} lies in {what}, where a worker can write. Install Kata with another --install-root.",
                (str(folder),),
            )
    return folder


# --------------------------------------------------------------------------- #
# Finding programs (L31)
# --------------------------------------------------------------------------- #


def program_path(record: Mapping, *, environ: Mapping[str, str] | None = None) -> str:
    """The search path for everything Kata starts itself.

    The recorded ``programDirs``, then the inherited ``PATH``, without relative entries and without any
    entry that leads into the project. The operator named the first ones, so they win (AM-91).
    """
    inherited = (os.environ if environ is None else environ).get("PATH", "")
    folders = Places(project_folders(record["main"]["path"], record))
    entries = [*(record.get("programDirs") or ()), *inherited.split(os.pathsep)]
    kept = [entry for entry in dict.fromkeys(entries) if os.path.isabs(entry) and not lies_in(entry, folders)]
    if not kept:  # an empty PATH would mean the current folder
        raise Refusal("no-program-path", "PATH has no usable folder outside the project")
    return os.pathsep.join(kept)


def find_program(
    name: str, record: Mapping, *, environ: Mapping[str, str] | None = None, os_name: str = os.name
) -> str:
    """The absolute path of a program on ``program_path``. Refused when missing or inside the project."""
    if name in ("", ".", "..") or set(name) & set('/\\:'):
        raise ValueError(f"not a plain program name: {name!r}")
    environ = os.environ if environ is None else environ
    folders = Places(project_folders(record["main"]["path"], record))
    endings = [""]
    if os_name == "nt" and not PureWindowsPath(name).suffix:
        endings = [end for end in environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";") if end]
    for entry in program_path(record, environ=environ).split(os.pathsep):
        for ending in endings:
            program = os.path.join(entry, name + ending)
            if not os.path.isfile(program) or not os.access(program, os.X_OK):
                continue
            if lies_in(program, folders):
                raise Refusal("program-in-project", f"{name} at {program} leads into the project", (name,))
            return program
    raise Refusal("program-missing", f"{name} was not found outside the project", (name,))


# --------------------------------------------------------------------------- #
# Environments (L12, L23)
# --------------------------------------------------------------------------- #

#: Each environment that ``own_environment`` changed, with what it held before.
_changed: list[tuple[Mapping[str, str], dict[str, str]]] = []


def safe_git_options(common: Path) -> tuple[tuple[str, str], ...]:
    """The settings every Git call gets (L12). They turn off hooks, file monitors and surprises in output."""
    hooks = common / "kata" / "empty-hooks"
    if os.path.lexists(hooks) and (hooks.is_symlink() or not hooks.is_dir() or os.listdir(hooks)):
        raise Refusal("hooks-not-empty", f"{hooks} must be an empty folder", (str(hooks),))
    return (
        ("core.hooksPath", str(hooks)),
        ("core.quotepath", "off"),
        ("color.ui", "false"),
        ("log.follow", "false"),
        ("log.showSignature", "false"),
        ("status.showUntrackedFiles", "all"),
        ("core.fsmonitor", "false"),
        ("core.longpaths", "true"),  # only Windows looks at it
    )


def _without_git(environ: Mapping[str, str]) -> dict[str, str]:
    return {name: value for name, value in environ.items() if not name.startswith("GIT_")}


@contextmanager
def own_environment(
    repo: str | os.PathLike[str],
    record: Mapping | None = None,
    *,
    environ: MutableMapping[str, str] = os.environ,
    temp_dirs: Iterable[str | os.PathLike[str]] = (),
) -> Iterator[None]:
    """Make this process's environment safe for imported helpers that start Git themselves (L12).

    Inside, ``PATH`` is the one of L31 and the only ``GIT_*`` variables are Kata's own options. Entries of
    ``PATH`` in ``temp_dirs`` are left out too, because a sandboxed worker can write there. The environment
    is exactly the old one afterwards.
    """
    known = {**(record or {}), "main": {**((record or {}).get("main") or {}), "path": str(repo)}}
    temporary = tuple(temp_dirs)
    entries = program_path(known, environ=environ).split(os.pathsep)
    path = os.pathsep.join(entry for entry in entries if not lies_in(entry, temporary))
    if not path:
        raise Refusal("no-program-path", "PATH has no usable folder outside the project and the temporary folders")
    options = safe_git_options(common_dir(repo))
    before = dict(environ)
    _changed.append((environ, before))
    try:
        for name in before:
            if name.startswith("GIT_"):
                del environ[name]
        environ["PATH"] = path
        environ["GIT_CONFIG_COUNT"] = str(len(options))
        for number, (name, value) in enumerate(options):
            environ[f"GIT_CONFIG_KEY_{number}"] = name
            environ[f"GIT_CONFIG_VALUE_{number}"] = value
        yield
    finally:
        _changed.pop()
        for name in [name for name in environ if name not in before]:
            del environ[name]
        for name, value in before.items():
            if environ.get(name) != value:
                environ[name] = value


#: What decides about the name and the signature of a commit.
_IDENTITY = re.compile(r"GIT_(?:(?:AUTHOR|COMMITTER)_(?:NAME|EMAIL)|CONFIG(?:_.*)?)")


def operator_identity(environ: Mapping[str, str] = os.environ) -> dict[str, str]:
    """The ``GIT_*`` variables of the operator that decide about the name and signature of a commit. Kata's own calls do not see them."""
    found = next((before for changed, before in _changed if changed is environ), environ)
    return {name: value for name, value in found.items() if _IDENTITY.fullmatch(name)}


def operator_environ(environ: Mapping[str, str] = os.environ) -> dict[str, str]:
    """The operator's environment as it was before ``own_environment``, without any ``GIT_*``.

    Checks and hooks start from this. It is a copy.
    """
    for changed, before in _changed:  # the first entry is the outermost
        if changed is environ:
            return _without_git(before)
    return _without_git(environ)


def command_length(argv: Iterable[str]) -> int:
    """How long ``argv`` is as the one line that Windows starts a program with."""
    return len(subprocess.list2cmdline(argv))


#: What ``check_env`` sets itself. Its result holds ``KATA_COPY_ROOT``; the environment of a hook does not.
CHECK_SETS = ("UV_CACHE_DIR", "UV_NO_SYNC", "UV_OFFLINE", "PYTHONDONTWRITEBYTECODE", "KATA_COPY_ROOT", "KATA_PACKAGE_SOURCE", "UV_PROJECT_ENVIRONMENT",
              "KATA_CHECK_PYTHON", "PYTHONPATH")

_CHECK_REMOVES = ("PYTEST_ADDOPTS", "VIRTUAL_ENV", "PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP")


def check_env(
    record: Mapping,
    root: str | os.PathLike[str],
    runner: Mapping | None,
    *,
    environ: Mapping[str, str] = os.environ,
) -> dict[str, str]:
    """The environment of a check that runs in ``root`` (L23).

    ``runner`` is one entry of ``testRunners``, or None for a plain command. The project's own ``PATH``
    stays, behind the programs of the environment (AM-86). ``UV_PROJECT_ENVIRONMENT`` and ``KATA_CHECK_PYTHON`` are left out only when the project has
    no ``pyproject.toml`` and no approved environment.
    """
    runner = runner or {}
    main = Path(record["main"]["path"])
    packages = record.get("packages") or {}
    kata = Path(root) / ".kata"
    env = {
        name: value for name, value in operator_environ(environ).items()
        if name not in _CHECK_REMOVES and not name.startswith("UV_")
    }
    env.update(
        UV_CACHE_DIR=str(kata / "uv-cache"),
        UV_NO_SYNC="1",
        UV_OFFLINE="1",
        PYTHONDONTWRITEBYTECODE="1",
        KATA_COPY_ROOT=str(kata / "copies"),
        KATA_PACKAGE_SOURCE=str(packages.get("set") or main),
    )
    environment = packages.get("python") or _project_environment(main, runner.get("cwd") or ".")
    if environment:
        env["UV_PROJECT_ENVIRONMENT"] = str(environment)
        python = Path(environment, *_ENVIRONMENT_PYTHON)
        env["KATA_CHECK_PYTHON"] = str(python)
        if python.is_file():  # as activating it would: `python` and `pytest` mean this environment in every session
            env["PATH"] = os.pathsep.join([str(python.parent), *filter(None, [env.get("PATH")])])
    folders = source_folders(root)
    if runner.get("kind") == "pytest":
        folders.append(str(Path(__file__).resolve().parent / "pytest_plugin"))
    if folders:
        env["PYTHONPATH"] = os.pathsep.join(folders)
    return env


_ENVIRONMENT_PYTHON = ("Scripts", "python.exe") if os.name == "nt" else ("bin", "python")


def _project_environment(main: Path, cwd: str) -> Path | None:
    """The ``.venv`` beside the ``pyproject.toml`` that a runner's folder uses in ``<main>`` (L29).

    The nearest one that has an environment. In a workspace that is the root's, not the member's.
    """
    folder = contained(main, cwd)
    found = []
    for level in (folder, *folder.parents):
        if (level / "pyproject.toml").is_file():
            found.append(level / ".venv")
        if level == main:
            break
    return next((place for place in found if place.is_dir()), found[0] if found else None)


def source_folders(root: str | os.PathLike[str]) -> list[str]:
    """The absolute source folders of a checkout, for ``PYTHONPATH`` (L29).

    Those the code map finds, then the folder of each ``pyproject.toml``, the outermost first. A folder inside
    a ``src`` folder is a namespace, not a source folder of its own: ``src/acme`` on the path would let
    ``acme.logging`` replace Python's ``logging``. A nested ``pyproject.toml`` starts a new project there. Git's
    and Kata's folders, environments and caches are not searched, and no link is followed.
    """
    from graph_gen import _discover_source_roots  # here, because it loads the parser

    top = Path(root)
    python_files: set[str] = set()
    projects: list[PurePosixPath] = []
    for folder, names, files in os.walk(top):
        names[:] = sorted(
            name for name in names
            if name not in (".git", ".kata", *REBUILDABLE_DIRS) and not os.path.isfile(os.path.join(folder, name, "pyvenv.cfg"))
        )
        rel = PurePosixPath(Path(folder).relative_to(top).as_posix())
        python_files.update((rel / name).as_posix() for name in files if name.endswith(".py"))
        if "pyproject.toml" in files:
            projects.append(rel)
    projects.sort(key=lambda rel: (len(rel.parts), rel.as_posix()))

    def is_namespace(rel: PurePosixPath) -> bool:
        for level in (rel, *rel.parents):
            if level in projects:
                return False
            if level.parent.name == "src":
                return True
        return False

    roots = [rel for rel in _discover_source_roots(python_files) if not is_namespace(PurePosixPath(rel))]
    found = [*roots, *(rel.as_posix() for rel in projects)]
    return [str(top / rel) for rel in dict.fromkeys(found)]


# --------------------------------------------------------------------------- #
# Commands inside the sandbox (L22)
# --------------------------------------------------------------------------- #

_IN_FOLDER = 'cd "$1" && shift && exec "$@"'
#: cmd.exe does not understand the quotes of an argument list, so the text goes to Python as one argument (AM-93).
_TEXT_WINDOWS = "import subprocess, sys; sys.exit(subprocess.call(sys.argv[1], shell=True))"
#: Without ``which``, Windows would look beside Kata's own Python first (AM-100).
_IN_FOLDER_WINDOWS = (
    "import shutil, subprocess, sys; folder, *argv = sys.argv[1:]; "
    "sys.exit(subprocess.call([shutil.which(argv[0]) or argv[0], *argv[1:]], cwd=folder))"
)


def as_text(args: Iterable[str], os_name: str = os.name) -> str:
    """Arguments as they are written in a command text for the system's shell. ``cmd.exe`` knows no single quotes (AM-93)."""
    return subprocess.list2cmdline(args) if os_name == "nt" else shlex.join(args)


def wrap(command: str | Iterable[str], cwd: str | None = None, os_name: str = os.name) -> list[str]:
    """The argument list for a command that will run *inside* the sandbox.

    A command written as text runs in the system's shell there. ``cwd`` is relative to the sandbox
    root and reaches the wrapper as data.
    """
    windows = os_name == "nt"
    if isinstance(command, str):
        argv = [sys.executable, "-I", "-c", _TEXT_WINDOWS, command] if windows else ["/bin/sh", "-c", command]
    else:
        argv = [os.fspath(part) for part in command]
    if cwd is None or os.fspath(cwd) in ("", "."):
        return argv
    folder = os.fspath(cwd)
    if windows:
        return [sys.executable, "-I", "-c", _IN_FOLDER_WINDOWS, folder, *argv]
    if not folder.startswith(("/", "./")):
        folder = f"./{folder}"  # so that "-P" is a folder and CDPATH is not searched
    return ["/bin/sh", "-c", _IN_FOLDER, "sh", folder, *argv]
