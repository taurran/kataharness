"""Tests for krun_process and krun_launch (DESIGN L36): real background programs, and fakes for every doubt."""
from __future__ import annotations

import ast
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import krun_env
import krun_process
from krun_process import CannotInspect, Entry, Process, find_elsewhere, find_users, stop_status

TOOLS = Path(__file__).resolve().parent.parent
LAUNCHER = TOOLS / "krun_launch.py"
START = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
WORKTREE = "/work/main/.kata/worktrees/run/T1"
CAN_INSPECT = krun_process.can_inspect
real = pytest.mark.skipif(not CAN_INSPECT(), reason="Windows unverified")
posix = pytest.mark.skipif(os.name == "nt", reason="Windows unverified")

#: A program that says it is ready and then waits until it is stopped.
WAIT = "import sys, time; print('ready', flush=True); time.sleep(120)"


# --------------------------------------------------------------------------- #
# Real programs
# --------------------------------------------------------------------------- #


@pytest.fixture
def worktree(tmp_path: Path) -> Path:
    folder = Path(os.path.realpath(tmp_path)) / "main" / ".kata" / "worktrees" / "run" / "T1"
    (folder / "src").mkdir(parents=True)
    (folder / ".git").write_text("gitdir: nowhere\n")
    return folder


@pytest.fixture
def start() -> Iterator[Callable[..., subprocess.Popen]]:
    """Start a real program and wait until it is ready. Each one is stopped by its process id at the end."""
    started: list[subprocess.Popen] = []

    def begin(argv: list[str], cwd: Path | str = "/", **env: str) -> subprocess.Popen:
        program = subprocess.Popen(argv, cwd=cwd, env={**os.environ, **env}, stdout=subprocess.PIPE, text=True)
        started.append(program)
        assert program.stdout.readline() == "ready\n"
        return program
    yield begin
    for program in started:
        program.kill()
        program.wait()
        program.stdout.close()


@pytest.fixture
def family(monkeypatch) -> None:
    """Keep only this test's own programs and parents in the real lists.

    Other programs of this machine may start and end without a pause, which makes the true answer ``unconfirmed``.
    """
    def only_family(table):
        def filtered():
            listed = table()
            by_pid = {entry.pid: entry for entry in listed}

            def line(pid: int) -> set[int]:
                found: set[int] = set()
                while pid in by_pid and pid not in found:
                    found.add(pid)
                    pid = by_pid[pid].parent
                return found
            own = line(os.getpid())
            return {entry: mine for entry, mine in listed.items() if entry.pid in own or os.getpid() in line(entry.pid)}
        return filtered
    for name in ("_mac_table", "_linux_table"):
        monkeypatch.setattr(krun_process, name, only_family(getattr(krun_process, name)))


def now() -> str:
    return datetime.now(UTC).isoformat()


@real
def test_a7_1_a_program_is_found_by_its_working_folder(worktree, start, family):
    program = start([sys.executable, "-c", WAIT], cwd=worktree / "src")
    found = find_users(worktree, [])
    assert [(process.pid, process.why) for process in found] == [(program.pid, "its working folder is there")]
    assert "time.sleep(120)" in found[0].command
    assert abs(datetime.fromisoformat(found[0].started_at) - datetime.now(UTC)) < timedelta(minutes=1)
    assert stop_status(worktree, turn_ended=True, launched=[]) == ("unconfirmed", found)


@real
def test_a7_1_a_program_is_found_by_an_open_file(worktree, start, family):
    (worktree / "out é.log").write_text("")
    code = "import os; kept = open(os.environ['KATA_TEST_FILE'], 'a'); " + WAIT
    program = start([sys.executable, "-c", code], KATA_TEST_FILE=str(worktree / "out é.log"))
    assert [(process.pid, process.why) for process in find_users(worktree, [])] == [(program.pid, "it has a file open there")]


@real
def test_a7_1_a_program_is_found_by_its_command_line(worktree, start, family):
    program = start([sys.executable, "-c", WAIT, f"--root={worktree}"])
    assert [(process.pid, process.why) for process in find_users(worktree, [])] == [(program.pid, "its command line names it")]


@real
def test_a7_1_a_program_is_found_in_the_whole_list_of_this_machine(worktree, start, monkeypatch):
    monkeypatch.setattr(krun_process, "SETTLE", 2.0)
    program = start([sys.executable, "-c", WAIT], cwd=worktree)
    assert [process.pid for process in find_users(worktree, [])] == [program.pid]


