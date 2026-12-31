"""Tests for bounded-disk B2, B5, B6, B8 and B12: what a run removes on its way, when it has no room, and what its end leaves.

Real Git in ``tmp_path``. The runs come from the kit of ``test_krun_worktree``.
"""
from __future__ import annotations

import errno
import json
import os
import shutil
import tarfile
from pathlib import Path

import pytest
from krun_runkit import RUN_ID
from krun_testkit import plain_git
from test_krun_sweep import IGNORE, ONE, TWO, call, close, names, runs_in, why
from test_krun_worktree import (  # noqa: F401 - two of them are fixtures
    Kit,
    everything,
    nothing_runs,
    ready_folder,
    refused,
    write,
)

import disk_space
import krun
import krun_archive
import krun_disk
import krun_git
import krun_record
import krun_worktree as kw
from krun_env import Refusal

GB = disk_space.GB
windows = pytest.mark.skipif(os.name != "nt", reason="only Windows keeps open files")
TAG = "Signature: 8a477f597d28d172789f06886806bc55\n"
BUILDS = {".gitignore": IGNORE[".gitignore"] + "target/\n", "Cargo.toml": "[package]\n"}


def build(path: Path) -> None:
    """What Cargo leaves, more than 1000 bytes of it."""
    write(path / "target" / "CACHEDIR.TAG", TAG)
    write(path / "target" / "debug" / "big", "x" * 1000)


def drive(monkeypatch, *free: int) -> None:
    """The drive has this much room, one answer after the other; the last one stays."""
    left = list(free)
    monkeypatch.setattr(disk_space, "usage", lambda place: (left.pop(0) if len(left) > 1 else left[0], 1000 * GB))


# --------------------------------------------------------------------------- #
# On the way (B2)
# --------------------------------------------------------------------------- #


def test_b2_a_finished_worktree_goes_with_the_next_request_and_its_branch_stays(tmp_path):
    kit = Kit(tmp_path, TWO, landed=("T1",))
    path, branches = kit.path("T1"), kit.branches()
    data = kit.start("T2", tidy=True)
    assert [entry["path"] for entry in data["removed"]] == [str(path)] and not path.exists() and kit.path("T2").exists()
    assert branches.items() <= kit.branches().items()


@pytest.mark.parametrize("spoil", [
    lambda path: write(path / "T1.txt", "changed\n"),
    lambda path: write(path / "new.txt", "new\n"),
    lambda path: (write(path / "new.txt", "new\n"), plain_git(path, "add", "new.txt")),
    lambda path: (path / "T1.txt").unlink(),
])
def test_b2_a_dirty_worktree_is_listed_and_nothing_in_it_is_touched(tmp_path, spoil):
    kit = Kit(tmp_path, TWO, landed=("T1",), files=BUILDS)
    path = kit.path("T1")
    build(path)
    spoil(path)
    before = everything(path)
    data = kit.start("T2", tidy=True)
    assert [entry["path"] for entry in data["kept"]] == [str(path)] and "uncommitted or untracked" in data["kept"][0]["why"]
    kept = close_with(kit, "T2").data["kept"]
    assert "uncommitted or untracked" in why(kept, path) and everything(path) == before


def close_with(kit: Kit, task: str):
    """End the run although ``task`` was started: its worker is stopped first."""
    kit.stop_check(task)
    return close(kit)


def test_b2_work_that_is_not_merged_keeps_its_worktree_to_the_end_but_not_its_build_output(tmp_path):
    kit = Kit(tmp_path, ONE, files=BUILDS)
    kit.start()
    path = kit.path()
    write(path / "a.txt", "work\n")
    plain_git(path, "add", "-A")
    plain_git(path, "commit", "-q", "-m", "work")
    build(path)
    kit.stop_check()
    entry = next(entry for entry in close(kit).data["kept"] if entry["name"] == str(path))
    assert "not merged" in entry["why"] and entry["freed"] == 1000 + len(TAG) and entry["deleted"] == ["target"]
    assert (path / "a.txt").read_text() == "work\n" and not (path / "target").exists()


