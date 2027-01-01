"""Tests for krun_record: the record, the mutex, the lock and the task states (plan task T6, DESIGN L5 to L7).

The mutex and the lock are tested with real processes and a real repository.
"""
from __future__ import annotations

import errno
import json
import os
import subprocess
import sys
import time
from argparse import Namespace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import krun_runkit
import pytest
from krun_runkit import RUN_ID, SESSION, attempt, make_run, put_in_state
from krun_testkit import NOW, make_deps, make_repo, plain_git

import krun_env
import krun_plan
import krun_record
from krun_env import Refusal
from krun_record import BadMove, create_run, move, newest_run, open_run

TOOLS = Path(krun_record.__file__).parent
posix_only = pytest.mark.skipif(os.name == "nt", reason="Windows unverified")


class Stop(BaseException):
    """The process ends here."""


def refused(code: str, exit: int = 2):
    return pytest.raises(Refusal, check=lambda refusal: (refusal.code, refusal.exit) == (code, exit))


def stop_at(point: str, times: int = 1):
    seen = []

    def fault(name: str) -> None:
        seen.append(name)
        if seen.count(point) == times:
            raise Stop(point)
    return fault


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return make_repo(tmp_path)


def begin(repo: Path, run_id: str = RUN_ID, host: str = "codex", session: str | None = SESSION, deps=None, **fields) -> krun_record.Run:
    """What ``begin`` does with the record, and nothing else."""
    record = {"runId": run_id, "host": host, "attended": True, **fields}
    with create_run(repo, record, session, deps=deps or make_deps()) as run:
        pass
    return run


def on_disk(run: krun_record.Run) -> dict:
    return json.loads((run.dir / "record.json").read_text(encoding="utf-8"))


def kata(repo: Path) -> Path:
    return repo / ".git" / "kata"


def lock_of(repo: Path, run_id: str = RUN_ID) -> dict:
    return json.loads((kata(repo) / "locks" / f"{run_id}.json").read_text(encoding="utf-8"))


def process(code: str, *args: object) -> subprocess.Popen:
    """A real second process that has ``krun_record`` as ``k``, a ``deps`` that really waits, and its arguments."""
    start = (
        "import sys, time, dataclasses\n"
        f"sys.path[:0] = [{str(TOOLS)!r}, {str(TOOLS / 'tests')!r}]\n"
        "import krun_record as k\nfrom krun_testkit import make_deps\n"
        "deps = make_deps(sleep=time.sleep)\nargs = sys.argv[1:]\n"
    )
    return subprocess.Popen([sys.executable, "-B", "-c", start + code, *map(str, args)], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)


HOLD = "with k.open_run(args[0], args[1], args[2], write=True, op='sweep', deps=deps) as run:\n    print('held', flush=True)\n    time.sleep(60)\n"


# --------------------------------------------------------------------------- #
# The record (L5)
# --------------------------------------------------------------------------- #

#: The shape of record.json, copied from DESIGN L5.
SHAPE = {
    "schema", "runId", "host", "surface", "codexVersion", "codexBuilds", "sessions", "attended", "approval", "scope", "start", "refsAtStart",
    "main", "integration", "plan", "nextPlan", "earlierPlans", "programDirs", "basePythons", "beginAnswers", "pushBlock", "hooksAtStart", "sandbox",
    "startingCheck", "choices", "questions", "tasks", "items", "packages",
}


def test_l5_a_new_record_has_every_field(repo):
    run = begin(repo, approval={"chosen": "automatic"}, surface="cli")
    record = on_disk(run)
    assert set(record) == SHAPE
    assert set(record["approval"]) == {"chosen", "policy", "reviewer", "sandboxMode", "status"}
    assert set(record["start"]) == {"ref", "commit", "lastFetched"}
    assert set(record["main"]) == {"path", "branch", "commit", "files", "uncovered"}
    assert set(record["integration"]) == {"branch", "path", "commit", "check", "checkResult"}
    assert set(record["startingCheck"]) == {"result", "failed", "noTests", "leftovers", "scan", "signing", "done"}
    assert record["approval"]["chosen"] == "automatic" and record["approval"]["policy"] == "unknown"
    assert record["main"]["path"] == str(repo) and record["codexBuilds"] is True and record["surface"] == "cli"
    assert record["integration"]["branch"] == f"kata/{RUN_ID}/integration"
    assert record["sessions"] == [{"id": SESSION, "from": NOW.isoformat()}]
    assert run.dir == kata(repo) / "runs" / RUN_ID
    text = (run.dir / "record.json").read_text(encoding="utf-8")
    assert text == json.dumps(record, sort_keys=True, indent=2) + "\n"


def test_l5_a_wrong_record_is_not_made(repo):
    good = {"runId": RUN_ID, "host": "codex", "attended": True}
    for bad in ({"host": "other"}, {"attended": None}, {"sesions": []}, {"sessions": [{"id": "x"}]}):
        with pytest.raises(ValueError), create_run(repo, {**good, **bad}, SESSION, deps=make_deps()):
            pass
    for run_id in ("a", "A-run", "../x", "a" * 62, "-ab"):
        with refused("bad-run-id"), create_run(repo, {**good, "runId": run_id}, SESSION, deps=make_deps()):
            pass
        with refused("bad-run-id"), open_run(repo, run_id, SESSION, write=False):
            pass
    assert not kata(repo).exists()


def test_l5_run_ids():
    deps = make_deps()
    assert krun_record.new_run_id("example", deps) == "20260102-example-0001"
    assert len(krun_record.new_run_id("a" * 47, deps)) == 61
    for slug in ("", "A", "a b", "a/b", "-a", "a" * 48):
        with refused("bad-slug"):
            krun_record.new_run_id(slug, deps)