@real
def test_a7_1_a_program_is_found_after_its_folder_was_deleted(worktree, start, family):
    program = start([sys.executable, "-c", WAIT], cwd=worktree / "src")
    (worktree / "src").rmdir()
    assert [process.pid for process in find_users(worktree, [])] == [program.pid]


@real
def test_a7_1_confirmed_only_after_the_program_ended(worktree, start, family):
    begun = now()
    program = start([sys.executable, "-c", WAIT], cwd=worktree)
    assert stop_status(worktree, turn_ended=True, launched=[], since=begun)[0] == "unconfirmed"
    program.kill()
    program.wait()
    assert stop_status(worktree, turn_ended=True, launched=[], since=begun) == ("confirmed", [])
    assert stop_status(worktree, turn_ended=False, launched=[], since=begun) == ("unconfirmed", [])


@real
def test_a7_1_a_program_in_a_neighbour_worktree_is_not_a_user(worktree, start, family):
    neighbour = worktree.parent / "T1-attempt2"
    neighbour.mkdir()
    program = start([sys.executable, "-c", WAIT, str(neighbour)], cwd=neighbour)
    assert find_users(worktree, [], since=now()) == []
    main = worktree.parents[3]
    assert [process.pid for process in find_elsewhere(main, worktree)] == [program.pid]
    assert find_elsewhere(main, neighbour) == []


@real
def test_a7_1_a_launched_program_that_left_the_worktree_is_found_by_its_record(worktree, start, family):
    code = "import os; os.chdir('/'); " + WAIT
    launcher = start([sys.executable, "-B", str(LAUNCHER), "--", sys.executable, "-c", code], cwd=worktree / "src")
    records = krun_process.read_launched(worktree)
    assert len(records) == 1 and records[0]["pid"] != launcher.pid
    found = {process.pid: process.why for process in find_users(worktree, records)}
    assert found == {launcher.pid: "its working folder is there", records[0]["pid"]: "it was started with the launcher"}
    assert set(found) == {launcher.pid, records[0]["pid"]}
    # A7.2: the same process id with another start time is another program
    reused = {**records[0], "startedAt": "2026-01-02T03:04:05+00:00"}
    assert [process.pid for process in find_users(worktree, [reused])] == [launcher.pid]
    launcher.send_signal(signal.SIGTERM)  # the launcher hands it on and ends with the program
    assert launcher.wait(timeout=30) == 128 + signal.SIGTERM
    assert find_users(worktree, records, since=now()) == []


@real
def test_a7_3_a_real_list_that_takes_too_long_is_unconfirmed(worktree, monkeypatch):
    monkeypatch.setattr(krun_process, "TIMEOUT", 0.3)
    monkeypatch.setattr(krun_process, "_PS", ("/bin/sleep", "20"))
    monkeypatch.setattr(krun_process, "list_processes", lambda: krun_process._settled(krun_process._mac_table, krun_process._mac_inspect))
    status, found = stop_status(worktree, turn_ended=True, launched=[])
    assert status == "unconfirmed" and found[0].pid == 0 and "longer than" in found[0].why


# --------------------------------------------------------------------------- #
# Decisions, with a made-up list
# --------------------------------------------------------------------------- #


def entry(pid: int, command: str = "node server.js", *, parent: int = 1, at: datetime = START, cwd: str | None = "/", **more) -> Entry:
    return Entry(pid, parent, at, command, cwd, **more)


ME = entry(os.getpid(), "python krun.py", parent=70_000_001)
PARENT = entry(70_000_001, f"codex {WORKTREE}", parent=70_000_002, cwd=WORKTREE)
GRANDPARENT = entry(70_000_002, "codex", cwd=WORKTREE)


def lister(*entries: Entry) -> Callable[[], list[Entry]]:
    return lambda: [ME, PARENT, GRANDPARENT, *entries]


def why(one: Entry, folder: str = WORKTREE) -> str | None:
    found = find_users(folder, [], lister=lister(one))
    return found[0].why if found else None


@pytest.fixture(autouse=True)
def _inspectable(monkeypatch):
    """The decisions are the same on every system, so they are also tested where the real lists do not exist."""
    monkeypatch.setattr(krun_process, "can_inspect", lambda: True)