def test_b2_small_ignored_files_are_saved_and_more_of_them_keep_the_worktree(tmp_path, monkeypatch):
    kit = Kit(tmp_path, TWO, landed=("T1",), files=IGNORE)
    path, saved = kit.path("T1"), kit.dir / "diffs" / f"worktree-{kit.item(kit.path('T1'))['id']}"
    write(path / "x.cache", "0123456789")
    with monkeypatch.context() as patch:
        patch.setattr(kw, "SAVED_AT_MOST", 9)
        assert "x.cache" in why(call(kit, "sweep").data["kept"], path)
    removed = kit.start("T2", tidy=True)["removed"]
    assert removed[0]["saved"] == ["x.cache"] and (saved / "x.cache").read_text() == "0123456789" and not path.exists()


@pytest.mark.parametrize("ignored, project, name", [
    ("bin/", "app.csproj", "bin/deploy.sh"), ("target/", "Cargo.toml", "target/x86.json"), ("data/", "a.txt", "data/model.bin"),
])
def test_b1_a_file_of_a_person_in_a_folder_with_a_common_name_stays_or_is_saved(tmp_path, ignored, project, name):
    files = {".gitignore": f"{IGNORE['.gitignore']}{ignored}\n", project: "project\n"}
    kit = Kit(tmp_path / "saved", TWO, landed=("T1",), files=files)
    path, saved = kit.path("T1"), kit.dir / "diffs" / f"worktree-{kit.item(kit.path('T1'))['id']}"
    write(path / ignored / "CACHEDIR.TAG", TAG)
    write(path / name, "by hand")
    assert name in kit.start("T2", tidy=True)["removed"][0]["saved"] and (saved / name).read_text() == "by hand"

    kit = Kit(tmp_path / "kept", ONE, files=files)
    kit.start()
    path = kit.path()
    write(path / "a.txt", "work\n")
    plain_git(path, "add", "a.txt")
    plain_git(path, "commit", "-q", "-m", "work")
    write(path / ignored / "CACHEDIR.TAG", TAG)
    write(path / name, "by hand")
    kit.stop_check()
    close(kit)
    assert (path / name).read_text() == "by hand"


def test_b1_a_stray_file_beside_build_output_keeps_only_itself(tmp_path, monkeypatch):
    """Seen in a real run: a worker put two small files into Cargo's folder, and the whole output stayed."""
    monkeypatch.setattr(kw, "SAVED_AT_MOST", 500)
    kit = Kit(tmp_path / "gone", TWO, landed=("T1",), files=BUILDS)
    path, saved = kit.path("T1"), kit.dir / "diffs" / f"worktree-{kit.item(kit.path('T1'))['id']}"
    build(path)
    write(path / "target" / "x86_64-any" / "release" / ".fingerprint" / "a", "x" * 1000)
    write(path / "target" / "notes" / "old.txt", "by hand")
    assert kit.start("T2", tidy=True)["removed"][0]["saved"] == ["target/notes/old.txt"] and (saved / "target" / "notes" / "old.txt").exists()
    assert not path.exists()

    kit = Kit(tmp_path / "kept", ONE, files=BUILDS)
    kit.start()
    path = kit.path()
    write(path / "a.txt", "work\n")
    plain_git(path, "add", "a.txt")
    plain_git(path, "commit", "-q", "-m", "work")
    build(path)
    write(path / "target" / "old.txt", "by hand")
    kit.stop_check()
    entry = next(entry for entry in close(kit).data["kept"] if entry["name"] == str(path))
    assert entry["deleted"] == ["target/CACHEDIR.TAG", "target/debug"] and [one.name for one in (path / "target").iterdir()] == ["old.txt"]


def test_b2_an_ignored_file_that_changes_after_it_was_saved_keeps_the_worktree(tmp_path, monkeypatch):
    kit = Kit(tmp_path, TWO, landed=("T1",), files=IGNORE)
    path, real = kit.path("T1"), kw._remove_own_files
    write(path / "x.cache", "one")

    def late(run, item, place):
        write(path / "x.cache", "two")
        return real(run, item, place)
    monkeypatch.setattr(kw, "_remove_own_files", late)
    kept = kit.start("T2", tidy=True)["kept"]
    assert "x.cache was written while" in kept[0]["why"] and (path / "x.cache").read_text() == "two"


