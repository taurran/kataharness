"""krun_record.py - the run record, its lock, the task states and the operator's answers.

Everything a run knows lies in ``<common>/kata/runs/<run-id>/`` (``<run>``). ``record.json`` has the shape of
DESIGN L5 and is replaced as a whole on every save, so a reader sees the old or the new one. Git wins where
the two disagree.

How an operation uses this module::

    with open_run(repo, run_id, session, write=True, op="integrate") as run:
        plan_item(run, "worktree", path, "task T1")     # saved before the thing is made
        ...                                             # make it
        set_item(run, 1, "created")                     # saved
        move(run, "T1", "running", attempt={...})       # in memory until the next save
                                                        # the end without an exception saves

An exception leaves the record as it was last saved. ``run.save()`` in between keeps what was found so far,
for example before a ``Question``.

Contract: DESIGN L2, L5, L6, L7, and the limits on choices of L18, L24, L25 and L27.
"""
from __future__ import annotations

import errno
import json
import os
import re
import shutil
from argparse import Namespace
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import kata_config
import krun_env
import krun_git
import krun_plan
from fs_atomic import atomic_write_text
from krun_env import DEFAULT_DEPS, Deps, OpResult, Refusal
from krun_plan import Plan

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
try:
    import msvcrt
except ImportError:  # everywhere else
    msvcrt = None

SCHEMA = 1
HOSTS = ("codex", "claude")

#: The names in ``<run>/inputs/``. ``begin`` writes the first two, ``start-checks`` the plan.
INTENT_INPUT, CONFIG_INPUT, PLAN_INPUT = "INTENT.md", "kata.config", "PLAN.md"

_RUN_ID = re.compile(r"[a-z0-9][a-z0-9-]{2,60}")


# --------------------------------------------------------------------------- #
# The run
# --------------------------------------------------------------------------- #


@dataclass
class Run:
    """One open run. ``record`` is the content of ``record.json`` (L5); change it, then ``save``.

    ``dir`` is ``<run>``. ``session`` is the session of this call, which is not always the lock's.
    A run opened for reading cannot be saved.
    """

    repo: Path
    common: Path
    dir: Path
    record: dict
    deps: Deps
    session: str | None = None
    writable: bool = True

    def save(self) -> None:
        """Write ``record.json`` as a whole. Fault point ``record-saved``."""
        if not self.writable:
            raise RuntimeError("this run was opened for reading only")
        _write_json(self.dir / "record.json", self.record)
        self.deps.fault("record-saved")


def new_run_id(slug: str, deps: Deps = DEFAULT_DEPS) -> str:
    """``<yyyymmdd>-<slug>-<4 hex>``."""
    run_id = f"{deps.now():%Y%m%d}-{slug}-{deps.token(4)}"
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", slug) or not _RUN_ID.fullmatch(run_id):
        raise Refusal("bad-slug", f"{slug!r} must be up to 47 lower-case letters, digits and hyphens", (slug,))
    return run_id


def _stamp(deps: Deps) -> str:
    return deps.now().isoformat()


def _write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps(value, sort_keys=True, indent=2) + "\n")


def _read_json(path: Path) -> dict:
    """A JSON object. A missing file raises ``FileNotFoundError``; a damaged one is refused by name."""
    try:
        value = json.loads(path.read_bytes())
    except ValueError as error:
        raise Refusal("record-unreadable", f"{path} is damaged: {error}", (str(path),)) from error
    if not isinstance(value, dict):
        raise Refusal("record-unreadable", f"{path} holds no JSON object", (str(path),))
    return value


def _numbered(folder: Path, ending: str) -> dict[int, Path]:
    """The files ``<n><ending>`` of a folder, in order of their number."""
    if not folder.is_dir():
        return {}
    found = {int(path.name.removesuffix(ending)): path for path in folder.iterdir()
             if re.fullmatch(r"[1-9][0-9]*" + re.escape(ending), path.name)}
    return dict(sorted(found.items()))


def _run_dir(common: Path, run_id: str) -> Path:
    if not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id):
        raise Refusal("bad-run-id", f"{run_id!r} is not a run id", (str(run_id),))
    return common / "kata" / "runs" / run_id


def _load(common: Path, folder: Path) -> dict | None:
    """The record in a run's folder, or None when the folder is not a run (L6).

    A folder with no session, no item and no lock is not a run. A crash after the lock was made leaves no
    session in the record; it is then read from the lock.
    """
    lock = _read_lock(common, folder.name)
    try:
        record = _read_json(folder / "record.json")
    except FileNotFoundError:
        if lock is None:
            return None
        raise Refusal("record-unreadable", f"run {folder.name} has a lock but no record", (folder.name,)) from None
    if record.get("schema") != SCHEMA or record.get("runId") != folder.name or not {"sessions", "items"} <= set(record):
        raise Refusal("record-unreadable", f"the record in {folder} is not one of run {folder.name}", (folder.name,))
    if not record["sessions"] and lock is not None:
        record["sessions"] = [{"id": lock["session"], "from": lock["openedAt"]}]
    return record if record["sessions"] or record["items"] else None


