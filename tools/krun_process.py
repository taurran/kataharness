"""krun_process.py - which programs still use a worktree, asked before a stopped worker is replaced.

An interrupted worker's program goes on running (EVIDENCE P23). A wrong ``confirmed`` would put two writers on the
same files, so every doubt is ``unconfirmed``: a listing that fails, takes too long or is incomplete, a process of
this user that cannot be inspected, a launcher record that cannot be read. ``confirmed`` means that nothing was
found, not that nothing could exist.

macOS is asked through ``/bin/ps`` and ``/usr/sbin/lsof``, Linux through ``/proc``. Elsewhere the standard library
cannot read working folders and open files, so ``can_inspect()`` is false. This must run outside Codex's sandbox,
which refuses ``ps`` (P39).

Limits: programs of another user are matched by their command line only, because the system hides the rest. A
sandboxed worker cannot start one. A launcher record is matched by the clock, so a clock that is set anew in between
can hide it from that search, though not from the other two.

Contract: DESIGN L36.
"""
from __future__ import annotations

import json
import os
import posixpath
import re
import sys
import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import krun_env
from krun_env import Refusal

#: Seconds that one call of ``ps`` or ``lsof`` may take.
TIMEOUT = 30.0
#: Seconds that a listing may take to become complete while programs start all the time.
SETTLE = 10.0
#: So many times a process of this user is asked for its files before it counts as not inspectable.
TRIES = 3
#: How far the launcher's clock may lie from the start time that the system gives. A match too many is harmless.
CLOCK_SLACK = timedelta(seconds=5)

_PS = ("/bin/ps", "-axww", "-o", "pid=,ppid=,uid=,stat=,lstart=,command=")
_LSOF = ("/usr/sbin/lsof", "-nP", "-w", "-F", "pfn", "-p")
#: Names in UTF-8, dates in English and in UTC.
_ENV = {"LC_CTYPE": "en_US.UTF-8", "LC_TIME": "C", "TZ": "UTC0"}
_PS_ROW = re.compile(r"\s*(\d+)\s+(\d+)\s+(\d+)\s+(\S+)\s+\w{3} (\w{3} +\d+ \d\d:\d\d:\d\d \d{4})\s*(.*)")
#: What stands in a list for a process whose command line could not be read, for example because it is just starting.
_NO_COMMAND = re.compile(r"\(.*\)|\[.*\]", re.DOTALL)


class CannotInspect(Refusal):
    """The check could not be made in full. It never means that nothing was found."""

    def __init__(self, message: str, items: Iterable[str] = ()) -> None:
        super().__init__("process-check-failed", message, items)


@dataclass(frozen=True)
class Process:
    """A program that was found, and why. ``pid`` 0 stands for a check that could not be made; ``why`` says why not."""

    pid: int
    started_at: str
    command: str
    why: str


@dataclass(frozen=True)
class Entry:
    """One running process as the system lists it."""

    pid: int
    parent: int
    started_at: datetime
    command: str
    cwd: str | None = None
    files: tuple[str, ...] = ()
    inspected: bool = True  # False: a process of this user whose folder and files could not be read
    inner_pids: tuple[int, ...] = ()  # Linux: its ids inside a sandbox with process ids of its own


Lister = Callable[[], list[Entry]]


# --------------------------------------------------------------------------- #
# The check (L36)
# --------------------------------------------------------------------------- #


def can_inspect(platform: str = sys.platform) -> bool:
    """True where working folders and open files can be read at all. A check can still fail there."""
    return platform == "darwin" or platform.startswith("linux")


def stop_status(
    worktree: str | os.PathLike[str], *, turn_ended: bool, launched: Iterable[Mapping],
    since: str | None = None, lister: Lister | None = None,
) -> tuple[str, list[Process]]:
    """``confirmed`` only when the turn has ended and nothing was found. Otherwise ``unconfirmed``. Never raises.

    ``turn_ended`` says that the worker replied and ended its turn. ``launched`` comes from ``read_launched``. A check
    that could not be made gives one ``Process`` with ``pid`` 0 and the reason. For ``since`` see ``find_users``.
    """
    try:
        if not can_inspect():
            raise CannotInspect("this system does not show the working folders and open files of programs")
        found = find_users(worktree, launched, since=since, lister=lister)
    except Exception as error:  # whatever went wrong, nothing was confirmed
        reason = error.message if isinstance(error, Refusal) else f"{type(error).__name__}: {error}"
        return "unconfirmed", [Process(0, "", "", f"the process check could not be made: {reason}")]
    return "confirmed" if turn_ended is True and not found else "unconfirmed", found