def test_b2_a_commit_that_only_the_history_of_the_worktree_knows_keeps_it(tmp_path):
    kit = Kit(tmp_path, TWO, landed=("T1",))
    path = kit.path("T1")
    branch = plain_git(path, "branch", "--show-current").strip()
    plain_git(path, "switch", "-q", "--detach")
    plain_git(path, "commit", "-q", "--allow-empty", "-m", "an idea")
    lost = plain_git(path, "rev-parse", "HEAD").strip()
    plain_git(path, "switch", "-q", branch)
    kept = kit.start("T2", tidy=True)["kept"]
    assert lost in kept[0]["why"] and path.exists()


def test_b2_a_worktree_with_another_name_is_not_taken_for_a_removed_one(tmp_path):
    kit = Kit(tmp_path, TWO, landed=("T1",))
    path = kit.path("T1")
    moved = path.with_name("elsewhere")
    path.rename(moved)
    kept = kit.start("T2", tidy=True)["kept"]
    assert str(moved) in kept[0]["why"] and (moved / "T1.txt").exists()
    plain_git(kit.repo, "worktree", "repair", str(moved))
    assert plain_git(moved, "status", "--porcelain") == ""


def test_b6_hidden_changes_keep_the_build_output(tmp_path):
    kit = Kit(tmp_path, TWO, landed=("T1",), files=BUILDS)
    path = kit.path("T1")
    build(path)
    plain_git(path, "update-index", "--assume-unchanged", "Cargo.toml")
    write(path / "Cargo.toml", "mine\n")
    assert "not to look at" in why(call(kit, "sweep").data["kept"], path) and (path / "target" / "debug" / "big").exists()


def test_b10_windows_a_stop_between_the_two_renames_is_taken_back(tmp_path, monkeypatch):
    kit = Kit(tmp_path, TWO, landed=("T1",))
    path = kit.path("T1")
    path.rename(krun_disk._aside(path))
    removed = kit.start("T2", tidy=True)["removed"]
    assert removed[0]["path"] == str(path) and not path.exists() and not krun_disk._aside(path).exists()


@windows
def test_b10_windows_an_open_file_keeps_the_whole_worktree_until_it_is_closed(tmp_path):
    kit = Kit(tmp_path, TWO, landed=("T1",))
    path = kit.path("T1")
    before = everything(path)
    with open(path / "T1.txt", "rb"):
        kept = kit.start("T2", tidy=True)["kept"]
        assert kept[0]["path"] == str(path) and "still in use" in kept[0]["why"]
    assert everything(path) == before
    kit.do(lambda run: kw.remove_finished(run))
    assert not path.exists() and str(path) not in kit.listed()


@windows
def test_b10_windows_an_open_file_keeps_its_build_folder_whole(tmp_path):
    kit = Kit(tmp_path, ONE, files=BUILDS)
    build(kit.repo)
    with open(kit.repo / "target" / "debug" / "big", "rb"):
        shrunk = krun_disk.shrink(kit.repo, kit.repo, token=kit.deps.token)
        assert shrunk.folders == () and "still in use" in shrunk.why and (kit.repo / "target" / "CACHEDIR.TAG").exists()
    assert krun_disk.shrink(kit.repo, kit.repo, token=kit.deps.token).folders == ("target",) and not (kit.repo / "target").exists()


def test_b2_an_error_while_removing_is_a_reason_and_the_request_goes_on(tmp_path, monkeypatch):
    kit = Kit(tmp_path, TWO, landed=("T1",))

    def fails(run, item, **_):
        raise OSError("the drive is gone")
    monkeypatch.setattr(kw, "remove", fails)
    data = kit.start("T2", tidy=True)
    assert data["kept"][0]["why"] == "the drive is gone" and kit.state("T2") == "running"


def test_b2_a_worktree_in_use_is_kept(tmp_path, monkeypatch):
    kit = Kit(tmp_path, TWO, landed=("T1",))
    runs_in(monkeypatch, kit.path("T1"))
    assert "in use by vim" in kit.start("T2", tidy=True)["kept"][0]["why"] and kit.path("T1").exists()


# --------------------------------------------------------------------------- #
# Room (B5)
# --------------------------------------------------------------------------- #