def test_l36_the_command_itself_and_its_parents_are_left_out():
    assert find_users(WORKTREE, [], lister=lister()) == []
    child_of_parent = entry(5, parent=PARENT.pid, cwd=WORKTREE)
    assert [process.pid for process in find_users(WORKTREE, [], lister=lister(child_of_parent))] == [5]


def test_l36_parents_that_name_each_other_do_not_hang():
    loop = [entry(os.getpid(), parent=2), entry(2, parent=3), entry(3, parent=2), entry(4, cwd=WORKTREE)]
    assert [process.pid for process in find_users(WORKTREE, [], lister=lambda: loop)] == [4]


@pytest.mark.parametrize("cwd", [
    WORKTREE, f"{WORKTREE}/src", f"{WORKTREE} (deleted)", WORKTREE.upper(), f"/System/Volumes/Data{WORKTREE}",
])
def test_a7_1_working_folders_inside(cwd):
    assert why(entry(5, cwd=cwd)) == "its working folder is there"


@pytest.mark.parametrize("cwd", ["/", "/work/main", "/work/main/.kata/worktrees/run", f"{WORKTREE}0", f"{WORKTREE}-attempt2"])
def test_a7_1_working_folders_outside(cwd):
    assert why(entry(5, cwd=cwd)) is None


@pytest.mark.parametrize(("command", "cwd"), [
    (f"node {WORKTREE}", "/"), (f"node {WORKTREE}/src/a.js", "/"), (f"sh -c \"cd '{WORKTREE}' && x\"", "/"),
    (f"tool --root={WORKTREE}:/other", "/"), (f"echo {WORKTREE}.", "/"), (f"node {WORKTREE.lower()}", "/"),
    ("node .kata/worktrees/run/T1/server.js", "/work/main"), ("node ./.kata/worktrees/run/T1", "/work/main"),
    ("node ../T1/server.js", "/work/main/.kata/worktrees/run/T2"), ("node T1/server.js", "/work/main/.kata/worktrees/run"),
])
def test_a7_1_command_lines_that_name_the_worktree(command, cwd):
    assert why(entry(5, command, cwd=cwd)) == "its command line names it"


@pytest.mark.parametrize(("command", "cwd"), [
    (f"node {WORKTREE}0/a.js", "/"), (f"node {WORKTREE}-attempt2", "/"), (f"node {WORKTREE}.old", "/"),
    ("node .kata/worktrees/run/T10", "/work/main"), ("node server.js", "/work/main/.kata/worktrees/run"),
    ("node .kata/worktrees/run/T1", "/another"), ("node AT1", "/work/main/.kata/worktrees/run"),
])
def test_a7_1_command_lines_that_name_something_else(command, cwd):
    assert why(entry(5, command, cwd=cwd)) is None


def test_a7_1_macos_short_names_are_the_same_folder():
    assert why(entry(5, cwd="/private/tmp/x/T1"), "/tmp/x/T1")
    assert why(entry(5, "node /tmp/x/T1/a", cwd="/"), "/private/tmp/x/T1")
    assert why(entry(5, cwd="/private/tmpfiles/T1"), "/tmpfiles/T1") is None


def test_a7_1_unicode_forms_are_the_same_folder():
    assert why(entry(5, cwd="/work/e\u0301/T1"), "/work/\u00e9/T1")


@posix
def test_a7_1_a_worktree_given_through_a_link_is_the_same_folder(tmp_path):
    target = Path(os.path.realpath(tmp_path)) / "target"
    target.mkdir()
    (tmp_path / "link").symlink_to(target)
    assert why(entry(5, cwd=str(target / "src")), str(tmp_path / "link"))


def test_a7_1_every_reason_is_given():
    one = entry(5, f"node {WORKTREE}", cwd=WORKTREE, files=("/x", f"{WORKTREE}/a"))
    record = {"pid": 5, "startedAt": START.isoformat(), "argv": ["node"]}
    [found] = find_users(WORKTREE, [record], lister=lister(one))
    assert found == Process(
        5, START.isoformat(), f"node {WORKTREE}",
        "its working folder is there; it has a file open there; its command line names it; it was started with the launcher",
    )


@pytest.mark.parametrize(("pid", "seconds", "matched"), [
    (5, 0, True), (5, 3, True), (5, -3, True), (5, 60, False), (5, -60, False), (6, 0, False), (2, 0, True),
])
def test_a7_2_a_launch_is_matched_by_id_and_start_time(pid, seconds, matched):
    record = {"pid": pid, "startedAt": (START + timedelta(seconds=seconds)).isoformat(), "argv": ["node"]}
    found = find_users(WORKTREE, [record], lister=lister(entry(5, inner_pids=(5, 2))))
    assert bool(found) is matched