def find_users(
    worktree: str | os.PathLike[str], launched: Iterable[Mapping], *,
    since: str | None = None, lister: Lister | None = None,
) -> list[Process]:
    """Every process that works in the worktree, has a file open there, names it, or was recorded by the launcher.

    This command and its parents are left out. Raises ``CannotInspect`` when the answer would be incomplete. ``since``
    is an ISO time with zone before which no worker of this run can have started a program, such as the start of the
    run's first session. A process that cannot be inspected is ignored only when it is older than that. Without
    ``since`` every such process is a doubt.
    """
    records = [_launch(record) for record in launched]
    oldest = _time(since) if since is not None else None
    place = _Place(worktree)
    found, unknown = [], []
    for entry in _others(lister):
        reasons = place.reasons(entry)
        if any(_is_launch(entry, pid, started) for pid, started in records):
            reasons.append("it was started with the launcher")
        if reasons:
            found.append(_process(entry, reasons))
        elif not entry.inspected and (oldest is None or entry.started_at >= oldest - CLOCK_SLACK):
            unknown.append(f"{_program(entry)} ({entry.pid}, started by {entry.parent})")
    if unknown and not found:
        raise CannotInspect(
            f"the folders and files of these programs could not be read, or they start and end too fast: {', '.join(unknown)}",
            unknown,
        )
    return found


def find_elsewhere(
    main: str | os.PathLike[str], worktree: str | os.PathLike[str], *, lister: Lister | None = None,
) -> list[Process]:
    """Programs that use ``<main>`` but not the worktree. For information only: they do not change the answer."""
    outer, inner = _Place(main), _Place(worktree)
    return [
        _process(entry, reasons) for entry in _others(lister)
        if (reasons := outer.reasons(entry)) and not inner.reasons(entry)
    ]


def _others(lister: Lister | None) -> list[Entry]:
    """All processes except this command and its parents, by id."""
    if lister is None and not can_inspect():
        raise CannotInspect("this system does not show the working folders and open files of programs")
    listing = {entry.pid: entry for entry in (lister or list_processes)()}
    own = set()
    pid = os.getpid()
    if pid not in listing or not listing[pid].inspected:
        raise CannotInspect("the list of processes is incomplete: it does not show this command itself")
    while pid in listing and pid not in own:
        own.add(pid)
        pid = listing[pid].parent
    return [listing[pid] for pid in sorted(listing) if pid not in own]


def _process(entry: Entry, reasons: list[str]) -> Process:
    return Process(entry.pid, entry.started_at.isoformat(), entry.command[:300], "; ".join(reasons))


def _program(entry: Entry) -> str:
    return posixpath.basename(entry.command.split(" ", 1)[0]) or "?"


class _Place:
    """Decides whether a process uses one folder.

    Letter case, Unicode form and macOS' two names for some folders are ignored. Another spelling can only add a
    finding, never hide one.
    """

    def __init__(self, folder: str | os.PathLike[str]) -> None:
        text = os.fspath(folder)
        if not text.startswith("/") and not os.path.isabs(text):
            raise CannotInspect(f"{text!r} is not an absolute path")
        if not text.isprintable():
            raise CannotInspect("the path of the folder holds a character that listings do not show")
        self.names = sorted({_plain(posixpath.normpath(name)) for name in (text, os.path.realpath(text))})
        if "/" in self.names:
            raise CannotInspect("the root folder cannot be checked")

    def reasons(self, entry: Entry) -> list[str]:
        cwd = _plain(entry.cwd) if entry.cwd else None
        found = []
        if cwd and self._holds(cwd):
            found.append("its working folder is there")
        if any(self._holds(_plain(file)) for file in entry.files):
            found.append("it has a file open there")
        if self._named(_plain(entry.command), cwd):
            found.append("its command line names it")
        return found

    def _holds(self, path: str) -> bool:
        # " (" begins what lsof and /proc add to a name, such as " (deleted)"
        return any(path == name or path.startswith((f"{name}/", f"{name} (")) for name in self.names)

    def _named(self, command: str, cwd: str | None) -> bool:
        """True when the text names the folder: in full, or relative to the process's own working folder."""
        ends = r"(?![\w-]|\.\w)"  # so that T1 is not found in T10, T1-attempt2 or T1.old
        for name in self.names:
            if re.search(re.escape(name) + ends, command):
                return True
            if cwd and not self._holds(cwd):
                relative = posixpath.relpath(name, cwd)
                if re.search(r"(?<![\w.-])" + re.escape(relative) + ends, command):
                    return True
        return False