def test_b5_without_room_nothing_is_made_and_the_answer_names_the_ways_on(tmp_path, monkeypatch):
    kit = Kit(tmp_path, ONE)
    before = kit.record["tasks"]
    drive(monkeypatch, GB)
    with refused("disk-low") as caught:
        kit.start()
    for word in ("1.0 GB free", "krun reclaim", "min_free_gb", "accept-inputs"):
        assert word in caught.value.message, caught.value.message
    assert kit.record["tasks"] == before and "/T1" not in kit.listed()


def test_b5_finished_worktrees_make_room_first(tmp_path, monkeypatch):
    kit = Kit(tmp_path, TWO, landed=("T1",))
    path = kit.path("T1")
    drive(monkeypatch, GB, GB, 100 * GB)  # the first look, the count, and after the clean-up
    with monkeypatch.context() as patch:
        patch.setattr(kw, "_shrink_stopped", lambda run: 0)
        kit.do(lambda run: kw.make_room(run, kit.top, kit.plan_commit))
    assert not path.exists()


def test_b5_a_running_task_counts_with_what_it_will_still_build(tmp_path, monkeypatch):
    kit = Kit(tmp_path, TWO)
    kit.start("T1")
    kit.do(lambda run: kw.note_size(run, 10 * GB))
    drive(monkeypatch, 45 * GB)  # room for the new one (20) and the reserve (20), but not for the running one (20) as well
    with refused("disk-low"):
        kit.do(lambda run: kw.make_room(run, kit.top, kit.plan_commit))
    kit.stop_check("T1")
    kit.do(lambda run: kw.make_room(run, kit.top, kit.plan_commit))


def test_b5_a_running_worktree_that_has_grown_sets_the_expected_size(tmp_path, monkeypatch):
    kit = Kit(tmp_path, TWO)
    kit.start("T1")
    real = kw._size
    monkeypatch.setattr(kw, "_size", lambda place: 40 * GB if Path(place) == kit.path("T1") else real(place))
    drive(monkeypatch, 90 * GB)
    with refused("disk-low"):
        kit.do(lambda run: kw.make_room(run, kit.top, kit.plan_commit))
    monkeypatch.setattr(disk_space, "same_drive", lambda one, other: False)  # then only the new one and the reserve count
    kit.do(lambda run: kw.make_room(run, kit.top, kit.plan_commit, copies=0))


def test_b5_what_the_operator_deletes_in_main_counts_at_once(tmp_path, monkeypatch):
    kit = Kit(tmp_path, ONE, files=BUILDS)
    build(kit.repo)
    real = kw._size
    monkeypatch.setattr(kw, "_size", lambda place: 30 * GB if Path(place) == kit.repo / "target" and Path(place).exists() else real(place))
    drive(monkeypatch, 60 * GB)
    with refused("disk-low"):
        kit.do(lambda run: kw.make_room(run, kit.top, kit.plan_commit))
    shutil.rmtree(kit.repo / "target")
    kit.do(lambda run: kw.make_room(run, kit.top, kit.plan_commit))


def test_b6_a_full_drive_first_loses_build_output_and_reclaim_still_answers(tmp_path, monkeypatch):
    kit = Kit(tmp_path, TWO, landed=("T1",), files=BUILDS)
    path = kit.path("T1")
    build(path)
    drive(monkeypatch, 0)

    def makedirs(*_, **__):
        raise OSError(errno.ENOSPC, "No space left on device")

    def writable(repo, token):
        if (path / "target").exists():
            raise Refusal("git-not-writable", "No space left on device")
    monkeypatch.setattr(krun_disk.os, "makedirs", makedirs)
    monkeypatch.setattr(krun_git, "prove_writable", writable)
    with refused("git-not-writable"):
        krun.guard(None, kit.repo, "begin", {}, kit.deps)
    assert krun.guard(None, kit.repo, "reclaim", {}, kit.deps) == []
    kit.do(lambda run: krun.guard(run, kit.repo, "sweep", {}, kit.deps))
    assert not (path / "target").exists() and (path / "T1.txt").exists()