@contextmanager
def open_run(
    repo: str | os.PathLike[str], run_id: str, session: str | None, *, write: bool, op: str = "",
    deps: Deps = DEFAULT_DEPS,
) -> Iterator[Run]:
    """Open a run for one operation.

    With ``write`` this holds the mutex until the end, refuses a closed run and every session but the
    lock's (except for ``resume`` and ``close-old``), and saves at the end unless an exception leaves the
    block. Without ``write`` it takes no lock and always answers for a readable record.
    """
    common = krun_env.common_dir(repo)
    folder = _run_dir(common, run_id)
    if not folder.is_dir():
        raise _no_run(run_id)
    if not write:
        yield _opened(repo, common, folder, session, deps, writable=False)
        return
    with _mutex(repo, common, op, deps):
        run = _opened(repo, common, folder, session, deps, writable=True)
        _refuse_session(run, op)
        yield run
        run.save()


def _opened(
    repo: str | os.PathLike[str], common: Path, folder: Path, session: str | None, deps: Deps, *, writable: bool
) -> Run:
    record = _load(common, folder)
    if record is None:
        raise _no_run(folder.name)
    return Run(Path(os.path.realpath(repo)), common, folder, record, deps, session, writable)


def _no_run(run_id: str) -> Refusal:
    return Refusal("no-run", f"there is no run {run_id} in this repository", (run_id,))


def _empty_record(repo: Path, run_id: str, host: str) -> dict:
    """What a record holds until ``begin`` and later operations fill it in (L5)."""
    return {
        "schema": SCHEMA,
        "runId": run_id,
        "host": host,
        "surface": "unknown",
        "codexVersion": None,
        "codexBuilds": host == "codex",
        "sessions": [],
        "attended": True,
        "approval": {"chosen": None, "policy": "unknown", "reviewer": "unknown", "sandboxMode": "unknown", "status": None},
        "scope": None,
        "start": {"ref": None, "commit": None, "lastFetched": None},
        "refsAtStart": {},
        "main": {"path": str(repo), "branch": None, "commit": None, "files": {}, "uncovered": []},
        "integration": {"branch": f"kata/{run_id}/integration", "path": None, "commit": None, "check": "none", "checkResult": None},
        "plan": {"path": None, "commit": None, "sha256": None},
        "nextPlan": None,
        "earlierPlans": [],
        "programDirs": [],
        "basePythons": {},
        "beginAnswers": {},
        "pushBlock": None,
        "hooksAtStart": None,
        "sandbox": None,
        "startingCheck": {"result": None, "failed": [], "noTests": False, "leftovers": [], "scan": None, "signing": None, "done": False},
        "choices": [],
        "questions": [],
        "tasks": {},
        "items": [],
        "packages": {"set": None, "python": None, "links": {}},
    }


@contextmanager
def create_run(
    repo: str | os.PathLike[str], record: Mapping, session: str | None, *, deps: Deps = DEFAULT_DEPS
) -> Iterator[Run]:
    """Make a run's folder and record, then its lock, then its first session (L6). For ``begin`` only.

    ``record`` needs ``runId`` (see ``new_run_id``), ``host`` and ``attended``. Other top-level fields of L5
    may be given and a mapping is laid over the empty one; the rest starts empty. The mutex is held until the
    end. An exception in the block removes nothing: the caller undoes what it made and calls ``discard``.
    """
    top = Path(os.path.realpath(repo))
    common = krun_env.common_dir(top)
    run_id, host = record["runId"], record["host"]
    folder = _run_dir(common, run_id)
    if host not in HOSTS:
        raise ValueError(f"unknown host: {host!r}")
    if not isinstance(record["attended"], bool):
        raise ValueError("attended must be true or false")
    full = _empty_record(top, run_id, host)
    if unknown := sorted(set(record) - set(full)):
        raise ValueError(f"not fields of the run record: {unknown}")
    if record.get("sessions"):
        raise ValueError("the first session is written by create_run")
    for name, value in record.items():
        full[name] = {**full[name], **value} if isinstance(full[name], dict) and isinstance(value, Mapping) else value

    with _mutex(top, common, "begin", deps):
        _remove_unstarted(common)
        others = [lock for lock in locks(top) if host == "codex" or lock["host"] == "codex"]
        if others:
            names = [f"{lock['runId']} ({lock['host']})" for lock in others]
            raise Refusal("run-open", f"another run is open in this repository: {', '.join(names)}",
                          [lock["runId"] for lock in others])
        folder.parent.mkdir(parents=True, exist_ok=True)
        try:
            folder.mkdir()
        except FileExistsError as error:
            raise Refusal("run-exists", f"there is already a folder for run {run_id}", (run_id,)) from error
        _write_json(folder / "record.json", full)
        deps.fault("run-folder-made")
        run = Run(top, common, folder, full, deps, session)
        opened = _stamp(deps)
        if os.path.lexists(_lock_path(common, run_id)):  # the mutex makes this look and the write one step
            _remove_folder(folder)
            raise Refusal("run-exists", f"there is already a lock for run {run_id}", (run_id,))
        _write_json(_lock_path(common, run_id),
                    {"schema": SCHEMA, "runId": run_id, "host": host, "session": session, "openedAt": opened})
        full["sessions"] = [{"id": session, "from": opened}]
        run.save()
        yield run
        run.save()


def discard(run: Run) -> None:
    """Take back a run that ``begin`` could not start: its lock and its folder. For ``begin`` only.

    Refused while an item of the run may still exist. A crash in between leaves a folder that is not a run.
    """
    left = [item["name"] for item in run.record["items"] if item["state"] != "removed"]
    if left:
        raise Refusal("items-left", f"the run still has: {', '.join(left)}", left)
    run.record.update(sessions=[], items=[])
    run.save()
    release_lock(run)
    _remove_folder(run.dir)