def _plain(text: str) -> str:
    """One spelling for comparing. The names that macOS puts in front of ordinary folders are taken away."""
    text = unicodedata.normalize("NFC", unicodedata.normalize("NFC", text).casefold())
    text = text.replace("/system/volumes/data/", "/")
    return re.sub(r"/private/(?=(?:var|tmp|etc)(?:/|$))", "/", text)


# --------------------------------------------------------------------------- #
# What the launcher recorded
# --------------------------------------------------------------------------- #


def read_launched(worktree: str | os.PathLike[str]) -> list[dict]:
    """The launcher's records in ``<worktree>/.kata/launched/``. Never raises and follows no link.

    A record that cannot be read is given as ``{"file": ..., "problem": ...}``. ``find_users`` counts it as a doubt.
    """
    top = os.path.realpath(worktree)
    folder = os.path.join(top, ".kata", "launched")
    if os.path.realpath(folder) != folder:
        return [{"file": folder, "problem": "the folder is a link"}]
    try:
        names = sorted(name for name in os.listdir(folder) if name.endswith(".json"))
    except FileNotFoundError:
        return []
    except OSError as error:
        return [{"file": folder, "problem": str(error.strerror)}]
    records = []
    for name in names:
        try:
            record = json.loads(krun_env.read_in(top, f".kata/launched/{name}"))
            _launch(record)
        except (OSError, ValueError, RecursionError, Refusal) as error:
            why = error.message if isinstance(error, Refusal) else type(error).__name__
            record = {"file": os.path.join(folder, name), "problem": why}
        records.append(record)
    return records


def _launch(record: object) -> tuple[int, datetime]:
    """Process id and start time of a launcher record. Refuses a record without them."""
    if not isinstance(record, Mapping):
        raise CannotInspect("a launcher record is not an object")
    if "problem" in record:
        raise CannotInspect(f"the launcher record {record.get('file')} cannot be read: {record['problem']}")
    pid = record.get("pid")
    if type(pid) is not int or pid <= 0:
        raise CannotInspect("a launcher record holds no process id")
    return pid, _time(record.get("startedAt"))


def _time(text: object) -> datetime:
    try:
        moment = datetime.fromisoformat(text)  # type: ignore[arg-type]
        if moment.tzinfo is None:
            raise ValueError("no time zone")
        return moment.astimezone(UTC)
    except (TypeError, ValueError, OverflowError) as error:
        raise CannotInspect(f"{text!r} is not a time with a zone") from error


def _is_launch(entry: Entry, pid: int, started: datetime) -> bool:
    return pid in (entry.pid, *entry.inner_pids) and abs(entry.started_at - started) <= CLOCK_SLACK


# --------------------------------------------------------------------------- #
# Listing the processes
# --------------------------------------------------------------------------- #

#: What inspecting gives for each process id that could be read: working folder and open files.
_Inspected = dict[int, tuple[str, tuple[str, ...]]]


def list_processes() -> list[Entry]:
    """Every running process, with the folder and files of each one of this user."""
    if sys.platform == "darwin":
        return _settled(_mac_table, _mac_inspect)
    return _settled(_linux_table, _linux_inspect)


def _settled(
    table: Callable[[], dict[Entry, bool]], inspect: Callable[[list[int]], _Inspected],
    *, clock: Callable[[], float] = time.monotonic,
) -> list[Entry]:
    """List and inspect in turn until every process of the last list was inspected.

    Otherwise a program that starts another one and ends could slip through between the two steps. A program that
    starts short-lived ones without a pause can prevent this. Then, after ``SETTLE`` seconds, the last ones are given
    as not inspected. ``table`` gives each process with True when it belongs to this user.
    """
    known: dict[Entry, tuple[str, tuple[str, ...]]] = {}
    tried: Counter[Entry] = Counter()
    deadline = clock() + SETTLE
    while True:
        listed = table()
        waiting = [entry for entry, own in listed.items() if own and entry not in known and tried[entry] < TRIES]
        if not waiting or clock() > deadline:
            break
        tried.update(waiting)
        answers = inspect([entry.pid for entry in waiting])
        known.update({
            entry: answers[entry.pid] for entry in waiting
            if entry.pid in answers and not _NO_COMMAND.fullmatch(entry.command)
        })
    entries = []
    for entry, own in listed.items():
        cwd, files = known.get(entry, (None, ()))
        entries.append(replace(entry, cwd=cwd, files=files, inspected=entry in known or not own))
    return entries


def _ask(argv: tuple[str, ...]) -> krun_env.Completed:
    done = krun_env.run(argv, cwd="/", env=_ENV, timeout=TIMEOUT)
    if done.timed_out:
        raise CannotInspect(f"{argv[0]} took longer than {TIMEOUT:.0f} seconds")
    return done