@pytest.mark.parametrize(("setting", "goes"), [(0, True), (0.5, True), (3, False)])
def test_b5_the_setting_replaces_the_reserve_and_zero_turns_the_check_off(tmp_path, monkeypatch, setting, goes):
    kit = Kit(tmp_path, ONE)
    write(kit.dir / "inputs" / "kata.config", json.dumps({"mode": "essential", "min_free_gb": setting}))
    drive(monkeypatch, 0 if setting == 0 else GB)
    if goes:
        kit.start()
    else:
        with refused("disk-low"):
            kit.start()


# --------------------------------------------------------------------------- #
# The end (B8, B12)
# --------------------------------------------------------------------------- #


def test_b8_the_end_says_what_was_freed_and_what_is_left(tmp_path):
    kit = Kit(tmp_path, TWO, landed=("T1",))
    kit.start("T2")
    write(kit.path("T2") / "b.txt", "unfinished\n")
    text = close_with(kit, "T2").notes[1]
    assert text.startswith("Freed ") and "1 left" in text and str(kit.path("T2")) in text


def test_b12_a_closed_run_keeps_its_small_files_and_one_archive(tmp_path):
    kit = Kit(tmp_path, ONE, landed=("T1",))
    kit.do(lambda run: krun_record.add_result(run, {"level": "task", "verdict": "PASS"}, "a line\n" * 5000))
    write(kit.dir / "diffs" / "worktree-9" / "deep" / "x.log", "x\n")
    write(kit.dir / "messages" / "m1", "message\n")
    before = everything(kit.dir)
    close(kit)
    with tarfile.open(kit.dir / krun_archive.NAME) as packed:
        held = {entry.name: packed.extractfile(entry).read().decode() for entry in packed}
    bulky = {name: text for name, text in before.items() if name.endswith(".log") or name.split("/")[0] in ("messages", "hooks", "diffs")}
    assert bulky.items() <= held.items() and "diffs/worktree-9/deep/x.log" in held
    left = set(everything_but_archive(kit.dir))
    assert not left & set(held) and {"record.json", "sweep.json", "results/1.json"} <= left
    assert not [path for path in kit.dir.iterdir() if path.name in ("messages", "diffs", "hooks")]
    assert (kit.dir / krun_archive.NAME).stat().st_size < 5000


def everything_but_archive(folder: Path) -> list[str]:
    return [path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file() and path.name != krun_archive.NAME]


def test_b12_an_archive_that_lacks_something_deletes_nothing_and_the_run_is_closed(tmp_path, monkeypatch):
    kit = Kit(tmp_path, ONE, landed=("T1",))
    write(kit.dir / "messages" / "m1", "message\n")
    monkeypatch.setattr(tarfile.TarFile, "extractfile", lambda self, entry: None)
    assert close(kit).data["lock"] == "released"
    assert (kit.dir / "messages" / "m1").exists() and not list(kit.dir.glob("archive*")) and not krun_record.locks(kit.repo)


def test_b12_a_run_that_can_go_on_is_not_packed(tmp_path):
    kit = Kit(tmp_path, ONE, landed=("T1",))
    write(kit.dir / "messages" / "m1", "message\n")
    close(kit, incomplete=True)
    assert (kit.dir / "messages" / "m1").exists() and names(call(kit, "sweep").data["kept"]) and RUN_ID in str(kit.dir)


def test_b12_a_link_or_a_late_file_does_not_stop_the_end_of_a_run(tmp_path, monkeypatch):
    kit = Kit(tmp_path, ONE, landed=("T1",))
    (kit.dir / "diffs").mkdir(exist_ok=True)
    (kit.dir / "diffs" / "gone").symlink_to(tmp_path / "nowhere")
    assert close(kit).exit == 0 and not (kit.dir / krun_archive.NAME).exists() and (kit.dir / "diffs" / "gone").is_symlink()


def test_b12_a_file_that_comes_while_packing_stays(tmp_path, monkeypatch):
    kit = Kit(tmp_path, ONE, landed=("T1",))
    write(kit.dir / "diffs" / "old.txt", "old")
    real = krun_archive.patiently

    def late(action, *args):
        real(action, *args)
        write(kit.dir / "diffs" / "late.txt", "late")
    monkeypatch.setattr(krun_archive, "patiently", late)
    close(kit)
    assert (kit.dir / krun_archive.NAME).exists() and (kit.dir / "diffs" / "late.txt").read_text() == "late" and not (kit.dir / "diffs" / "old.txt").exists()