def test_l5_a_run_is_saved_at_the_end_and_not_after_an_exception(tmp_path):
    repo, _, made = make_run(tmp_path)
    with open_run(repo, RUN_ID, SESSION, write=True, deps=make_deps()) as run:
        run.record["surface"] = "cli"
    assert on_disk(made)["surface"] == "cli"
    with pytest.raises(krun_env.Question), open_run(repo, RUN_ID, SESSION, write=True, deps=make_deps()) as run:
        run.record["surface"] = "app"
        run.save()
        run.record["surface"] = "exec"
        raise krun_env.Question("copy-size", "Go on?")
    assert on_disk(made)["surface"] == "app"


def test_l5_a_run_opened_for_reading_changes_nothing(tmp_path):
    repo, _, made = make_run(tmp_path)
    before = on_disk(made)
    with open_run(repo, RUN_ID, "another", write=False, deps=make_deps()) as run:
        run.record["surface"] = "cli"
        with pytest.raises(RuntimeError):
            run.save()
    assert on_disk(made) == before


@pytest.mark.parametrize("times", [1, 2])
def test_l5_a_crash_between_two_saves_leaves_a_readable_record(tmp_path, times):
    repo, _, made = make_run(tmp_path)
    deps = make_deps(fault=stop_at("record-saved", times))
    with pytest.raises(Stop), open_run(repo, RUN_ID, SESSION, write=True, deps=deps) as run:
        krun_record.plan_item(run, "worktree", "one", "T1")
        krun_record.set_item(run, 1, "created")
    assert [item["state"] for item in on_disk(made)["items"]] == [["planned"], ["created"]][times - 1]
    with open_run(repo, RUN_ID, SESSION, write=True, deps=make_deps()):
        pass


def test_l5_a_failed_write_keeps_the_old_record(tmp_path, monkeypatch):
    repo, _, made = make_run(tmp_path)
    before = on_disk(made)

    def full(*args):
        raise OSError(errno.ENOSPC, "disk full")
    monkeypatch.setattr("fs_atomic.os.replace", full)
    with pytest.raises(OSError), open_run(repo, RUN_ID, SESSION, write=True, deps=make_deps()) as run:
        run.record["surface"] = "cli"
    assert on_disk(made) == before


@pytest.mark.parametrize("text", [
    "", "{", "[]", f'{{"schema": 1, "runId": "{RUN_ID}"}}', f'{{"schema": 2, "runId": "{RUN_ID}", "sessions": [], "items": []}}',
    '{"schema": 1, "runId": "another-run", "sessions": [], "items": []}',
])
def test_l5_a_damaged_record_is_refused_by_name(tmp_path, text):
    repo, _, made = make_run(tmp_path)
    (made.dir / "record.json").write_text(text, encoding="utf-8")
    for write in (True, False):
        with refused("record-unreadable"), open_run(repo, RUN_ID, SESSION, write=write, deps=make_deps()):
            pass
    with refused("record-unreadable"):
        newest_run(repo)


def test_l5_a_lock_without_a_record_is_named(tmp_path):
    repo, _, made = make_run(tmp_path, host="claude")
    (made.dir / "record.json").unlink()
    with refused("record-unreadable"), open_run(repo, RUN_ID, SESSION, write=True, op="close-old", deps=make_deps()):
        pass
    with refused("record-unreadable"):
        newest_run(repo)
    begin(repo, "run-next", "claude")
    assert made.dir.is_dir()


def test_l5_a_run_that_does_not_exist(repo):
    for write in (True, False):
        with refused("no-run"), open_run(repo, RUN_ID, SESSION, write=write, deps=make_deps()):
            pass
    assert not kata(repo).exists()


def test_l5_config_comes_only_from_the_saved_copy(tmp_path):
    runners = [{"id": "py", "kind": "pytest", "command": "pytest -q"}]
    repo, _, run = make_run(tmp_path, config={"testRunners": runners, "rebuildable": [".turbo"], "modules": ["debug"]})
    (repo / "kata.config").write_text("{}", encoding="utf-8")  # a worker edits the live file
    assert krun_record.config(run) == {"testRunners": runners, "rebuildable": [".turbo"], "modules": ["debug"]}
    saved = run.dir / "inputs" / "kata.config"
    for bad in ("{", "[]", '{"testRunners": 1}', '{"rebuildable": ["a/b"]}', '{"mode": "fast"}'):
        saved.write_text(bad, encoding="utf-8")
        with refused("bad-config"):
            krun_record.config(run)
    saved.unlink()
    assert krun_record.config(run) == {}


def test_l5_newest_run(repo):
    def deps(hour):
        return make_deps(now=lambda: datetime(2026, 1, 2, hour, tzinfo=UTC))
    assert newest_run(repo) is None
    begin(repo, "run-b", "claude", deps=deps(5))
    begin(repo, "run-c", "claude", deps=deps(4))
    assert newest_run(repo).name == "run-b"
    late = begin(repo, "run-a", "claude", deps=deps(6))
    krun_record.release_lock(late)  # a closed run counts
    assert newest_run(repo) == late.dir
    begin(repo, "run-d", "claude", deps=deps(6))
    assert newest_run(repo).name == "run-d"
    begin(repo, "run-e", "claude", deps=deps(1))  # a later session does not make a run newer
    with open_run(repo, "run-e", "new", write=True, op="resume", deps=deps(9)) as run:
        krun_record.move_lock(run, "new")
    assert newest_run(repo).name == "run-d"


