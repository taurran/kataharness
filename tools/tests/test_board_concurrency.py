"""The concurrency snippet of ``protocol/board.md``, taken out of the file and run as the conductor runs it."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

BOARD_MD = Path(__file__).resolve().parents[2] / "protocol" / "board.md"


def snippet() -> str:
    [block] = [one for one in re.findall(r"^```python\n(.*?)^```$", BOARD_MD.read_text(encoding="utf-8"), re.M | re.S)
               if "concurrency.json" in one]
    return block


def at(clock: str) -> str:
    return f"2026-01-02T{clock}+00:00"


def measured(tmp_path: Path, *rows: str) -> dict:
    """What the snippet makes of a board. A row is ``<clock> <agent> <TYPE> <task>``."""
    kata = tmp_path / ".kata"
    kata.mkdir(exist_ok=True)
    lines = [f"{at(clock)} | {agent} | {kind} | {task} | text" for clock, agent, kind, task in (row.split() for row in rows)]
    (kata / "board.md").write_text("# board\n" + "\n".join(lines) + "\n", encoding="utf-8")
    done = subprocess.run([sys.executable, "-", str(kata)], input=snippet().encode(), capture_output=True, check=False)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    written = json.loads((kata / "concurrency.json").read_text(encoding="utf-8"))
    assert json.loads(done.stdout) == written
    return written


def test_two_workers_at_once_read_as_before(tmp_path):
    found = measured(tmp_path, "10:00:00 a CLAIM T1", "10:00:10 b CLAIM T2", "10:00:30 a PROGRESS T1", "10:00:40 a DONE T1", "10:01:00 b DONE T2")
    assert (found["maxInFlight"], found["genuinelyParallel"], found["workerCount"]) == (2, True, 2)
    assert found["overlaps"] == [[at("10:00:10"), at("10:00:40")]]
    one = {"agent": "a", "start": at("10:00:00"), "end": at("10:00:40"), "sec": 40.0}
    assert found["workers"]["T1"] == {**one, "intervals": [one]} and found["unfinished"] == []


def test_a_repair_is_an_interval_of_its_own(tmp_path):
    """T1 ends, T2 is built, and T1 is repaired after that. Nobody ever worked beside another one."""
    found = measured(tmp_path, "10:00:00 a CLAIM T1", "10:01:00 a DONE T1", "10:02:00 b CLAIM T2", "10:20:00 b DONE T2",
                     "10:21:00 c CLAIM T1", "10:22:30 c DONE T1")
    assert (found["maxInFlight"], found["genuinelyParallel"], found["overlaps"]) == (1, False, [])
    task = found["workers"]["T1"]
    assert (task["agent"], task["start"], task["end"], task["sec"]) == ("a", at("10:00:00"), at("10:22:30"), 150.0)
    assert [(one["agent"], one["sec"]) for one in task["intervals"]] == [("a", 60.0), ("c", 90.0)]
    assert found["workerCount"] == 2


def test_a_worker_that_died_without_done_proves_no_overlap(tmp_path):
    """Nobody knows when it ended, so its time counts for nothing and it is named instead."""
    found = measured(tmp_path, "10:00:00 a CLAIM T1", "10:05:00 b CLAIM T2", "10:06:00 b DONE T2", "10:10:00 c CLAIM T1", "10:11:00 c DONE T1")
    assert found["maxInFlight"] == 1 and found["overlaps"] == []
    assert found["workers"]["T1"]["start"] == at("10:10:00") and found["workers"]["T1"]["agent"] == "c"
    assert found["unfinished"] == [{"task": "T1", "agent": "a", "start": at("10:00:00")}]


def test_a_dead_worker_with_the_name_of_the_next_one(tmp_path):
    """Neither its second CLAIM nor a DONE that is written twice may reach back to the first CLAIM."""
    found = measured(tmp_path, "10:00:00 w CLAIM T1", "10:10:00 w CLAIM T1", "10:11:00 w DONE T1", "10:30:00 w DONE T1")
    assert [one["start"] for one in found["workers"]["T1"]["intervals"]] == [at("10:10:00")] and found["workers"]["T1"]["sec"] == 60.0
    assert found["unfinished"] == [{"task": "T1", "agent": "w", "start": at("10:00:00")}]
    found = measured(tmp_path, "10:00:00 a CLAIM T1", "10:10:00 b CLAIM T1", "10:11:00 b DONE T1", "10:30:00 b DONE T1")
    assert found["workers"]["T1"]["sec"] == 60.0 and [one["agent"] for one in found["unfinished"]] == ["a"]


def test_a_replaced_worker_that_did_end_keeps_its_own_time(tmp_path):
    found = measured(tmp_path, "10:00:00 a CLAIM T1", "10:01:00 b CLAIM T1", "10:02:00 a DONE T1", "10:05:00 b DONE T1")
    assert [(one["agent"], one["sec"]) for one in found["workers"]["T1"]["intervals"]] == [("a", 120.0), ("b", 240.0)]
    assert found["maxInFlight"] == 2 and found["overlaps"] == [[at("10:01:00"), at("10:02:00")]]


def test_a_done_under_another_name_ends_the_newest_claim(tmp_path):
    found = measured(tmp_path, "10:00:00 worker-1 CLAIM T1", "10:01:00 T1 DONE T1", "10:02:00 x DONE T9", "10:03:00 y CLAIM T3")
    assert found["workers"]["T1"]["agent"] == "worker-1" and list(found["workers"]) == ["T1"]
    assert found["unfinished"] == [{"task": "T3", "agent": "y", "start": at("10:03:00")}]


def test_a_row_without_a_time_is_skipped(tmp_path):
    kata = tmp_path / ".kata"
    kata.mkdir()
    (kata / "board.md").write_text(f"now | a | CLAIM | T1 | x\n{at('10:00:00')} | a | DONE | T1 | x\nnote\n", encoding="utf-8")
    subprocess.run([sys.executable, "-", str(kata)], input=snippet().encode(), capture_output=True, check=True)
    found = json.loads((kata / "concurrency.json").read_text(encoding="utf-8"))
    assert (found["workers"], found["maxInFlight"], found["genuinelyParallel"]) == ({}, 0, False)