def _mac_table() -> dict[Entry, bool]:
    done = _ask(_PS)
    if done.exit != 0:
        raise CannotInspect(f"{_PS[0]} failed with exit code {done.exit}")
    listed = {}
    for line in done.out.rstrip("\n").split("\n") if done.out else []:  # a command line can hold other characters that end a line for Python
        row = _PS_ROW.fullmatch(line)
        if row is None:
            raise CannotInspect(f"{_PS[0]} gave a line that cannot be read")
        pid, parent, user = (int(row[number]) for number in (1, 2, 3))
        if row[4].startswith("Z") or (parent == os.getpid() and row[6] == " ".join(_PS)):
            continue  # ended and not yet collected, or this very listing
        started = datetime.strptime(row[5], "%b %d %H:%M:%S %Y").replace(tzinfo=UTC)
        listed[Entry(pid, parent, started, row[6])] = os.geteuid() in (0, user)
    return listed


def _mac_inspect(pids: list[int]) -> _Inspected:
    """``lsof`` for these processes. Its exit code says nothing: it is 1 as soon as one of them has ended."""
    folders: dict[int, str] = {}
    files: dict[int, list[str]] = {}
    pid, kind = 0, ""
    for line in _ask((*_LSOF, ",".join(map(str, pids)))).out.split("\n"):
        field, value = line[:1], line[1:]
        if field == "p":
            pid = int(value)
        elif field == "f":
            kind = value
        elif field == "n" and value.startswith("/"):
            if kind == "cwd":
                folders[pid] = _unescaped(value)
            else:
                files.setdefault(pid, []).append(_unescaped(value))
    return {pid: (folder, tuple(files.get(pid, ()))) for pid, folder in folders.items()}


_ESCAPES = {"\\": "\\", "n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f"}


def _unescaped(name: str) -> str:
    """A name as it is, from the way ``lsof`` writes special characters."""
    return re.sub(r"\\(?:x([0-9a-f]{2})|([\\ntrbf]))", lambda hit: chr(int(hit[1], 16)) if hit[1] else _ESCAPES[hit[2]], name)


_KERNEL_THREAD = 0x00200000


def _linux_table(proc: str | os.PathLike[str] = "/proc") -> dict[Entry, bool]:
    root = Path(proc)
    boot = next(int(line.split()[1]) for line in (root / "stat").read_text().splitlines() if line.startswith("btime "))
    ticks = os.sysconf("SC_CLK_TCK")
    listed = {}
    for folder in root.iterdir():
        if not folder.name.isdigit():
            continue
        try:
            fields = (folder / "stat").read_text(errors="surrogateescape").rpartition(")")[2].split()
            status = dict(
                line.split(":", 1) for line in (folder / "status").read_text(errors="surrogateescape").splitlines()
                if ":" in line
            )
            command = (folder / "cmdline").read_bytes().rstrip(b"\0").replace(b"\0", b" ")
        except (FileNotFoundError, ProcessLookupError):
            continue  # it has ended
        except PermissionError:
            if folder.stat().st_uid == os.geteuid():
                raise
            continue  # hidden, and of another user
        if fields[0] in ("Z", "X"):
            continue
        user = int(status["Uid"].split()[1])
        entry = Entry(
            int(folder.name), int(fields[1]), datetime.fromtimestamp(boot + int(fields[19]) / ticks, UTC),
            command.decode("utf-8", "surrogateescape") or f"[{status['Name'].strip()}]",
            inner_pids=tuple(int(pid) for pid in status.get("NSpid", "").split()[1:]),
        )
        listed[entry] = os.geteuid() in (0, user) and not int(fields[6]) & _KERNEL_THREAD
    return listed


def _linux_inspect(pids: list[int], proc: str | os.PathLike[str] = "/proc") -> _Inspected:
    found = {}
    for pid in pids:
        folder = Path(proc, str(pid))
        try:
            cwd = os.readlink(folder / "cwd")
            links = [folder / "exe", folder / "root", *(folder / "fd").iterdir()]
            mapped = (folder / "maps").read_text(errors="surrogateescape").splitlines()
        except OSError:
            continue  # ended, or refused: the next list tells which
        files = [row[5] for line in mapped if len(row := line.split(None, 5)) == 6 and row[5].startswith("/")]
        for link in links:
            try:
                files.append(os.readlink(link))
            except FileNotFoundError:
                continue  # closed in the meantime
            except OSError:
                break
        else:
            found[pid] = (cwd, tuple(dict.fromkeys(files)))
    return found