def test_a7_2_another_time_zone_is_the_same_time():
    record = {"pid": 5, "startedAt": "2026-01-02T05:04:05+02:00"}
    assert find_users(WORKTREE, [record], lister=lister(entry(5)))


def test_a7_1_programs_elsewhere_in_main_are_listed_apart():
    here, there = entry(5, cwd=WORKTREE), entry(6, cwd="/work/main/web")
    listing = lister(here, there, entry(7, cwd="/other"))
    assert [process.pid for process in find_users(WORKTREE, [], lister=listing)] == [5]
    assert [process.pid for process in find_elsewhere("/work/main", WORKTREE, lister=listing)] == [6]
    assert stop_status(WORKTREE, turn_ended=True, launched=[], lister=lister(there)) == ("confirmed", [])


# --------------------------------------------------------------------------- #
# Every doubt is "unconfirmed"
# --------------------------------------------------------------------------- #


def doubt(**more) -> str:
    """The reason of a check that could not be made. ``find_users`` must refuse in the same case."""
    values = {"launched": [], "lister": lister(), **more}
    status, found = stop_status(WORKTREE, turn_ended=True, **values)
    assert status == "unconfirmed" and [process.pid for process in found] == [0]
    return found[0].why


def test_a7_3_confirmed_needs_an_ended_turn_and_an_empty_result():
    assert stop_status(WORKTREE, turn_ended=True, launched=[], lister=lister()) == ("confirmed", [])
    for ended in (False, None, "yes", 1):
        assert stop_status(WORKTREE, turn_ended=ended, launched=[], lister=lister()) == ("unconfirmed", [])
    status, found = stop_status(WORKTREE, turn_ended=True, launched=[], lister=lister(entry(5, cwd=WORKTREE)))
    assert status == "unconfirmed" and found[0].pid == 5


@pytest.mark.parametrize("error", [OSError("no"), krun_env.Refusal("x", "no"), RuntimeError("no"), StopIteration("no")])
def test_a7_3_a_failed_search_is_unconfirmed_with_the_reason(error):
    def broken():
        raise error
    assert "no" in doubt(lister=broken)


def test_a7_3_a_list_without_this_command_is_incomplete():
    assert "incomplete" in doubt(lister=lambda: [])
    assert "incomplete" in doubt(lister=lambda: [entry(5)])
    assert "incomplete" in doubt(lister=lambda: [entry(os.getpid(), inspected=False)])


def test_a7_3_false_can_inspect_is_unconfirmed_and_asks_nothing(monkeypatch):
    monkeypatch.setattr(krun_process, "can_inspect", lambda: False)
    monkeypatch.setattr(krun_process, "list_processes", lambda: pytest.fail("the system was asked"))
    assert "does not show" in doubt(lister=None)
    assert "does not show" in doubt()  # also when somebody hands in a list
    with pytest.raises(CannotInspect):
        find_users(WORKTREE, [])


def test_a7_3_can_inspect_by_system():
    assert [CAN_INSPECT(name) for name in ("darwin", "linux", "win32", "cygwin", "freebsd14")] == [True, True, False, False, False]


def test_a7_3_a_program_that_cannot_be_inspected_is_a_doubt():
    hidden = entry(5, "/usr/bin/agent --x", cwd=None, inspected=False)
    assert "agent (5, started by 1)" in doubt(lister=lister(hidden))
    assert "agent" in doubt(lister=lister(hidden), since=(START - timedelta(hours=1)).isoformat())
    assert "agent" in doubt(lister=lister(hidden), since=(START + timedelta(seconds=1)).isoformat())
    older = {"since": (START + timedelta(hours=1)).isoformat()}
    assert stop_status(WORKTREE, turn_ended=True, launched=[], lister=lister(hidden), **older) == ("confirmed", [])
    named = entry(5, f"agent {WORKTREE}", cwd=None, inspected=False)
    assert why(named) == "its command line names it"
    assert [process.pid for process in find_users(WORKTREE, [], lister=lister(named), **older)] == [5]