def test_l5_items(tmp_path):
    points = []
    repo, _, run = make_run(tmp_path, deps=make_deps(fault=points.append))
    points.clear()
    one = krun_record.plan_item(run, "worktree", "/one", "task T1")
    assert points == ["record-saved", "item-planned"]
    assert on_disk(run)["items"] == [{"id": one, "type": "worktree", "name": "/one", "state": "planned", "why": "task T1"}]
    two = krun_record.plan_item(run, "branch", "b", "task T1")
    assert two == one + 1
    points.clear()
    for state in ("created", "removing", "kept"):
        krun_record.set_item(run, one, state, why=state)
        assert (on_disk(run)["items"][0]["state"], on_disk(run)["items"][0]["why"]) == (state, state)
    krun_record.set_item(run, one, "kept", why="still in use")
    assert points == ["record-saved", "item-created", "record-saved", "remove-started", "record-saved", "record-saved"]
    assert on_disk(run)["items"][0]["why"] == "still in use"
    krun_record.set_item(run, one, "removing")
    krun_record.set_item(run, one, "removed")
    assert on_disk(run)["items"][0]["why"] == "still in use"
    with pytest.raises(ValueError):
        krun_record.plan_item(run, "file", "x", "y")
    with pytest.raises(ValueError):
        krun_record.plan_item(run, "copy", "", "y")
    with pytest.raises(ValueError):
        krun_record.set_item(run, 99, "created")


@pytest.mark.parametrize("old, new", [
    (old, new) for old in krun_record.ITEM_MOVES for new in krun_record.ITEM_MOVES
])
def test_l5_only_made_items_are_removed(tmp_path, old, new):
    allowed = {("planned", "created"), ("planned", "removed"), ("created", "removing"), ("created", "kept"),
               ("removing", "removed"), ("removing", "kept"), ("kept", "removing")}
    _, _, run = make_run(tmp_path, items=[{"id": 1, "type": "copy", "name": "x", "state": old, "why": ""}])
    if old == new or (old, new) in allowed:
        krun_record.set_item(run, 1, new)
        assert on_disk(run)["items"][0]["state"] == new
    else:
        with refused("bad-item-move"):
            krun_record.set_item(run, 1, new)
        assert run.record["items"][0]["state"] == old


def test_l5_results_and_logs(tmp_path):
    _, _, run = make_run(tmp_path)
    assert krun_record.results(run) == []
    assert krun_record.add_result(run, {"level": "task"}, "out \udcff\n") == 1
    assert (run.dir / "results" / "1.log").read_bytes() == b"out \xff\n"
    for number in range(2, 12):
        assert krun_record.add_result(run, {"level": "task"}, "") == number
    assert [result["id"] for result in krun_record.results(run)] == list(range(1, 12))
    (run.dir / "results" / "12.log").write_text("a crash came before the result", encoding="utf-8")
    assert krun_record.add_result(run, {}, "") == 13
    (run.dir / "results" / "3.json").write_text("", encoding="utf-8")
    with refused("record-unreadable"):
        krun_record.results(run)


def test_l18_open_fingerprints(tmp_path):
    _, _, run = make_run(tmp_path)
    assert krun_record.open_fingerprints(run) == []
    folder = run.dir / "fingerprints"
    folder.mkdir()
    for number, state in ((1, "matched"), (2, "open"), (3, "void"), (10, "open")):
        (folder / f"{number}.json").write_text(json.dumps({"id": number, "role": "evaluator", "state": state}), encoding="utf-8")
    assert [found["id"] for found in krun_record.open_fingerprints(run)] == [2, 10]


def test_l5_the_action_log(tmp_path):
    repo, _, made = make_run(tmp_path)
    krun_record.log_action(made, "integrate", Namespace(task="T1", file=Path("a")), ["a.txt"], 0, "c0")
    log = made.dir / "actions.jsonl"
    with log.open("ab") as file:
        file.write(b'{"cut sho')
    with open_run(repo, RUN_ID, "another", write=False, deps=make_deps()) as run:  # a refused call is logged too
        krun_record.log_action(run, "sweep", {}, (), 2)
    lines = log.read_text(encoding="utf-8").splitlines()
    assert json.loads(lines[0]) == {
        "approvalMode": "automatic", "args": {"task": "T1", "file": "a"}, "at": NOW.isoformat(), "commit": "c0", "exit": 0,
        "files": ["a.txt"], "op": "integrate", "session": SESSION,
    }
    assert lines[1] == '{"cut sho'
    assert json.loads(lines[2])["session"] == "another" and json.loads(lines[2])["exit"] == 2
    assert len(lines) == 3


# --------------------------------------------------------------------------- #
# The mutex (L6)
# --------------------------------------------------------------------------- #


def test_l6_two_processes_never_hold_the_mutex_together(tmp_path):
    repo, _, _ = make_run(tmp_path)
    log = tmp_path / "log"
    code = (
        "for _ in range(5):\n"
        "    with k.open_run(args[0], args[1], args[2], write=True, op='sweep', deps=deps) as run:\n"
        "        with open(args[3], 'a') as log: log.write('in\\n')\n"
        "        time.sleep(0.02)\n"
        "        number = run.record['beginAnswers'].get('n', 0)\n"
        "        run.record['beginAnswers']['n'] = number + 1\n"
        "        with open(args[3], 'a') as log: log.write('out\\n')\n"
    )
    both = [process(code, repo, RUN_ID, SESSION, log) for _ in range(3)]
    for one in both:
        assert one.communicate(timeout=60)[1] == ""
    assert log.read_text().split() == ["in", "out"] * 15
    with open_run(repo, RUN_ID, SESSION, write=False) as run:
        assert run.record["beginAnswers"]["n"] == 15