def _remove_folder(folder: Path) -> None:
    """Remove a run's folder, the record last, so that a crash leaves a folder that is still known as no run."""
    for path in folder.iterdir():
        if path.name != "record.json":
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()
    (folder / "record.json").unlink(missing_ok=True)
    folder.rmdir()


def _run_folders(common: Path) -> list[Path]:
    runs = common / "kata" / "runs"
    if not runs.is_dir():
        return []
    return sorted(path for path in runs.iterdir()
                  if _RUN_ID.fullmatch(path.name) and path.is_dir() and not path.is_symlink())


def _remove_unstarted(common: Path) -> None:
    """Remove the folders that a stopped ``begin`` left. A folder in doubt stays."""
    for folder in _run_folders(common):
        try:
            if _load(common, folder) is not None:
                continue
        except Refusal:
            continue
        half_written = all(re.fullmatch(r"record\.json\..*\.kata-tmp", path.name) for path in folder.iterdir())
        if half_written or (folder / "record.json").exists():  # other files without a record are in doubt
            _remove_folder(folder)


def newest_run(repo: str | os.PathLike[str]) -> Path | None:
    """The folder of the run with the latest first session, then the higher run id. Closed runs count.

    Ignores a folder that is not a run (L6). A damaged record is refused by name, because the answer
    would be a guess.
    """
    common = krun_env.common_dir(repo)
    found = []
    for folder in _run_folders(common):
        record = _load(common, folder)
        if record is not None:
            sessions = record["sessions"]
            started = datetime.fromisoformat(sessions[0]["from"]) if sessions else datetime.min.replace(tzinfo=UTC)
            found.append((started, folder.name, folder))
    return max(found)[2] if found else None


def config(run: Run) -> dict:
    """The run's own copy of ``kata.config``, checked. ``{}`` when the project had none (Standard, D25).

    This is the only way an operation reads ``kata.config`` after ``begin``; a worker can edit the live file.
    """
    return config_in(run.dir / "inputs", "the run's copy of kata.config")


def config_in(folder: Path, what: str = "kata.config") -> dict:
    """``kata.config`` in ``folder``, checked. ``tiers`` and ``modules`` are not, because that needs the list of skills."""
    try:
        data = krun_env.read_in(folder, CONFIG_INPUT)
    except FileNotFoundError:
        return {}
    try:
        value = json.loads(data)
        checked = {key: part for key, part in value.items() if key not in ("tiers", "modules")} if isinstance(value, dict) else value
        kata_config.validate_core_config(checked, set(), set())
    except ValueError as error:
        raise Refusal("bad-config", f"{what} cannot be used: {error}", (CONFIG_INPUT,)) from error
    return value


def saved_plan(run: Run) -> Plan:
    """The plan that ``start-checks`` saved in ``<run>/inputs/``. ``record["plan"]["sha256"]`` is its hash.
    From the second sprint on it is read from its commit instead, together with the earlier plans.

    For the limits on choices. Tasks and checks read the plan from its commit with ``krun_plan.load_plan``.
    """
    known = run.record["plan"]
    if earlier := run.record["earlierPlans"]:
        *before, current = krun_plan.load_all(run.repo, [*earlier, known], codex_builds=run.record["codexBuilds"])
        return krun_plan.join(before, current)
    try:
        text = krun_env.read_in(run.dir / "inputs", PLAN_INPUT).decode("utf-8", "surrogateescape")
    except FileNotFoundError:
        raise Refusal("no-plan", "start-checks has not saved a plan yet") from None
    plan = krun_plan.parse_plan(text, known["path"], known["commit"], codex_builds=run.record["codexBuilds"])
    if plan.sha256 != known["sha256"]:
        raise Refusal("plan-changed", "the saved plan is not the one that start-checks checked", (PLAN_INPUT,))
    return plan


# --------------------------------------------------------------------------- #
# The mutex (L6)
# --------------------------------------------------------------------------- #

#: Seconds that a second call waits, and how often it looks.
MUTEX_WAIT = 60.0
MUTEX_POLL = 0.1

#: The byte that is locked. It lies far behind the text, because Windows lets nobody read a locked byte.
_LOCKED_BYTE = 1 << 30
_UNNAMED = "an unnamed operation"


@contextmanager
def _mutex(repo: str | os.PathLike[str], common: Path, op: str, deps: Deps) -> Iterator[None]:
    """Hold the operating system's lock on ``<common>/kata/mutex``. It ends with the process that holds it.

    The file names the holder's operation and is never removed.
    """
    path = common / "kata" / "mutex"
    try:
        path.parent.mkdir(exist_ok=True)
        handle = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o644)
    except OSError as error:
        krun_git.prove_writable(repo, deps.token(4))  # raises with exit 4 when Git cannot be written from here
        raise Refusal("mutex-unavailable", f"{path} cannot be opened: {error.strerror}", (str(path),)) from error
    try:
        waited = 0.0
        while not _try_lock(handle, deps.os_name):
            if waited >= MUTEX_WAIT:
                holder = _holder(path)
                raise Refusal("busy", f"another krun call is still running: {holder}", (holder,))
            deps.sleep(MUTEX_POLL)
            waited += MUTEX_POLL
        try:
            os.lseek(handle, 0, os.SEEK_SET)
            os.write(handle, (op or _UNNAMED).ljust(64).encode())
            yield
        finally:
            _unlock(handle, deps.os_name)
    finally:
        os.close(handle)