def test_a7_3_what_was_found_is_named_also_beside_a_doubt():
    listing = lister(entry(5, cwd=None, inspected=False), entry(6, cwd=WORKTREE))
    status, found = stop_status(WORKTREE, turn_ended=True, launched=[], lister=listing)
    assert status == "unconfirmed" and [process.pid for process in found] == [6]


@pytest.mark.parametrize("record", [
    {}, {"pid": 5}, {"startedAt": START.isoformat()}, {"pid": "5", "startedAt": START.isoformat()}, {"pid": True, "startedAt": START.isoformat()},
    {"pid": 0, "startedAt": START.isoformat()}, {"pid": 5, "startedAt": "2026-01-02T03:04:05"}, {"pid": 5, "startedAt": "soon"},
    {"pid": 5, "startedAt": None}, "text", {"file": "x", "problem": "bad"},
])
def test_a7_3_a_launcher_record_that_says_nothing_is_a_doubt(record):
    assert doubt(launched=[record])


@pytest.mark.parametrize("since", ["", "2026-01-02T03:04:05", "x"])
def test_a7_3_a_wrong_since_is_a_doubt(since):
    assert "not a time" in doubt(since=since)


@pytest.mark.parametrize("folder", ["", "relative/T1", "/", "/work/a\nb"])
def test_a7_3_a_folder_that_cannot_be_compared_is_a_doubt(folder):
    status, found = stop_status(folder, turn_ended=True, launched=[], lister=lister())
    assert status == "unconfirmed" and found[0].pid == 0


# --------------------------------------------------------------------------- #
# Listing
# --------------------------------------------------------------------------- #


def settle(tables: list[dict[Entry, bool]], answers: dict[int, tuple], **more) -> tuple[list[Entry], list[list[int]]]:
    asked = []

    def inspect(pids):
        asked.append(pids)
        return {pid: answers[pid] for pid in pids if pid in answers}
    last = tables[-1]
    waiting = iter(tables)
    return krun_process._settled(lambda: next(waiting, last), inspect, **more), asked


def bare(pid: int, command: str = "x", **more) -> Entry:
    return entry(pid, command, cwd=None, **more)


def test_l36_a_program_that_starts_during_the_listing_is_inspected_too():
    first, second = bare(5), bare(6)
    listing, asked = settle([{first: True}, {second: True}], {5: ("/", ()), 6: (WORKTREE, ("/f",))})
    assert asked == [[5], [6]]
    assert listing == [entry(6, "x", cwd=WORKTREE, files=("/f",))]


def test_l36_a_reused_process_id_is_inspected_again():
    old, new = bare(5), bare(5, at=START + timedelta(seconds=9))
    listing, asked = settle([{old: True}, {new: True}], {5: ("/", ())})
    assert asked == [[5], [5]] and listing[0].started_at == new.started_at


def test_l36_a_program_that_gives_no_answer_is_marked_and_others_are_not_asked():
    listing, asked = settle([{bare(5): True, bare(6): False}], {})
    assert asked == [[5]] * krun_process.TRIES
    assert [(one.pid, one.inspected) for one in listing] == [(5, False), (6, True)]


def test_l36_a_program_without_a_command_line_is_not_inspected():
    listing, _ = settle([{bare(5, "(node)"): True, bare(6, "[node]"): True}], {5: ("/", ()), 6: ("/", ())})
    assert [one.inspected for one in listing] == [False, False]


def test_l36_programs_that_start_without_a_pause_end_in_a_doubt():
    ticks = iter(range(1000))
    numbers = iter(range(100, 10_000))
    listing = krun_process._settled(lambda: {bare(next(numbers)): True}, lambda pids: {pid: ("/", ()) for pid in pids}, clock=lambda: next(ticks))
    assert [one.inspected for one in listing] == [False]


def fake_ask(monkeypatch, out: str, exit: int = 0, timed_out: bool = False) -> None:
    monkeypatch.setattr(krun_env, "run", lambda argv, **more: krun_env.Completed(tuple(argv), exit, out, "", timed_out))