def test_l6_a_waiting_call_names_the_holder_and_a_dead_holder_holds_nothing(tmp_path):
    repo, _, made = make_run(tmp_path)
    holder = process(HOLD, repo, RUN_ID, SESSION)
    try:
        assert holder.stdout.readline().strip() == "held"
        waits = []
        with pytest.raises(Refusal, match="sweep") as caught:
            with open_run(repo, RUN_ID, SESSION, write=True, op="integrate", deps=make_deps(sleep=waits.append)):
                pytest.fail("the mutex was given twice")
        assert (caught.value.code, caught.value.exit, caught.value.items) == ("busy", 2, ("sweep",))
        assert sum(waits) == pytest.approx(60)
        with open_run(repo, RUN_ID, SESSION, write=False):  # reading does not wait
            pass
        holder.kill()
        holder.wait(timeout=10)
        with open_run(repo, RUN_ID, SESSION, write=True, deps=make_deps(sleep=time.sleep)):
            pass
    finally:
        holder.kill()
        holder.communicate()


def test_l6_a_second_call_goes_on_when_the_first_ends(tmp_path):
    repo, _, _ = make_run(tmp_path)
    outer = open_run(repo, RUN_ID, SESSION, write=True, op="sweep", deps=make_deps())
    outer.__enter__()
    waits = []

    def sleep(seconds):
        waits.append(seconds)
        if len(waits) == 3:
            outer.__exit__(None, None, None)
    with open_run(repo, RUN_ID, SESSION, write=True, op="save", deps=make_deps(sleep=sleep)):
        assert len(waits) == 3
        assert (kata(repo) / "mutex").read_text().strip() == "save"  # nothing is left of a longer name
    assert (kata(repo) / "mutex").exists()


def test_l6_a_program_started_during_a_call_does_not_keep_the_mutex(tmp_path):
    repo, _, _ = make_run(tmp_path)
    child = None
    try:
        with open_run(repo, RUN_ID, SESSION, write=True, deps=make_deps()):
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], close_fds=False)
        with open_run(repo, RUN_ID, SESSION, write=True, deps=make_deps()):
            pass
        assert child.poll() is None
    finally:
        child.kill()
        child.wait()


class FakeLocking(SimpleNamespace):
    """What Python's ``msvcrt.locking`` does: one byte at the current position, by file."""

    LK_NBLCK, LK_UNLCK = 2, 0

    def __init__(self, error=errno.EACCES):
        super().__init__(held={}, error=error, positions=set())

    def locking(self, handle, mode, count):
        assert count == 1
        position = os.lseek(handle, 0, os.SEEK_CUR)
        self.positions.add(position)
        place = (os.fstat(handle).st_ino, position)
        if mode == self.LK_UNLCK:
            assert self.held.pop(place) == handle
        elif place in self.held:
            raise OSError(self.error, "locked")
        else:
            self.held[place] = handle


def test_l6_the_windows_mutex(tmp_path, monkeypatch):
    repo, _, _ = make_run(tmp_path)
    locking = FakeLocking()
    monkeypatch.setattr(krun_record, "msvcrt", locking)
    deps = make_deps(os_name="nt")
    with open_run(repo, RUN_ID, SESSION, write=True, op="sweep", deps=deps):
        with pytest.raises(Refusal, match="sweep"), open_run(repo, RUN_ID, SESSION, write=True, deps=deps):
            pass
        assert len(locking.held) == 1
    assert locking.held == {}
    assert min(locking.positions) > 1000  # nobody can read a locked byte there, so the name lies elsewhere
    with open_run(repo, RUN_ID, SESSION, write=True, deps=deps):
        pass


def test_l6_a_file_system_without_locks_is_refused(tmp_path, monkeypatch):
    repo, _, _ = make_run(tmp_path)
    locking = FakeLocking(error=errno.ENOLCK)
    monkeypatch.setattr(krun_record, "msvcrt", locking)
    with open_run(repo, RUN_ID, SESSION, write=True, deps=make_deps(os_name="nt")):
        with refused("mutex-unavailable"), open_run(repo, RUN_ID, SESSION, write=True, deps=make_deps(os_name="nt")):
            pass