def _try_lock(handle: int, os_name: str) -> bool:
    """Take the lock without waiting. False when another process, or another call in this one, holds it."""
    try:
        if os_name == "nt":
            os.lseek(handle, _LOCKED_BYTE, os.SEEK_SET)
            msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        if error.errno in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK, errno.EDEADLK):
            return False
        raise Refusal("mutex-unavailable", f"this file system cannot lock a file: {error.strerror}") from error
    return True


def _unlock(handle: int, os_name: str) -> None:
    if os_name == "nt":
        os.lseek(handle, _LOCKED_BYTE, os.SEEK_SET)
        msvcrt.locking(handle, msvcrt.LK_UNLCK, 1)
    else:
        fcntl.flock(handle, fcntl.LOCK_UN)


def _holder(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip() or _UNNAMED
    except OSError:
        return _UNNAMED


# --------------------------------------------------------------------------- #
# The run lock and sessions (L6)
# --------------------------------------------------------------------------- #

#: The operations that exist for a run whose session is gone.
FROM_ANY_SESSION = ("resume", "close-old")


def session_id(host: str, environ: Mapping[str, str]) -> str | None:
    """The host session's id, or None when the host does not say."""
    names = {"codex": ("CODEX_THREAD_ID", "CODEX_SESSION_ID"), "claude": ("CLAUDE_CODE_SESSION_ID",)}[host]
    return next((environ[name] for name in names if environ.get(name)), None)


def _lock_path(common: Path, run_id: str) -> Path:
    return common / "kata" / "locks" / f"{run_id}.json"


def _read_lock(common: Path, run_id: str) -> dict | None:
    path = _lock_path(common, run_id)
    try:
        lock = _read_json(path)
    except FileNotFoundError:
        return None
    if lock.get("runId") != run_id or lock.get("host") not in HOSTS or not {"session", "openedAt"} <= set(lock):
        raise Refusal("record-unreadable", f"{path} is not the lock of run {run_id}", (str(path),))
    return lock


def locks(repo: str | os.PathLike[str]) -> list[dict]:
    """Every open run's lock, ``{schema, runId, host, session, openedAt}``, by run id.

    A damaged lock is refused by name and never left out. Its age means nothing.
    """
    common = krun_env.common_dir(repo)
    folder = common / "kata" / "locks"
    if not folder.is_dir():
        return []
    found = [_read_lock(common, path.name.removesuffix(".json")) for path in sorted(folder.glob("*.json"))]
    return [lock for lock in found if lock is not None]


def _refuse_session(run: Run, op: str) -> None:
    """Refuse a closed run, and a call from another session than the lock's.

    A host that gives no session id has the session None, which equals only itself.
    """
    lock = _read_lock(run.common, run.dir.name)
    if lock is None:
        raise Refusal("run-closed", f"run {run.dir.name} is closed", (run.dir.name,))
    if lock["session"] != run.session and op not in FROM_ANY_SESSION:
        raise Refusal("other-session", f"run {run.dir.name} belongs to another session. Use resume to continue it here.",
                      (run.dir.name,))


def move_lock(run: Run, session: str | None) -> None:
    """Make ``session`` the owner of the run. For ``resume``, as its last step.

    The record is saved first, with everything ``resume`` repaired. So the new session is never let in
    before its repairs are kept.
    """
    lock = _read_lock(run.common, run.dir.name)
    if lock is None:
        raise Refusal("run-closed", f"run {run.dir.name} is closed", (run.dir.name,))
    if run.record["sessions"][-1]["id"] != session:
        run.record["sessions"].append({"id": session, "from": _stamp(run.deps)})
    run.save()
    _write_json(_lock_path(run.common, run.dir.name), {**lock, "session": session})
    run.session = session


def release_lock(run: Run) -> None:
    """End the run's hold on the repository. A lock that is already gone is not an error."""
    _lock_path(run.common, run.dir.name).unlink(missing_ok=True)


# --------------------------------------------------------------------------- #
# Task states (L7)
# --------------------------------------------------------------------------- #

#: Every allowed move. ``parked`` also goes back to its ``parkedFrom``. ``_refusal`` holds the conditions.
MOVES: dict[str, tuple[str, ...]] = {
    "not-started": ("running", "parked"),
    "running": ("unverified", "parked", "not-started"),
    "unverified": ("running", "verified-uncommitted", "committed", "parked", "not-started"),
    "verified-uncommitted": ("committed", "unverified", "parked", "not-started"),
    "committed": ("merged-check-pending", "parked", "not-started"),
    "merged-check-pending": ("merged-and-checked", "merged-check-failed", "not-started"),
    "merged-check-failed": ("merged-and-checked", "merged-check-failed", "running", "not-started"),
    "merged-and-checked": ("running", "not-started"),
    "parked": ("not-started",),
}
STATES = tuple(MOVES)

#: The values of an attempt's ``stop`` that let another worker take over (L36).
SETTLED = ("confirmed", "host-confirmed", "operator-stated")

_ATTEMPT_NEEDS = ("branch", "path", "base", "worker")
_ATTEMPT_LATER = {"session": None, "repair": None, "tip": None, "tree": None, "result": None, "mergedAs": None, "stop": "none"}


class BadMove(Refusal):
    """A task cannot go from its state to that one."""

    def __init__(self, task: str, old: str, new: str, why: str = "") -> None:
        super().__init__("bad-move", f"task {task} cannot go from {old} to {new}{': ' if why else ''}{why}", (task,))


def task_state(run: Run, task: str) -> str:
    """The state of a task. One that the record does not hold yet is ``not-started``."""
    return run.record["tasks"].get(task, {}).get("state", "not-started")


def move(run: Run, task: str, new_state: str, *, attempt: Mapping | None = None) -> None:
    """Change a task's state in memory, or raise ``BadMove`` and change nothing.

    ``attempt`` starts a new attempt and is given only with ``running``. It holds ``branch``, ``path``,
    ``base``, ``worker`` and, for a repair, ``repair``; the rest has defaults. The attempt gets the next
    number, and earlier ones stay as they are. ``running`` without ``attempt`` goes on with the same one.

    - A new attempt from ``unverified`` needs a settled stop (``SETTLED``). The retry of a repair is a repair.
    - ``parked`` needs an open question of scope ``task`` for this task (see ``ask``). It keeps ``parkedFrom``
      and ``question``. The way back needs that question's answer.
    - ``not-started`` from any other state is only for a ``contract`` commit that invalidates the task. A
      task that never started has no such move; the caller leaves it out.
    """
    tasks = run.record["tasks"]
    entry = tasks.get(task) or {"state": "not-started", "attempts": []}
    old = entry["state"]
    if task not in tasks and not krun_plan.is_task_id(task):
        raise Refusal("bad-task", f"{task!r} cannot be the name of a task", (str(task),))
    if why := _refusal(run, task, entry, new_state, attempt):
        raise BadMove(task, old, new_state, why)
    if old == "parked":
        del entry["parkedFrom"], entry["question"]
    if new_state == "parked":
        entry.update(parkedFrom=old, question=_open_question(run, task))
    if attempt is not None:
        entry["attempts"].append(_new_attempt(run, entry, attempt))
    elif new_state == "running":
        entry["attempts"][-1]["stop"] = "none"  # an earlier stop says nothing about the worker that goes on
    entry["state"] = new_state
    tasks[task] = entry


def _refusal(run: Run, task: str, entry: dict, new: str, attempt: Mapping | None) -> str | None:
    """Why this move is refused, or None."""
    old = entry["state"]
    last = entry["attempts"][-1] if entry["attempts"] else None
    back = old == "parked" and new == entry["parkedFrom"]
    if new not in MOVES[old] and not back:
        return "this move does not exist"
    if attempt is not None and new != "running":
        return "only a start makes a new attempt"
    if back:
        if attempt is not None:
            return "an answer goes on with the same attempt"
        if _question(run, entry["question"])["answer"] is None:
            return f"question {entry['question']} is not answered"
        return None
    if new == "parked":
        return None if _open_question(run, task) else "no open question names this task"
    if new == "not-started":  # invalidated by a contract commit
        at_work = "running" in (old, entry.get("parkedFrom"))
        return "its worker must be stopped first" if at_work and last["stop"] not in SETTLED else None
    if new != "running":
        return None
    if attempt is None:
        if old != "unverified":
            return "it needs a new attempt"
        same = last["session"] == run.record["sessions"][-1]["id"]
        return None if same else "the worker of another session cannot go on"
    if old == "unverified" and last["stop"] not in SETTLED:
        return "the stop of the earlier worker is not settled"
    must_repair = old.startswith("merged-") or (old == "unverified" and last["repair"] is not None)
    if must_repair and attempt.get("repair") is None:
        return "a new attempt here is a repair and needs its reason"
    if not must_repair and attempt.get("repair") is not None:
        return "there is no merged work to repair"
    return None


def _new_attempt(run: Run, entry: dict, given: Mapping) -> dict:
    number = len(entry["attempts"]) + 1
    if missing := [name for name in _ATTEMPT_NEEDS if not given.get(name)]:
        raise ValueError(f"an attempt needs {missing}")
    if unknown := sorted(set(given) - {"n", *_ATTEMPT_NEEDS, *_ATTEMPT_LATER}):
        raise ValueError(f"not fields of an attempt: {unknown}")
    if given.get("n", number) != number:
        raise ValueError(f"the next attempt is number {number}")
    repair = given.get("repair")
    if repair is not None and not (
        set(repair) == {"reason", "whileFailed"} and str(repair["reason"]).strip() and isinstance(repair["whileFailed"], bool)
    ):
        raise ValueError("repair is {'reason': text, 'whileFailed': true or false}")
    return {**_ATTEMPT_LATER, "session": run.record["sessions"][-1]["id"], **given, "n": number}


# --------------------------------------------------------------------------- #
# Items: what the run made outside its folder (L5)
# --------------------------------------------------------------------------- #

ITEM_TYPES = ("branch", "worktree", "copy", "packages", "links", "hook")

#: Only a ``created`` or ``removing`` item may be removed. A planned one that was never made is dropped.
ITEM_MOVES: dict[str, tuple[str, ...]] = {
    "planned": ("created", "removed"),
    "created": ("removing", "kept"),
    "removing": ("removed", "kept"),
    "kept": ("removing",),
    "removed": (),
}


def plan_item(run: Run, type: str, name: str, why: str) -> int:
    """Record something before it is made, and save. Returns its id. Fault point ``item-planned``."""
    if type not in ITEM_TYPES:
        raise ValueError(f"unknown type of item: {type!r}")
    if not name:
        raise ValueError("an item needs a name, by which resume finds it")
    items = run.record["items"]
    number = max((item["id"] for item in items), default=0) + 1
    items.append({"id": number, "type": type, "name": str(name), "state": "planned", "why": why})
    run.save()
    run.deps.fault("item-planned")
    return number


def set_item(run: Run, item_id: int, state: str, why: str | None = None) -> None:
    """Change an item's state, and save. The same state again changes only ``why``.

    Fault points: ``item-created`` after ``created``, ``remove-started`` after ``removing``.
    """
    item = next((item for item in run.record["items"] if item["id"] == item_id), None)
    if item is None:
        raise ValueError(f"no item {item_id}")
    if state != item["state"] and state not in ITEM_MOVES[item["state"]]:
        raise Refusal("bad-item-move", f"{item['type']} {item['name']} cannot go from {item['state']} to {state}", (item["name"],))
    item["state"] = state
    if why is not None:
        item["why"] = why
    run.save()
    if state in ("created", "removing"):
        run.deps.fault("item-created" if state == "created" else "remove-started")


# --------------------------------------------------------------------------- #
# The action log, results and fingerprints
# --------------------------------------------------------------------------- #


def log_action(
    run: Run, op: str, args: Mapping | Namespace, files: Iterable[str], exit: int, commit: str | None = None
) -> None:
    """Append one line to ``actions.jsonl``. Works for a run opened for reading, so a refused call is logged too."""
    line = {
        "at": _stamp(run.deps), "op": op, "args": dict(vars(args) if isinstance(args, Namespace) else args),
        "files": list(files), "approvalMode": run.record["approval"]["chosen"], "commit": commit, "exit": exit,
        "session": run.session,
    }
    data = (json.dumps(line, sort_keys=True, default=str) + "\n").encode()
    with open(run.dir / "actions.jsonl", "a+b") as log:
        size = log.seek(0, os.SEEK_END)
        if size:
            log.seek(size - 1)
            if log.read(1) != b"\n":  # a crash cut the last line short
                data = b"\n" + data
        log.write(data)


def add_result(run: Run, result: dict, log: str) -> int:
    """Store the result of a check (shape of L21) or a hook, and its output. Returns its number.

    Writes ``results/<n>.log``, then ``results/<n>.json`` with ``id`` set. The record is not changed.
    """
    folder = run.dir / "results"
    number = max([0, *_numbered(folder, ".log"), *_numbered(folder, ".json")]) + 1
    krun_env.write_in(run.dir, f"results/{number}.log", log.encode("utf-8", "surrogateescape"), new=True)
    _write_json(folder / f"{number}.json", {**result, "id": number})
    return number


def results(run: Run) -> list[dict]:
    """Every stored result, oldest first."""
    return [_read_json(path) for path in _numbered(run.dir / "results", ".json").values()]


def _fingerprints(run: Run) -> list[dict]:
    return [_read_json(path) for path in _numbered(run.dir / "fingerprints", ".json").values()]


def open_fingerprints(run: Run) -> list[dict]:
    """Every fingerprint (shape of L18) whose ``state`` is ``open``, oldest first."""
    return [fingerprint for fingerprint in _fingerprints(run) if fingerprint["state"] == "open"]


def last_verdict(run: Run) -> dict | None:
    """What ``verdict`` said last: ``verdict``, ``reasons``, ``tested`` (the commit), ``unverified``, ``notRun``, ``skippedTests`` and ``report``
    (the copy of what the evaluator wrote, below ``<run>``, or None).

    It is kept with the evaluator's fingerprint. None when the newest one has no verdict, for example because it is still open.
    """
    last = [fingerprint for fingerprint in _fingerprints(run) if fingerprint["role"] == "evaluator"][-1:]
    return last[0].get("verdict") if last else None


# --------------------------------------------------------------------------- #
# Questions (L2)
# --------------------------------------------------------------------------- #


def ask(run: Run, scope: str, text: str, options: Iterable[str] = (), *, task: str | None = None) -> int:
    """Record a question and return its id. Scope ``task`` also parks that task, or raises ``BadMove``.

    An operation that parks a task itself calls this too. An open question of scope ``run`` holds an
    attended run (``require_open_for_work``).
    """
    if scope not in ("run", "task") or (scope == "task") != (task is not None):
        raise Refusal("bad-question", "a question has the scope run, or the scope task and names one task")
    if not isinstance(text, str) or not text.strip():
        raise Refusal("bad-question", "a question needs a text")
    questions = run.record["questions"]
    number = max((question["id"] for question in questions), default=0) + 1
    questions.append({"id": number, "scope": scope, "task": task, "text": text, "options": list(options), "answer": None})
    if task is not None:
        try:
            move(run, task, "parked")
        except Refusal:
            questions.pop()
            raise
    return number


def _question(run: Run, number: int) -> dict:
    question = next((question for question in run.record["questions"] if question["id"] == number), None)
    if question is None:
        raise Refusal("no-question", f"this run has no question {number}", (str(number),))
    return question


def _open_question(run: Run, task: str) -> int | None:
    """The newest unanswered question that names this task."""
    numbers = [question["id"] for question in run.record["questions"]
               if question["scope"] == "task" and question["task"] == task and question["answer"] is None]
    return max(numbers, default=None)


def require_open_for_work(run: Run) -> None:
    """Refuse while an attended run has an open question of scope ``run``.

    ``task-start``, ``task-commit``, ``commit`` and ``integrate`` call this first.
    """
    waiting = [question for question in run.record["questions"] if question["scope"] == "run" and question["answer"] is None]
    if run.record["attended"] and waiting:
        numbers = [str(question["id"]) for question in waiting]
        raise Refusal("question-open", f"the operator has not answered question {', '.join(numbers)}", numbers)


def op_question(run: Run, args: Namespace) -> OpResult:
    """``--scope run|task --task --text --option...`` (``args.option`` is a list or None)."""
    if args.scope == "task" and args.task is not None and args.task not in run.record["tasks"]:
        if args.task not in saved_plan(run).tasks:
            raise Refusal("unknown-task", f"the plan has no task {args.task}", (args.task,))
    number = ask(run, args.scope, args.text, args.option or (), task=args.task)
    return OpResult({"question": dict(_question(run, number)), "parked": args.task})


def op_answer(run: Run, args: Namespace) -> OpResult:
    """``--id --answer``. Answers one question once; a task that it parked goes back to where it was."""
    question = _question(run, int(args.id))
    _quoted(args.answer)
    if question["answer"] is not None:
        raise Refusal("already-answered", f"question {question['id']} is already answered", (str(question["id"]),))
    question["answer"] = args.answer
    task = run.record["tasks"].get(question["task"], {})
    state = None
    if task.get("state") == "parked" and task["question"] == question["id"]:
        state = task["parkedFrom"]
        move(run, question["task"], state)
    return OpResult({"question": dict(question), "task": question["task"], "state": state})


def _quoted(answer: object) -> None:
    if not isinstance(answer, str) or not answer.strip():
        raise Refusal("no-answer", "this needs the operator's own words")


# --------------------------------------------------------------------------- #
# Choices (L18, L24, L25, L27)
# --------------------------------------------------------------------------- #

CHOICES = ("skip-test", "expect-fix", "skip-hook", "unsigned", "accept-main-change", "accept-inputs", "permission", "budget")
_ACCEPTS = ("accept-main-change", "accept-inputs")
#: What can be decided more than once in a run.
_AGAIN = ("permission", "budget")
_LATER_REASONS = ("fix-limit", "sandbox-refused")


def record_choice(
    run: Run, plan: Plan | None, *, kind: str, name: str | None, scope: str | None, answer: str,
    reason: str | None = None, shown: str | None = None,
) -> None:
    """Append one operator choice to ``record["choices"]``, or refuse it. It cannot know who answered.

    - ``skip-test``: ``name`` is one test id. While the starting check is not done, a test that failed in it
      (reason ``start``, or none). Later, in an attended run, one that failed in any stored result, with the
      reason ``fix-limit`` or ``sandbox-refused``; the fix rounds are not counted here.
    - ``expect-fix``: during the starting check on Codex, a test that failed in it and that ``fixes_tests`` names.
    - ``skip-hook``: scope ``run`` for a hook that ``hooksAtStart["states"]`` has as failed or not tested, or
      ``commit:<task>#<n>`` for the latest attempt of a task or ``commit:<kind>#<n>`` for the next commit of the conductor, in an attended run.
    - ``unsigned``: during the starting check.
    - ``accept-main-change``, ``accept-inputs``: need ``shown``. ``op_choice`` compares and accepts first.
    - ``permission``: another way to approve, for settings of the session that the operator was shown. ``budget``: a new total.
      Neither can be decided in an unattended run that has begun to work.
    """
    _keep(run, _choice(run, plan, kind, name, scope, answer, reason, shown))


def _keep(run: Run, choice: dict) -> None:
    if choice["kind"] in _ACCEPTS and not choice["shown"]:
        raise Refusal("not-shown", f"{choice['kind']} needs the hash of the difference that the operator saw")
    run.record["choices"].append(choice)


def _choice(
    run: Run, plan: Plan | None, kind: str, name: str | None, scope: str | None, answer: str, reason: str | None, shown: str | None
) -> dict:
    """The entry for a choice that every limit allows. Changes nothing."""
    if kind not in CHOICES:
        raise Refusal("bad-choice", f"there is no choice {kind!r}")
    _quoted(answer)
    if reason is not None and kind != "skip-test":
        raise Refusal("bad-choice", f"{kind} takes no reason")
    if scope != "run" and kind != "skip-hook":
        if scope is not None:
            raise Refusal("bad-scope", f"{kind} always holds for the run")
        scope = "run"
    if kind not in _ACCEPTS:
        _refuse_unattended_choice(run)
        same = [choice for choice in run.record["choices"] if (choice["kind"], choice["name"], choice["scope"]) == (kind, name, scope)]
        if same and kind not in _AGAIN:
            raise Refusal("already-chosen", f"{kind} is already recorded for {name or 'this run'}", (name or kind,))
    if kind == "skip-test":
        reason = _skip_reason(run, name, reason)
    elif kind == "expect-fix":
        _check_expect_fix(run, plan, name)
    elif kind == "skip-hook":
        _check_waiver(run, name, scope)
    elif kind == "unsigned" and run.record["startingCheck"]["done"]:
        raise Refusal("start-only", "this is decided during the starting check")
    return {"kind": kind, "name": name, "scope": scope, "reason": reason, "shown": shown, "answer": answer, "at": _stamp(run.deps)}


def _refuse_unattended_choice(run: Run) -> None:
    if not run.record["attended"] and any(task["attempts"] for task in run.record["tasks"].values()):
        raise Refusal("unattended", "this run works unattended; no new skip, waiver or expected-to-fix choice is accepted")


def _refuse_unless_failed(name: str | None, failed: Iterable[str], where: str) -> None:
    """``name`` must be the whole id of a failed test. The base id of a parametrized test is not one."""
    failed = set(failed)
    if name in failed:
        return
    rows = sorted(test for test in failed if name and test.startswith(f"{name}["))
    if rows:
        raise Refusal("parametrized-test", f"{name} has rows, and each is chosen by its own id: {', '.join(rows)}", rows)
    raise Refusal("not-a-failed-test", f"{name!r} is not a test that failed in {where}", (str(name),))


def _skip_reason(run: Run, name: str | None, reason: str | None) -> str:
    check = run.record["startingCheck"]
    if reason in (None, "start"):
        if check["done"]:
            raise Refusal("reason-needed", f"after the starting check a skip needs a reason: {' or '.join(_LATER_REASONS)}")
        _refuse_unless_failed(name, check["failed"], "the starting check")
        return "start"
    if reason not in _LATER_REASONS:
        raise Refusal("bad-reason", f"{reason!r} is not a reason for a skip")
    if not run.record["attended"]:
        raise Refusal("unattended", "a later skip needs an attended run")
    failed = [test for result in results(run) for test, status in (result.get("tests") or {}).items() if status == "failed"]
    _refuse_unless_failed(name, failed, "a stored result")
    return reason


def _check_expect_fix(run: Run, plan: Plan | None, name: str | None) -> None:
    check = run.record["startingCheck"]
    if run.record["host"] != "codex":
        raise Refusal("codex-only", "expect-fix exists only when Codex conducts")
    if check["done"]:
        raise Refusal("start-only", "expect-fix is chosen only during the starting check")
    _refuse_unless_failed(name, check["failed"], "the starting check")
    if plan is None or plan.sha256 != run.record["plan"]["sha256"]:
        raise Refusal("plan-changed", "this is not the plan that start-checks checked")
    if not any(name in tests for tests in plan.fixes_tests.values()):
        raise Refusal("no-fixing-task", f"no task of the plan fixes {name}", (name,))
    if any(choice["kind"] == "skip-test" and choice["name"] == name for choice in run.record["choices"]):
        raise Refusal("already-chosen", f"{name} is already skipped", (name,))


def conductor_commit(run: Run, kind: str) -> str:
    """The name of the next ``freeze``, ``contract`` or ``closeout`` commit: its kind and its place on the integration branch."""
    place = krun_git.git(run.repo, "rev-list", "--count", f"{run.record['start']['commit']}..{run.record['integration']['commit']}").out
    return f"{kind}#{int(place) + 1}"


def _check_waiver(run: Run, name: str | None, scope: str | None) -> None:
    """One waiver covers one hook, in one run or in one commit."""
    states = (run.record["hooksAtStart"] or {}).get("states") or {}
    if name not in states:
        raise Refusal("unknown-hook", f"{name!r} is not a hook of this project", (str(name),))
    if scope == "run":
        if states[name] not in ("failed", "not tested"):
            raise Refusal("hook-not-failed", f"{name} did not fail at the start: {states[name]}", (name,))
        return
    # An unattended run with an attempt takes no waiver at all (_refuse_unattended_choice).
    attempts = {f"commit:{task}#{entry['attempts'][-1]['n']}" for task, entry in run.record["tasks"].items() if entry["attempts"]}
    if scope not in attempts and scope not in {f"commit:{conductor_commit(run, kind)}" for kind in ("freeze", "contract", "closeout")}:
        raise Refusal("bad-scope", "a waiver holds for run, for commit:<task>#<n> with the task's latest attempt, or for the next commit of the "
                      "conductor, as the question named it", (str(scope),))


def op_choice(run: Run, args: Namespace) -> OpResult:
    """``--kind --name --scope --reason --shown --answer``. Accepting also takes over the new state (T12)."""
    plan = saved_plan(run) if args.kind in ("skip-test", "expect-fix") else None
    choice = _choice(run, plan, args.kind, args.name, args.scope, args.answer, args.reason, args.shown)
    if args.kind in _ACCEPTS:
        import krun_fingerprint  # a later module that itself imports this one

        accept = krun_fingerprint.accept_inputs if args.kind == "accept-inputs" else krun_fingerprint.accept_main
        accept(run, args.shown)  # refuses, with the difference, when it is not the one that was shown
    elif args.kind in _AGAIN:
        import krun_permission  # likewise

        if args.kind == "permission":
            krun_permission.accept(run, args.name, args.shown)
        else:
            krun_permission.extend(run, args.name)
    _keep(run, choice)
    return OpResult({"choice": dict(choice)})


# --------------------------------------------------------------------------- #
# Saving files into the record (L5)
# --------------------------------------------------------------------------- #

SAVED_FILES = ("RESULT.json", "understand.md", "closeout.html", "concurrency.json", "telemetry-row.json")


def op_save(run: Run, args: Namespace) -> OpResult:
    """``--name --from F``. Copies one named file into ``<run>``, replacing an earlier copy.

    ``F`` is relative to ``<main>``, or an absolute path in ``<main>`` or the integration worktree, with links
    resolved. No link in it is followed.
    """
    if args.name not in SAVED_FILES:
        raise Refusal("bad-name", f"only these files are saved: {', '.join(SAVED_FILES)}", (str(args.name),))
    source = getattr(args, "from")
    root, rel = _in_project(run, source)
    try:
        data = krun_env.read_in(root, rel)
    except FileNotFoundError:
        raise Refusal("file-missing", f"{source} does not exist", (source,)) from None
    krun_env.write_in(run.dir, args.name, data)
    return OpResult({"saved": args.name, "files": [source]})


def _in_project(run: Run, source: str) -> tuple[Path, str]:
    """The folder of the project that holds ``source``, and the path below it."""
    if not os.path.isabs(source):
        return run.repo, source
    path = Path(os.path.normpath(source))
    for root in (run.record["integration"]["path"], run.repo):
        if root and path.is_relative_to(root):
            return Path(root), str(path.relative_to(root))
    raise Refusal("outside-project", f"{source} lies neither in the project nor in the integration worktree", (source,))