def test_macos_list(monkeypatch):
    monkeypatch.setattr(krun_process.os, "geteuid", lambda: 501, raising=False)
    listing_itself = " ".join(krun_process._PS)
    fake_ask(monkeypatch, "\n".join([
        "    1     0     0 Ss   Fri Jan  2 03:04:05 2026     /sbin/launchd",
        "   20     1   501 S+   Fri Jan  2 03:04:06 2026     node a  b",
        "   21     1   501 Z    Fri Jan  2 03:04:06 2026     <defunct>",
        f"   22 {os.getpid()}   501 R    Fri Jan  2 03:04:06 2026     {listing_itself}",
        f"   23     1   501 R    Fri Jan  2 03:04:06 2026     {listing_itself}",
    ]))
    assert krun_process._mac_table() == {
        bare(1, "/sbin/launchd", parent=0): False,
        bare(20, "node a  b", at=START + timedelta(seconds=1)): True,
        bare(23, listing_itself, at=START + timedelta(seconds=1)): True,
    }


@pytest.mark.parametrize("answer", [
    {"out": "", "exit": 1}, {"out": "garbage"}, {"out": "", "timed_out": True, "exit": 124},
])
def test_a7_3_a_failed_macos_list_is_a_doubt(monkeypatch, answer):
    monkeypatch.setattr(krun_process.os, "geteuid", lambda: 501, raising=False)
    fake_ask(monkeypatch, **answer)
    with pytest.raises(CannotInspect):
        krun_process._mac_table()


def test_macos_files(monkeypatch):
    fake_ask(monkeypatch, "\n".join([
        "p20", "fcwd", "n/work/a\\\\b\\x20c", "ftxt", "n/bin/node", "f3", "n/work/tab\\there", "f4", "n->0x123", "f5", "n*:80",
        "p21", "fcwd", "nunknown (Operation not permitted)", "f1", "n/dev/null",
        "p22", "f1", "n/dev/null",
    ]), exit=1)
    assert krun_process._mac_inspect([20, 21, 22, 23]) == {20: ("/work/a\\b c", ("/bin/node", "/work/tab\there"))}


def test_a7_3_a_macos_file_search_that_takes_too_long_is_a_doubt(monkeypatch):
    fake_ask(monkeypatch, "p20\nfcwd\nn/\n", exit=124, timed_out=True)
    with pytest.raises(CannotInspect, match="lsof took longer"):
        krun_process._mac_inspect([20])


@pytest.fixture
def proc(tmp_path: Path, monkeypatch) -> Path:
    """A made-up ``/proc`` with one ordinary program, 20."""
    monkeypatch.setattr(krun_process.os, "geteuid", lambda: 501, raising=False)
    monkeypatch.setattr(krun_process.os, "sysconf", lambda name: 100, raising=False)
    root = tmp_path / "proc"
    root.mkdir()
    (root / "stat").write_text(f"cpu 1\nbtime {int(START.timestamp()) - 10}\nprocesses 5\n")
    (root / "self").mkdir()
    add(root, 20)
    return root


def add(root: Path, pid: int, *, state: str = "S", uid: int = 501, flags: int = 0, command: bytes = b"node\0a b\0") -> Path:
    folder = root / str(pid)
    (folder / "fd").mkdir(parents=True)
    # process id, name, then the fields 3 to 22: state, parent, ..., flags (9), ..., start in ticks (22)
    fields = [state, "7", "0", "0", "0", "0", str(flags), *["0"] * 12, "1000"]
    (folder / "stat").write_text(f"{pid} (odd ) name) {' '.join(fields)} 0 0\n")
    (folder / "status").write_text(f"Name:\todd ) name\nUid:\t0\t{uid}\t0\t0\nNSpid:\t{pid}\t3\n")
    (folder / "cmdline").write_bytes(command)
    return folder


def test_linux_list(proc):
    add(proc, 21, state="Z")
    add(proc, 22, uid=0)
    add(proc, 23, uid=0, flags=0x00200000, command=b"")
    add(proc, 24, command=b"")
    (proc / "25").mkdir()  # ended while the list was made
    assert krun_process._linux_table(proc) == {
        bare(20, "node a b", parent=7, inner_pids=(3,)): True, bare(22, "node a b", parent=7, inner_pids=(3,)): False,
        bare(23, "[odd ) name]", parent=7, inner_pids=(3,)): False, bare(24, "[odd ) name]", parent=7, inner_pids=(3,)): True,
    }


def test_linux_list_as_root_owns_all_but_the_kernel(proc, monkeypatch):
    monkeypatch.setattr(krun_process.os, "geteuid", lambda: 0, raising=False)
    add(proc, 23, uid=0, flags=0x00200000, command=b"")
    assert {one.pid: own for one, own in krun_process._linux_table(proc).items()} == {20: True, 23: False}