@posix_only
def test_l32_git_that_cannot_be_written_leaves_with_exit_4(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root can write everywhere")
    repo, _, _ = make_run(tmp_path)
    kata_refs = repo / ".git" / "refs" / "kata"
    kata_refs.mkdir()
    closed = [kata(repo) / "mutex", kata_refs]
    modes = [path.stat().st_mode for path in closed]
    try:
        closed[0].chmod(0o400)
        with refused("mutex-unavailable"), open_run(repo, RUN_ID, SESSION, write=True, deps=make_deps()):
            pass
        kata_refs.mkdir(exist_ok=True)
        kata_refs.chmod(0o500)
        with refused("git-not-writable", 4), open_run(repo, RUN_ID, SESSION, write=True, deps=make_deps()):
            pass
    finally:
        for path, mode in zip(closed, modes, strict=True):
            path.chmod(mode)
    with open_run(repo, RUN_ID, SESSION, write=True, deps=make_deps()):
        pass


# --------------------------------------------------------------------------- #
# The lock and sessions (L6)
# --------------------------------------------------------------------------- #


def test_l6_session_ids():
    both = {"CODEX_THREAD_ID": "t", "CODEX_SESSION_ID": "s", "CLAUDE_CODE_SESSION_ID": "c"}
    assert krun_record.session_id("codex", both) == "t"
    assert krun_record.session_id("codex", {**both, "CODEX_THREAD_ID": ""}) == "s"
    assert krun_record.session_id("claude", both) == "c"
    assert krun_record.session_id("codex", {"CLAUDE_CODE_SESSION_ID": "c"}) is None
    assert krun_record.session_id("claude", {"CODEX_THREAD_ID": "t"}) is None


def test_l6_the_lock_file(repo):
    begin(repo)
    lock = {"schema": 1, "runId": RUN_ID, "host": "codex", "session": SESSION, "openedAt": NOW.isoformat()}
    assert lock_of(repo) == lock and krun_record.locks(repo) == [lock]


@pytest.mark.parametrize("first, second, allowed", [
    ("codex", "codex", False), ("claude", "codex", False), ("codex", "claude", False), ("claude", "claude", True),
])
def test_l6_which_runs_may_be_open_together(repo, first, second, allowed):
    begin(repo, "run-one", first)
    if allowed:
        begin(repo, "run-two", second)
        assert [lock["runId"] for lock in krun_record.locks(repo)] == ["run-one", "run-two"]
        return
    with pytest.raises(Refusal, match="run-one") as caught:
        begin(repo, "run-two", second)
    assert (caught.value.code, caught.value.items) == ("run-open", ("run-one",))
    assert [path.name for path in (kata(repo) / "runs").iterdir()] == ["run-one"]
    krun_record.release_lock(SimpleNamespace(common=repo / ".git", dir=kata(repo) / "runs" / "run-one"))
    begin(repo, "run-two", second)


def test_l6_no_lock_is_taken_over_because_it_is_old(repo):
    begin(repo, "run-one", deps=make_deps(now=lambda: datetime(1999, 1, 1, tzinfo=UTC)))
    os.utime(kata(repo) / "locks" / "run-one.json", (0, 0))
    with refused("run-open"):
        begin(repo, "run-two")
    with refused("other-session"), open_run(repo, "run-one", "another", write=True, deps=make_deps()):
        pass
    assert lock_of(repo, "run-one")["session"] == SESSION


def test_l6_a_damaged_lock_is_never_left_out(repo):
    begin(repo, "run-one")
    rest = '"session": "s", "openedAt": "2026-01-02T00:00:00+00:00"'
    for text in ("", '{"runId": "run-one", "host": "codex"}', f'{{"runId": "run-two", "host": "codex", {rest}}}',
                 f'{{"runId": "run-one", "host": "other", {rest}}}'):
        (kata(repo) / "locks" / "run-one.json").write_text(text, encoding="utf-8")
        with refused("record-unreadable"):
            krun_record.locks(repo)
        with refused("record-unreadable"):
            begin(repo, "run-two")


def test_a4_3_another_session_is_refused_until_the_lock_moves(tmp_path):
    repo, _, _ = make_run(tmp_path)
    for session in ("session-2", None):
        for op in ("task-start", "close", "answer", "status", ""):
            with refused("other-session"), open_run(repo, RUN_ID, session, write=True, op=op, deps=make_deps()):
                pytest.fail("let in")
        for op in ("resume", "close-old"):
            with open_run(repo, RUN_ID, session, write=True, op=op, deps=make_deps()) as run:
                assert run.session == session
    with open_run(repo, RUN_ID, "session-2", write=True, op="resume", deps=make_deps()) as run:
        krun_record.move_lock(run, "session-2")
    assert lock_of(repo)["session"] == "session-2" and lock_of(repo)["openedAt"] == NOW.isoformat()
    with open_run(repo, RUN_ID, "session-2", write=True, op="task-start", deps=make_deps()) as run:
        assert [session["id"] for session in run.record["sessions"]] == [SESSION, "session-2"]
        krun_record.move_lock(run, "session-2")  # the same session again adds nothing
        assert len(run.record["sessions"]) == 2
    with refused("other-session"), open_run(repo, RUN_ID, SESSION, write=True, op="task-start", deps=make_deps()):
        pass


def test_l6_the_new_session_gets_the_lock_only_after_its_repairs_are_saved(tmp_path):
    repo, _, made = make_run(tmp_path)
    deps = make_deps(fault=stop_at("record-saved"))
    with pytest.raises(Stop), open_run(repo, RUN_ID, "session-2", write=True, op="resume", deps=deps) as run:
        run.record["surface"] = "repaired"
        krun_record.move_lock(run, "session-2")
    assert on_disk(made)["surface"] == "repaired" and lock_of(repo)["session"] == SESSION
    with open_run(repo, RUN_ID, "session-2", write=True, op="resume", deps=make_deps()) as run:
        krun_record.move_lock(run, "session-2")
        assert [session["id"] for session in run.record["sessions"]] == [SESSION, "session-2"]


def test_l6_a_host_without_session_ids(repo):
    begin(repo, session=None)
    with open_run(repo, RUN_ID, None, write=True, deps=make_deps()):
        pass
    with refused("other-session"), open_run(repo, RUN_ID, "session-1", write=True, deps=make_deps()):
        pass


def test_l6_a_closed_run_takes_no_change(tmp_path):
    repo, _, _ = make_run(tmp_path)
    with open_run(repo, RUN_ID, SESSION, write=True, op="close", deps=make_deps()) as run:
        krun_record.release_lock(run)
        krun_record.release_lock(run)
    assert krun_record.locks(repo) == []
    for op in ("task-start", "resume", "close-old"):
        with refused("run-closed"), open_run(repo, RUN_ID, SESSION, write=True, op=op, deps=make_deps()):
            pass
    with open_run(repo, RUN_ID, SESSION, write=False, deps=make_deps()) as run:
        with refused("run-closed"):
            krun_record.move_lock(run, "x")


@pytest.mark.parametrize("hosts, left", [(("codex", "codex"), 1), (("claude", "claude"), 2), (("claude", "codex"), 1)])
def test_b_m4_two_starts_at_once(repo, hosts, left):
    code = (
        "record = {'runId': args[1], 'host': args[2], 'attended': True}\n"
        "try:\n"
        "    with k.create_run(args[0], record, args[1], deps=deps) as run:\n"
        "        time.sleep(0.3)\n"
        "    print('made')\n"
        "except k.Refusal as refusal:\n"
        "    print(refusal.code)\n"
    )
    both = [process(code, repo, f"run-{number}", host) for number, host in enumerate(hosts)]
    outcomes = []
    for one in both:
        out, err = one.communicate(timeout=60)
        assert err == ""
        outcomes.append(out.strip())
    assert sorted(outcomes) == sorted(["made"] * left + ["run-open"] * (2 - left))
    names = {f"run-{number}" for number, outcome in enumerate(outcomes) if outcome == "made"}
    assert {path.name for path in (kata(repo) / "runs").iterdir()} == names
    assert {lock["runId"] for lock in krun_record.locks(repo)} == names


def test_b_m4_the_loser_of_the_same_name_removes_only_its_own(repo):
    begin(repo, "run-one", "claude")
    kept = on_disk(SimpleNamespace(dir=kata(repo) / "runs" / "run-one"))
    with refused("run-exists"):
        begin(repo, "run-one", "claude")
    assert on_disk(SimpleNamespace(dir=kata(repo) / "runs" / "run-one")) == kept
    locks = kata(repo) / "locks"
    (locks / "run-two.json").write_text((locks / "run-one.json").read_text().replace("run-one", "run-two"), encoding="utf-8")
    with refused("run-exists"):
        begin(repo, "run-two", "claude")
    assert [path.name for path in (kata(repo) / "runs").iterdir()] == ["run-one"]
    assert (locks / "run-two.json").exists()


def test_b_m4_a_stop_after_the_folder_leaves_no_run(repo):
    real = begin(repo, "run-real", "claude")
    krun_record.release_lock(real)
    with pytest.raises(Stop):
        begin(repo, "run-dead", deps=make_deps(fault=stop_at("run-folder-made")))
    dead = kata(repo) / "runs" / "run-dead"
    assert dead.is_dir() and krun_record.locks(repo) == []
    assert newest_run(repo) == real.dir
    for write in (True, False):
        with refused("no-run"), open_run(repo, "run-dead", SESSION, write=write, deps=make_deps()):
            pass
    empty = kata(repo) / "runs" / "run-empty"  # a stop before the record was in place
    empty.mkdir()
    (empty / "record.json.x1.kata-tmp").write_text("{", encoding="utf-8")
    begin(repo, "run-next")
    assert {path.name for path in (kata(repo) / "runs").iterdir()} == {"run-real", "run-next"}


def test_b_m4_a_start_removes_no_folder_in_doubt(repo):
    runs = kata(repo) / "runs"
    with_item = begin(repo, "run-item", "claude")
    krun_record.plan_item(with_item, "copy", "x", "y")
    with_item.record["sessions"] = []
    with_item.save()
    krun_record.release_lock(with_item)
    (runs / "run-files").mkdir()
    (runs / "run-files" / "safety").mkdir()
    (runs / "run-damaged").mkdir()
    (runs / "run-damaged" / "record.json").write_text("{", encoding="utf-8")
    (runs / "Not a run").mkdir()
    before = {path.name for path in runs.iterdir()}
    begin(repo, "run-next")
    assert {path.name for path in runs.iterdir()} == before | {"run-next"}


@pytest.mark.parametrize("times", [1, 2])
def test_l6_a_stop_after_the_lock_leaves_the_session_in_it(repo, monkeypatch, times):
    if times == 1:  # the lock is there, the session is not
        real = krun_record._write_json

        def write(path, value):
            real(path, value)
            if path.parent.name == "locks":
                raise Stop
        monkeypatch.setattr(krun_record, "_write_json", write)
        with pytest.raises(Stop):
            begin(repo)
        monkeypatch.undo()
        assert json.loads((kata(repo) / "runs" / RUN_ID / "record.json").read_text())["sessions"] == []
    else:
        with pytest.raises(Stop):
            begin(repo, deps=make_deps(fault=stop_at("record-saved")))
    assert newest_run(repo).name == RUN_ID
    with refused("run-open"):
        begin(repo, "run-next")
    with refused("other-session"), open_run(repo, RUN_ID, "another", write=True, deps=make_deps()):
        pass
    with open_run(repo, RUN_ID, "another", write=True, op="close-old", deps=make_deps()) as run:
        assert run.record["sessions"] == [{"id": SESSION, "from": NOW.isoformat()}]


def test_l6_the_first_session_is_saved_before_begin_goes_on(repo):
    with pytest.raises(Stop), create_run(repo, {"runId": RUN_ID, "host": "codex", "attended": True}, SESSION, deps=make_deps()) as run:
        assert on_disk(run)["sessions"] == [{"id": SESSION, "from": NOW.isoformat()}]
        raise Stop
    assert lock_of(repo)["session"] == SESSION  # a crash of begin leaves a run that close-old can end


def test_l6_a_start_that_fails_is_taken_back(repo):
    with pytest.raises(OSError), create_run(repo, {"runId": RUN_ID, "host": "codex", "attended": True}, SESSION, deps=make_deps()) as run:
        (run.dir / "safety" / "files").mkdir(parents=True)
        item = krun_record.plan_item(run, "branch", "b", "integration")
        with refused("items-left"):
            krun_record.discard(run)
        krun_record.set_item(run, item, "removed")
        krun_record.discard(run)
        raise OSError(errno.ENOSPC, "disk full")
    assert krun_record.locks(repo) == [] and list((kata(repo) / "runs").iterdir()) == []


def test_l6_a_stop_while_taking_back_leaves_no_run(repo, monkeypatch):
    run = begin(repo)
    (run.dir / "safety").mkdir()

    def stop(path):
        raise Stop
    monkeypatch.setattr(krun_record.shutil, "rmtree", stop)
    with pytest.raises(Stop):
        krun_record.discard(run)
    monkeypatch.undo()
    assert run.dir.is_dir() and krun_record.locks(repo) == [] and newest_run(repo) is None
    begin(repo, "run-next")
    assert not run.dir.exists()


# --------------------------------------------------------------------------- #
# Task states (L7)
# --------------------------------------------------------------------------- #

STATES = ("not-started", "running", "parked", "unverified", "verified-uncommitted", "committed", "merged-check-pending",
          "merged-check-failed", "merged-and-checked")

#: Every row of the L7 table, written out. ``parked`` here is a task that was parked from ``unverified``.
ALLOWED = {
    ("not-started", "running"), ("running", "unverified"), ("unverified", "running"), ("unverified", "verified-uncommitted"),
    ("unverified", "committed"), ("verified-uncommitted", "committed"), ("verified-uncommitted", "unverified"), ("committed", "merged-check-pending"),
    ("merged-check-pending", "merged-and-checked"), ("merged-check-pending", "merged-check-failed"),
    ("merged-check-failed", "merged-and-checked"), ("merged-check-failed", "merged-check-failed"),
    ("merged-check-failed", "running"), ("merged-and-checked", "running"),
    ("not-started", "parked"), ("running", "parked"), ("unverified", "parked"), ("verified-uncommitted", "parked"), ("committed", "parked"),
    ("parked", "unverified"),
    ("running", "not-started"), ("parked", "not-started"), ("unverified", "not-started"), ("verified-uncommitted", "not-started"),
    ("committed", "not-started"), ("merged-check-pending", "not-started"), ("merged-check-failed", "not-started"),
    ("merged-and-checked", "not-started"),
}
REPAIR = {"reason": "the check failed", "whileFailed": True}


@pytest.fixture
def run(tmp_path) -> krun_record.Run:
    return make_run(tmp_path).run


def last(run, task="T1") -> dict:
    return run.record["tasks"][task]["attempts"][-1]


def question(run, answer=None, task="T1") -> int:
    number = len(run.record["questions"]) + 1
    run.record["questions"].append({"id": number, "scope": "task", "task": task, "text": "?", "options": [], "answer": answer})
    return number


def test_a4_6_the_nine_states():
    assert set(krun_record.STATES) == set(STATES) and len(krun_record.STATES) == 9


@pytest.mark.parametrize("old", STATES)
@pytest.mark.parametrize("new", STATES)
def test_a4_6_every_move(run, old, new):
    """All conditions of a move are met here, so only the table decides."""
    if old == "parked":
        put_in_state(run, "T1", "unverified")
        krun_record.ask(run, "task", "?", task="T1")
        run.record["questions"][-1]["answer"] = "yes"
    else:
        put_in_state(run, "T1", old)
    if new == "parked":
        question(run)
    if old != "not-started":
        last(run)["stop"] = "confirmed"
    given = None
    if new == "running":
        given = attempt(run, repair=REPAIR if old.startswith("merged-") else None)
    before = json.dumps(run.record, sort_keys=True)
    if (old, new) in ALLOWED:
        move(run, "T1", new, attempt=given)
        assert krun_record.task_state(run, "T1") == new
        return
    with pytest.raises(BadMove) as caught:
        move(run, "T1", new, attempt=given)
    assert caught.value.exit == 2 and caught.value.items == ("T1",)
    assert json.dumps(run.record, sort_keys=True) == before


def test_a4_6_unknown_states_and_names(run):
    with pytest.raises(BadMove):
        move(run, "T1", "done")
    for name in ("../T1", "integration", "", "T1-attempt2"):
        with refused("bad-task"):
            move(run, name, "running", attempt=attempt(run))
    assert run.record["tasks"] == {}
    assert krun_record.task_state(run, "T9") == "not-started"


def test_l7_the_worker_goes_on_after_a_refused_commit(run):
    """AM-45: a hook refuses the commit after the check passed. The same attempt goes on, in the same session."""
    put_in_state(run, "T1", "verified-uncommitted")
    with pytest.raises(BadMove):
        move(run, "T1", "running")
    move(run, "T1", "unverified")
    move(run, "T1", "running")
    assert krun_record.task_state(run, "T1") == "running" and len(run.record["tasks"]["T1"]["attempts"]) == 1


def test_l7_a_start_makes_a_numbered_attempt(run):
    with pytest.raises(BadMove, match="new attempt"):
        move(run, "T1", "running")
    move(run, "T1", "running", attempt=attempt(run))
    assert run.record["tasks"]["T1"]["attempts"] == [{
        "n": 1, "branch": f"kata/{RUN_ID}/task/T1", "path": str(run.repo / ".kata" / "worktrees" / RUN_ID / "T1"),
        "base": run.record["start"]["commit"], "session": SESSION, "worker": "codex-native", "repair": None, "tip": None,
        "tree": None, "result": None, "mergedAs": None, "stop": "none",
    }]
    for bad in ({"n": 5}, {"branch": ""}, {"wroker": "x"}, {"repair": {"reason": " ", "whileFailed": True}}, {"repair": {"reason": "x"}}):
        run.record["tasks"]["T2"] = {"state": "merged-and-checked", "attempts": []}
        with pytest.raises(ValueError):
            move(run, "T2", "running", attempt={**attempt(run, "T2", repair=REPAIR), **bad})
        assert run.record["tasks"]["T2"] == {"state": "merged-and-checked", "attempts": []}


def test_l7_the_same_worker_goes_on(run):
    put_in_state(run, "T1", "unverified")
    last(run)["stop"] = "confirmed"
    move(run, "T1", "running")
    assert len(run.record["tasks"]["T1"]["attempts"]) == 1
    assert last(run)["stop"] == "none"  # it works again, so the earlier stop must not allow a second worker
    move(run, "T1", "unverified")
    with pytest.raises(BadMove, match="not settled"):
        move(run, "T1", "running", attempt=attempt(run))
    run.record["sessions"].append({"id": "session-2", "from": NOW.isoformat()})
    with pytest.raises(BadMove, match="another session"):
        move(run, "T1", "running")


@pytest.mark.parametrize("stop, settled", [
    ("none", False), ("reported", False), ("unconfirmed", False), ("confirmed", True), ("host-confirmed", True), ("operator-stated", True),
])
def test_l7_a_new_attempt_needs_a_settled_stop(run, stop, settled):
    put_in_state(run, "T1", "unverified")
    last(run)["stop"] = stop
    first = dict(last(run))
    if not settled:
        with pytest.raises(BadMove, match="not settled"):
            move(run, "T1", "running", attempt=attempt(run))
        return
    move(run, "T1", "running", attempt=attempt(run))
    attempts = run.record["tasks"]["T1"]["attempts"]
    assert [entry["n"] for entry in attempts] == [1, 2] and attempts[0] == first


@pytest.mark.parametrize("state", ["merged-check-failed", "merged-and-checked"])
def test_l7_merged_work_is_only_repaired(run, state):
    put_in_state(run, "T1", state)
    last(run)["mergedAs"] = "sha"
    for given in (None, attempt(run)):
        with pytest.raises(BadMove):
            move(run, "T1", "running", attempt=given)
    move(run, "T1", "running", attempt=attempt(run, repair=REPAIR))
    attempts = run.record["tasks"]["T1"]["attempts"]
    assert attempts[0]["mergedAs"] == "sha" and attempts[1]["repair"] == REPAIR
    move(run, "T1", "unverified")
    last(run)["stop"] = "confirmed"
    with pytest.raises(BadMove, match="repair"):  # the retry of a repair is a repair
        move(run, "T1", "running", attempt=attempt(run))
    move(run, "T1", "running", attempt=attempt(run, repair={"reason": "again", "whileFailed": False}))
    assert last(run)["n"] == 3


def test_l7_nothing_to_repair_before_a_merge(run):
    with pytest.raises(BadMove, match="no merged work"):
        move(run, "T1", "running", attempt=attempt(run, repair=REPAIR))


@pytest.mark.parametrize("state", ["not-started", "running", "unverified", "verified-uncommitted", "committed"])
def test_l7_a_parked_task_goes_back_to_where_it_was(run, state):
    put_in_state(run, "T1", state)
    with pytest.raises(BadMove, match="no open question"):
        move(run, "T1", "parked")
    question(run, task="T2")
    question(run, answer="an old one")
    with pytest.raises(BadMove, match="no open question"):
        move(run, "T1", "parked")
    number = question(run)
    move(run, "T1", "parked")
    entry = run.record["tasks"]["T1"]
    assert (entry["parkedFrom"], entry["question"]) == (state, number)
    for other in STATES:
        if other not in (state, "not-started"):
            with pytest.raises(BadMove):
                move(run, "T1", other)
    with pytest.raises(BadMove, match="not answered"):
        move(run, "T1", state)
    run.record["questions"][-1]["answer"] = "yes"
    with pytest.raises(BadMove):
        move(run, "T1", state, attempt=attempt(run))
    move(run, "T1", state)
    assert krun_record.task_state(run, "T1") == state
    assert "parkedFrom" not in entry and "question" not in entry


def test_l7_a_running_worker_is_stopped_before_its_task_is_reset(run):
    put_in_state(run, "T1", "running")
    with pytest.raises(BadMove, match="stopped first"):
        move(run, "T1", "not-started")
    question(run)
    move(run, "T1", "parked")
    with pytest.raises(BadMove, match="stopped first"):
        move(run, "T1", "not-started")
    last(run)["stop"] = "confirmed"
    move(run, "T1", "not-started")
    assert len(run.record["tasks"]["T1"]["attempts"]) == 1  # what was done stays recorded
    move(run, "T1", "running", attempt=attempt(run))
    assert last(run)["n"] == 2


def test_l7_only_a_start_takes_an_attempt(run):
    put_in_state(run, "T1", "running")
    with pytest.raises(BadMove, match="only a start"):
        move(run, "T1", "unverified", attempt=attempt(run))


def test_l8_the_saved_plan_must_be_the_checked_one(run):
    assert krun_record.saved_plan(run) == krun_plan.load_plan(run.repo, run.record["plan"]["commit"], krun_runkit.PLAN_PATH)
    copy = run.dir / "inputs" / "PLAN.md"
    copy.write_text(krun_runkit.plan_text({"T1": ["other.txt"]}), encoding="utf-8")
    with refused("plan-changed"):
        krun_record.saved_plan(run)
    copy.write_text(krun_runkit.plan_text({"T1": {"ownership": ["a.txt"], "verify": []}}), encoding="utf-8")
    with refused("plan-invalid"):  # Codex builds, so every task needs its check
        krun_record.saved_plan(run)
    copy.unlink()
    with refused("no-plan"):
        krun_record.saved_plan(run)


def test_runkit_the_integration_worktree(tmp_path):
    repo, commit, run = make_run(tmp_path, worktree=True, host="claude", codexBuilds=False)
    path = Path(run.record["integration"]["path"])
    assert plain_git(path, "rev-parse", "HEAD") == commit and plain_git(repo, "status", "--porcelain") == ""
    assert [item["state"] for item in on_disk(run)["items"]] == ["created", "created"]
    assert on_disk(run) == run.record and run.record["codexBuilds"] is False