@posix
def test_linux_files(proc):
    folder = proc / "20"
    for name, target in {"cwd": "/work/T1 (deleted)", "exe": "/bin/node", "root": "/", "fd/3": "/work/a", "fd/4": "socket:[1]"}.items():
        (folder / name).symlink_to(target)
    (folder / "maps").write_text("7f-80 r-xp 00000000 08:01 12   /lib/x y.so\n80-81 rw-p 0 00:00 0 [heap]\n81-82 rw-p 0 00:00 0\n")
    assert krun_process._linux_inspect([20, 99], proc).keys() == {20}
    cwd, files = krun_process._linux_inspect([20], proc)[20]
    assert cwd == "/work/T1 (deleted)" and set(files) == {"/lib/x y.so", "/bin/node", "/", "/work/a", "socket:[1]"}
    (folder / "cwd").unlink()
    assert krun_process._linux_inspect([20], proc) == {}


@posix
def test_a7_3_a_refused_linux_file_leaves_the_program_uninspected(proc, monkeypatch):
    folder = proc / "20"
    for name in ("cwd", "exe", "root", "fd/3"):
        (folder / name).symlink_to("/")
    (folder / "maps").write_text("")
    known = os.readlink

    def readlink(path, *more):
        if str(path).endswith("fd/3"):
            raise PermissionError(13, "refused")
        return known(path, *more)
    monkeypatch.setattr(krun_process.os, "readlink", readlink)
    assert krun_process._linux_inspect([20], proc) == {}


# --------------------------------------------------------------------------- #
# Records of the launcher
# --------------------------------------------------------------------------- #


def test_records_are_read_and_an_unreadable_one_is_a_doubt(worktree):
    assert krun_process.read_launched(worktree) == []
    folder = worktree / ".kata" / "launched"
    folder.mkdir(parents=True)
    good = {"pid": 5, "startedAt": START.isoformat(), "argv": ["node"]}
    (folder / "5.json").write_text(json.dumps(good))
    (folder / ".6.x.tmp").write_text("half")
    assert krun_process.read_launched(worktree) == [good]
    for text in ('{"pid": 7', "[]", '{"pid": 7}', "[" * 100_000):
        (folder / "7.json").write_text(text)
        first, second = krun_process.read_launched(worktree)
        assert first == good and second["file"].endswith("7.json") and second["problem"]
        assert "7.json" in doubt(launched=[first, second])


@posix
@pytest.mark.parametrize("linked", [".kata", ".kata/launched", ".kata/launched/5.json"])
def test_records_behind_a_link_are_a_doubt(worktree, tmp_path, linked):
    place = worktree / linked
    place.parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / "empty").mkdir()
    place.symlink_to(tmp_path / "empty")
    [record] = krun_process.read_launched(worktree)
    assert "link" in record["problem"] and doubt(launched=[record])


@posix
def test_a_record_folder_that_cannot_be_listed_is_a_doubt(worktree):
    (worktree / ".kata").mkdir()
    (worktree / ".kata" / "launched").write_text("a file")
    [record] = krun_process.read_launched(worktree)
    assert doubt(launched=[record])


# --------------------------------------------------------------------------- #
# The launcher
# --------------------------------------------------------------------------- #


def launch(cwd: Path, *argv: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-B", str(LAUNCHER), *argv], cwd=cwd, capture_output=True, text=True, timeout=60)


def records(worktree: Path) -> list[dict]:
    return [json.loads(path.read_text(encoding="utf-8")) for path in sorted((worktree / ".kata" / "launched").iterdir())]


def test_the_launcher_records_the_program_and_changes_nothing(worktree):
    code = "import json, os, sys; print(json.dumps([os.getpid(), os.getcwd(), sys.argv[1:], sys.stdin.read()])); sys.exit(7)"
    odd = ["a b", "$HOME `x` ; rm", "--", "", "é*"]
    before = datetime.now(UTC)
    done = subprocess.run(
        [sys.executable, "-B", str(LAUNCHER), "--", sys.executable, "-c", code, *odd],
        cwd=worktree / "src", input="typed", capture_output=True, text=True, timeout=60, env={**os.environ, "PYTHONUTF8": "1"},
    )
    assert done.returncode == 7 and done.stderr == ""
    pid, cwd, argv, typed = json.loads(done.stdout)
    assert (os.path.realpath(cwd), argv, typed) == (str(worktree / "src"), odd, "typed")
    [record] = records(worktree)
    assert record.keys() == {"pid", "startedAt", "argv"}
    assert (worktree / ".kata" / "launched" / f"{record['pid']}.json").is_file()
    assert record["argv"] == [sys.executable, "-c", code, *odd]
    assert before <= datetime.fromisoformat(record["startedAt"]) <= datetime.now(UTC)
    if os.name != "nt":  # a virtual environment on Windows starts Python through another process
        assert record["pid"] == pid


def test_the_launcher_starts_nothing_without_a_place_or_a_program(tmp_path, worktree):
    marker = tmp_path / "ran"
    touch = [sys.executable, "-c", f"open({str(marker)!r}, 'w')"]
    for argv in ([], ["--"], touch, ["x", "--", *touch]):
        assert launch(worktree, *argv).returncode == 2
    (worktree / ".kata").write_text("not a folder")
    assert launch(worktree, "--", *touch).returncode == 125
    (worktree / ".kata").unlink()
    done = launch(worktree, "--", str(tmp_path / "nothing"))
    assert done.returncode == 127 and "could not be started" in done.stderr and "Traceback" not in done.stderr
    assert records(worktree) == [] and not marker.exists()


def test_the_launcher_finds_no_worktree(tmp_path, monkeypatch, capsys):
    import krun_launch
    monkeypatch.setattr(krun_launch, "worktree_of", lambda folder: None)
    assert krun_launch.main(["--", sys.executable, "-c", ""]) == 125
    assert "not in a Git worktree" in capsys.readouterr().err


def test_the_launcher_takes_the_nearest_worktree(worktree):
    import krun_launch
    (worktree.parents[3] / ".git").mkdir()
    assert krun_launch.worktree_of(worktree / "src") == worktree
    assert krun_launch.worktree_of(worktree.parent) == worktree.parents[3]


@pytest.fixture
def keep_signals():
    names = [name for name in ("SIGINT", "SIGTERM", "SIGHUP") if hasattr(signal, name)]
    before = {name: signal.getsignal(getattr(signal, name)) for name in names}
    yield
    for name, handler in before.items():
        signal.signal(getattr(signal, name), handler)


def test_a_program_that_cannot_be_recorded_is_stopped(worktree, monkeypatch, capsys, keep_signals):
    import krun_launch
    monkeypatch.chdir(worktree)
    started = []

    def full(folder, pid, *rest):
        started.append(pid)
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(krun_launch, "_record", full)
    begun = time.monotonic()
    assert krun_launch.main(["--", sys.executable, "-c", "import time; time.sleep(120)"]) == 125
    assert started and time.monotonic() - begun < 60
    assert "No space left" in capsys.readouterr().err


@posix
def test_a_signal_during_the_start_reaches_the_program(worktree, monkeypatch, keep_signals):
    import krun_launch
    monkeypatch.chdir(worktree)
    known = subprocess.Popen

    def slow(argv, **more):
        program = known(argv, **more)
        os.kill(os.getpid(), signal.SIGTERM)
        time.sleep(0.01)
        return program
    monkeypatch.setattr(krun_launch.subprocess, "Popen", slow)
    assert krun_launch.main(["--", sys.executable, "-c", "import time; time.sleep(120)"]) == 128 + signal.SIGTERM


@posix
def test_the_program_gets_the_ordinary_signal_handling(worktree):
    code = "import signal; print([signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGHUP)] == [signal.SIG_DFL] * 2)"
    assert launch(worktree, "--", sys.executable, "-c", code).stdout == "True\n"


@posix
def test_an_interrupt_does_not_end_the_launcher_before_its_program(worktree, start):
    code = "import signal, sys, time; signal.signal(signal.SIGTERM, lambda *a: sys.exit(9)); print('ready', flush=True); time.sleep(120)"
    launcher = start([sys.executable, "-B", str(LAUNCHER), "--", sys.executable, "-c", code], cwd=worktree)
    launcher.send_signal(signal.SIGINT)
    time.sleep(0.3)
    assert launcher.poll() is None
    launcher.send_signal(signal.SIGTERM)
    assert launcher.wait(timeout=30) == 9


def test_the_launcher_uses_only_the_standard_library():
    tree = ast.parse(LAUNCHER.read_text(encoding="utf-8"))
    names = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    names |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert names and all(name.split(".")[0] in sys.stdlib_module_names for name in names)
