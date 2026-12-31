"""Tests for krun_sweep (plan task T17): real Git in ``tmp_path``, every operation through ``open_run``.

The runs come from the kit of ``test_krun_worktree``, which prepares each kind of run once per module.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from argparse import Namespace
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from krun_runkit import RUN_ID, SESSION
from krun_testkit import NOW, make_deps, plain_git
from test_krun_worktree import (  # noqa: F401 - two of them are fixtures
    Kit,
    Stop,
    everything,
    nothing_runs,
    posix,
    ready_folder,
    refused,
    stop_at,
    submodule_kit,
    write,
)

import krun_env
import krun_fingerprint
import krun_process
import krun_pushblock
import krun_record
import krun_sweep
import krun_worktree as kw
import package_links
from krun_env import OpResult, Refusal
from krun_record import Run, open_run

ONE = {"T1": ["a.txt"]}
TWO = {"T1": ["a.txt"], "T2": ["b.txt"]}
IGNORE = {".gitignore": ".kata/\n/INTENT.md\n/kata.config\n.env.local\ndist/\n__pycache__/\nnode_modules\n*.cache\n"}


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def call(kit: Kit, name: str, *, session: str | None = SESSION, deps: krun_env.Deps | None = None, **args: object) -> OpResult:
    """One operation as ``krun`` calls it."""
    op = getattr(krun_sweep, f"op_{name.replace('-', '_')}")
    with open_run(kit.repo, RUN_ID, session, write=True, op=name, deps=deps or kit.deps) as run:
        return op(run, Namespace(**args))


def close(kit: Kit, incomplete: bool = False, **more: object) -> OpResult:
    return call(kit, "close", incomplete=incomplete, **more)


def names(entries: Iterable[dict]) -> set[str]:
    return {entry["name"] for entry in entries}


def why(entries: Iterable[dict], name: object) -> str:
    return next(entry["why"] for entry in entries if entry["name"] == str(name))


def outside(kit: Kit, kind: str) -> Path:
    return krun_env.outside_folder(kit.repo, RUN_ID, kind, kit.deps)


def is_locked(kit: Kit) -> bool:
    return bool(krun_record.locks(kit.repo))


def runs_in(monkeypatch, folder: object, command: str = "vim") -> None:
    """A program works in ``folder``, next to this test itself."""
    now = datetime.now(UTC)
    listing = [krun_process.Entry(os.getpid(), 1, now, "python", "/"), krun_process.Entry(4242, 1, now, command, str(folder))]
    monkeypatch.setattr(krun_process, "list_processes", lambda: listing)


def half_remove(kit: Kit, task: str = "T1", keep: Callable[[str], bool] = lambda name: True) -> Path:
    """What Git leaves when it cannot delete everything: its own record is gone, a part of the folder is still there."""
    path = kit.path(task)
    rest = {name: (path / name).read_bytes() for name in everything(path) if keep(name)}
    pointer = (path / ".git").read_bytes()
    number = kit.item(path)["id"]
    kit.do(lambda run: krun_record.set_item(run, number, "removing"))
    plain_git(kit.repo, "worktree", "remove", "--force", str(path))
    for name, data in {**rest, ".git": pointer}.items():
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_bytes(data)
    assert str(path) not in kit.listed()
    return path


# --------------------------------------------------------------------------- #
# The sweep
# --------------------------------------------------------------------------- #


def test_a12_1_a_sweep_removes_finished_worktrees_and_says_so(tmp_path):
    kit = Kit(tmp_path, TWO, landed=("T1",))
    path, branches = kit.path(), kit.branches()
    result = call(kit, "sweep")
    assert result.exit == 0 and result.data["unexplained"] == []
    assert names(result.data["removed"]) == {str(path)} and result.data["removed"][0]["size"] > 0
    assert names(result.data["kept"]) == {str(kit.integration)}
    assert not path.exists() and kit.item(path)["state"] == "removed"
    assert kit.integration.exists() and kit.branches() == branches  # no branch goes
    assert {(branch["name"], branch["merged"]) for branch in result.data["branches"]} == {
        (f"kata/{RUN_ID}/integration", True), (f"kata/{RUN_ID}/task/T1", True)}
    assert is_locked(kit)  # only close ends the run


def test_r_each_sweep_is_added_to_the_record_with_names_only(tmp_path):
    kit = Kit(tmp_path, TWO, landed=("T1",), files=IGNORE)
    write(kit.path() / ".env.local", "PASSWORD=hunter2\n")
    first, second = call(kit, "sweep"), call(kit, "sweep")
    text = (kit.dir / "sweep.json").read_text(encoding="utf-8")
    entries = json.loads(text)
    assert [entry["op"] for entry in entries] == ["sweep", "sweep"] and entries[0]["at"] == NOW.isoformat()
    for entry, result in zip(entries, (first, second), strict=True):
        assert {name: entry[name] for name in ("removed", "kept", "unexplained", "branches")} == {
            name: result.data[name] for name in ("removed", "kept", "unexplained", "branches")}
    assert ".env.local" in text and "hunter2" not in text


def judged(kit: Kit, number: int, role: str, state: str = "matched", **more: object) -> None:
    write(kit.dir / "fingerprints" / f"{number}.json", json.dumps({"id": number, "role": role, "state": state, "commit": kit.tip(), **more}))


@pytest.mark.parametrize("verdict", ["PASS", "UNVERIFIED"])
def test_am_108_a_missing_red_team_is_said_at_the_end(tmp_path, verdict):
    kit = Kit(tmp_path, landed=("T1",))
    assert not any("red team" in note for note in call(kit, "sweep").notes)  # there is no result yet
    judged(kit, 1, "red-team")  # it saw an earlier state
    judged(kit, 2, "evaluator", verdict={"verdict": verdict})
    assert any("krun fingerprint --role red-team" in note for note in call(kit, "sweep").notes)
    judged(kit, 3, "red-team", "void")
    assert any("red team" in note for note in call(kit, "sweep").notes)
    judged(kit, 4, "red-team")
    assert not any("red team" in note for note in call(kit, "sweep").notes)
    judged(kit, 5, "evaluator", verdict={"verdict": verdict})
    done = close(kit)
    assert done.exit == 0 and any("red team" in note and "Say so" in note for note in done.notes)


def test_am_108_work_after_the_red_team_and_a_void_round_do_not_hide_that_it_is_missing(tmp_path):
    kit = Kit(tmp_path, TWO, landed=("T1",))
    judged(kit, 1, "evaluator", verdict={"verdict": "PASS"})
    judged(kit, 2, "evaluator", "void", verdict={"verdict": "void"})
    assert any("red team" in note for note in call(kit, "sweep").notes)
    judged(kit, 3, "red-team")
    assert not any("red team" in note for note in call(kit, "sweep").notes)
    kit.land("T2")
    assert any("red team" in note for note in call(kit, "sweep").notes)
    judged(kit, 4, "evaluator", verdict={"verdict": "NEEDS_WORK"})
    assert not any("red team" in note for note in call(kit, "sweep").notes)


def test_r_a_damaged_sweep_file_is_put_aside(tmp_path):
    kit = Kit(tmp_path, ONE)
    write(kit.dir / "sweep.json", "{half")
    call(kit, "sweep")
    assert len(json.loads((kit.dir / "sweep.json").read_text())) == 1
    assert [path.read_text() for path in kit.dir.glob("sweep-damaged-*.json")] == ["{half"]


def _dirty(kit: Kit) -> None:
    write(kit.path() / "T1.txt", "changed\n")


def _untracked(kit: Kit) -> None:
    write(kit.path() / "new.txt", "new\n")


def _ignored(kit: Kit) -> None:
    write(kit.path() / ".env.local", "KEY=1\n")


def _unmerged(kit: Kit) -> None:
    kit.do(lambda run: run.record["tasks"]["T1"]["attempts"][-1].update(mergedAs=None))


@pytest.mark.parametrize(("spoil", "words"), [
    (_dirty, "T1.txt"), (_untracked, "new.txt"), (_ignored, ".env.local"), (_unmerged, "not merged"),
])
def test_a12_2_a_worktree_in_doubt_is_kept_and_explained(tmp_path, monkeypatch, spoil, words):
    monkeypatch.setattr(kw, "SAVED_AT_MOST", 0)  # with more than Kata saves in the record
    kit = Kit(tmp_path, ONE, landed=("T1",), files=IGNORE)
    spoil(kit)
    path, before = kit.path(), everything(kit.path())
    result = call(kit, "sweep")
    assert result.exit == 0 and str(path) in names(result.data["kept"])  # explained, so the end can still be clean
    assert words in why(result.data["kept"], path)
    assert everything(path) == before
    assert kit.item(path)["state"] == "kept" and words in kit.item(path)["why"]


def test_a12_2_a_worktree_in_use_is_kept_until_the_program_ends(tmp_path, monkeypatch):
    kit = Kit(tmp_path, ONE, landed=("T1",))
    with monkeypatch.context() as patch:
        runs_in(patch, kit.path())
        assert "in use by vim (4242)" in why(call(kit, "sweep").data["kept"], kit.path())
    assert kit.path().exists()
    assert str(kit.path()) in names(call(kit, "sweep").data["removed"])  # a kept one is looked at again


def test_a12_2_files_in_a_submodule_folder_keep_a_worktree(tmp_path):
    kit = submodule_kit(tmp_path)
    kit.land("T1")
    write(kit.path() / "vendor" / "sub" / "lost.txt", "only copy\n")
    assert "vendor/sub/lost.txt" in why(call(kit, "sweep").data["kept"], kit.path())
    assert (kit.path() / "vendor" / "sub" / "lost.txt").exists()


def test_a12_3_undeclared_build_output_goes_by_name_and_owned_output_must_be_declared(tmp_path, monkeypatch):
    monkeypatch.setattr(kw, "SAVED_AT_MOST", 0)  # with more than Kata saves in the record
    tasks = {"T1": {"ownership": ["web/"], "build_outputs": ["web/dist/"]}, "T2": ["api/"], "T3": ["c.txt"]}
    kit = Kit(tmp_path, tasks, landed=("T1", "T2", "T3"), files=IGNORE)
    write(kit.path("T1") / "web" / "dist" / "out.js", "x")
    write(kit.path("T2") / "api" / "dist" / "out.js", "x")
    write(kit.path("T3") / "lib" / "dist" / "out.js", "x")
    data = call(kit, "sweep").data
    assert {entry["name"]: entry["undeclared"] for entry in data["removed"]} == {str(kit.path("T1")): [], str(kit.path("T3")): ["lib/dist"]}
    assert "api/dist" in why(data["kept"], kit.path("T2")) and (kit.path("T2") / "api" / "dist" / "out.js").exists()


def test_b_b6_a_name_added_to_the_live_settings_deletes_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(kw, "SAVED_AT_MOST", 0)  # with more than Kata saves in the record
    files = {".gitignore": IGNORE[".gitignore"] + "out/\n"}
    kit = Kit(tmp_path, ONE, landed=("T1",), files=files)
    write(kit.path() / "out" / "work.txt", "only copy\n")
    write(kit.repo / "kata.config", json.dumps({"mode": "essential", "rebuildable": ["out"]}))
    write(kit.path() / "kata.config", json.dumps({"mode": "essential", "rebuildable": ["out"]}))
    call(kit, "sweep")
    assert (kit.path() / "out" / "work.txt").exists()
    path = half_remove(kit)
    assert "out/work.txt" in why(call(kit, "sweep").data["kept"], path)
    assert (path / "out" / "work.txt").read_text() == "only copy\n"
    (path / "kata.config").unlink()
    write(kit.dir / "inputs" / "kata.config", json.dumps({"mode": "essential", "rebuildable": ["out"]}))  # the run's own copy counts
    call(kit, "sweep")
    assert not path.exists()


# --------------------------------------------------------------------------- #
# A throwaway worktree that a stop left (C-m3)
# --------------------------------------------------------------------------- #


def leave_throwaway(kit: Kit, monkeypatch) -> Path:
    """The process is killed during a check, after the check wrote files. Nothing is cleaned up."""
    with monkeypatch.context() as patch:
        patch.setattr(kw, "remove_throwaway", lambda run, item: None)

        def check(run: Run) -> None:
            with kw.throwaway(run, "integration", kit.record["integration"]["commit"]) as path:
                write(path / "coverage" / "report.txt", "x")
                write(path / "README.md", "changed\n")
                raise Stop("killed")
        with pytest.raises(Stop):
            kit.do(check)
    path = outside(kit, "checks") / "1"
    assert (path / "coverage" / "report.txt").exists() and kit.item(path)["state"] == "created"
    return path


def test_c_m3_a12_10_a_sweep_removes_the_worktree_of_a_stopped_check_and_no_other(tmp_path, monkeypatch):
    kit = Kit(tmp_path, ONE)
    kit.start()
    write(kit.path() / "a.txt", "work\n")
    path, before = leave_throwaway(kit, monkeypatch), everything(kit.path())
    result = call(kit, "sweep")
    assert str(path) in names(result.data["removed"]) and result.exit == 0
    assert not path.exists() and str(path) not in kit.listed() and kit.item(path)["state"] == "removed"
    assert everything(kit.path()) == before and kit.state() == "running"


def test_a12_10_a_throwaway_worktree_that_cannot_be_deleted_is_kept_with_its_reason(tmp_path, monkeypatch):
    kit = Kit(tmp_path, ONE)
    path = leave_throwaway(kit, monkeypatch)
    with monkeypatch.context() as patch:
        patch.setattr(kw, "_delete_all", lambda root, rel: [f"{rel}/busy.dll"])
        result = call(kit, "sweep")
    assert result.exit == 0 and "busy.dll" in why(result.data["kept"], path)
    assert str(path) in names(call(kit, "sweep").data["removed"])


# --------------------------------------------------------------------------- #
# Finishing a removal that Git left halfway (A12.9)
# --------------------------------------------------------------------------- #


def test_a12_9_the_rest_of_a_removed_worktree_goes_when_all_of_it_can_be_had_again(tmp_path):
    kit = Kit(tmp_path, ONE, landed=("T1",), files={**IGNORE, "docs/a.md": "a\n"})
    for name in ("node_modules/x/index.js", "docs/__pycache__/m.pyc", "docs/dist/out.js"):
        write(kit.path() / name, "x")
    path = half_remove(kit)
    result = call(kit, "sweep")
    assert why(result.data["removed"], path) == "the rest of an earlier removal"
    assert result.data["removed"][0]["undeclared"] == ["docs/dist"]
    assert not path.exists() and kit.item(path)["state"] == "removed" and path.parent.exists()


@pytest.mark.parametrize("name", ["README.md", "T1.txt", "new.txt", ".env.local", "x.cache", "dist/../notes/dist", "node_modules/kept.js"])
def test_a12_9_one_file_that_exists_nowhere_else_keeps_the_whole_rest(tmp_path, name):
    name = os.path.normpath(name)
    files = IGNORE
    if "node_modules" in name:  # a file of the commit counts also in a folder that can be made again
        files = {".gitignore": IGNORE[".gitignore"].replace("node_modules\n", ""), name: "tracked\n"}
    kit = Kit(tmp_path, ONE, landed=("T1",), files=files)
    path = half_remove(kit)
    write(path / name, "the only copy\n")
    before = everything(path)
    result = call(kit, "sweep")
    assert result.exit == 0
    text = why(result.data["kept"], path)
    assert Path(name).as_posix() in text and "still in use" in text and "only copy" not in text
    assert everything(path) == before and (path / ".git").exists()
    assert kit.item(path)["state"] == "removing"
    (path / name).unlink()
    call(kit, "sweep")
    assert not path.exists()


def test_a12_9_katas_own_files_in_the_rest_go_only_with_an_equal_copy_in_the_record(tmp_path):
    kit = Kit(tmp_path, ONE, landed=("T1",), files=IGNORE)
    path = half_remove(kit)
    saved = kit.dir / "diffs" / f"worktree-{kit.item(path)['id']}"
    write(path / ".kata" / "uv-cache" / "x", "a cache\n")
    write(path / ".kata" / "reports" / "r.json", "one\n")
    assert ".kata/reports/r.json" in why(call(kit, "sweep").data["kept"], path)
    write(saved / ".kata" / "reports" / "r.json", "another\n")
    assert ".kata/reports/r.json" in why(call(kit, "sweep").data["kept"], path)
    write(saved / ".kata" / "reports" / "r.json", "one\n")
    call(kit, "sweep")
    assert not path.exists() and (saved / ".kata" / "reports" / "r.json").read_text() == "one\n"


def test_a12_9_the_rest_is_kept_while_a_program_uses_it_or_holds_another_repository(tmp_path, monkeypatch):
    kit = Kit(tmp_path, ONE, landed=("T1",))
    path = half_remove(kit)
    with monkeypatch.context() as patch:
        runs_in(patch, path)
        assert "vim (4242)" in why(call(kit, "sweep").data["kept"], path)
    write(path / "node_modules" / "x" / ".git" / "HEAD", "ref: refs/heads/main\n")
    assert "node_modules/x/.git" in why(call(kit, "sweep").data["kept"], path)
    assert (path / "README.md").exists()


@posix
def test_a12_9_a_link_in_the_rest_is_never_followed(tmp_path):
    kit = Kit(tmp_path, ONE, landed=("T1",), files=IGNORE)
    path = half_remove(kit)
    precious = kit.top / "precious"
    write(precious / "file.txt", "keep\n")
    (path / "node_modules").mkdir()
    os.symlink(precious, path / "node_modules" / "link")
    assert str(path) in names(call(kit, "sweep").data["removed"])
    assert (precious / "file.txt").read_text() == "keep\n"
    # and a folder that was replaced by a link is not a folder of this run
    kit.do(lambda run: next(item for item in run.record["items"] if item["name"] == str(path)).update(state="removing"))
    os.symlink(precious, path)
    assert "a link leads to it" in why(call(kit, "sweep").data["kept"], path)
    assert (precious / "file.txt").exists()


def test_a12_9_a_file_that_appears_during_the_deletion_stays(tmp_path, monkeypatch):
    kit = Kit(tmp_path, ONE, landed=("T1",))
    path = half_remove(kit)
    real, seen = krun_sweep.remove_in, []

    def remove(root: Path, rel: str) -> None:
        if not seen:
            write(path / "late.txt", "new work\n")
        seen.append(rel)
        real(root, rel)
    monkeypatch.setattr(krun_sweep, "remove_in", remove)
    assert "not empty" in why(call(kit, "sweep").data["kept"], path)
    assert everything(path) == {"late.txt": "new work\n"}


def test_a12_9_a_git_file_that_leads_elsewhere_is_somebody_elses(tmp_path):
    kit = Kit(tmp_path, ONE, landed=("T1",))
    path = half_remove(kit)
    write(path / ".git", f"gitdir: {kit.top / 'other' / '.git'}\n")
    assert ".git" in why(call(kit, "sweep").data["kept"], path)
    assert (path / "README.md").exists()


@pytest.mark.parametrize(("name", "goes"), [
    ("lib/dist/out.js", True), ("web/dist/out.js", True), ("web/deep/dist/out.js", False), ("build/out.js", False), ("build/x.cache", False),
])
def test_a12_9_build_output_in_the_rest_follows_the_same_rules(tmp_path, name, goes):
    """In the task's own files it must be declared, and elsewhere Git must ignore the folder, not only the file."""
    kit = Kit(tmp_path, {"T1": {"ownership": ["web/"], "build_outputs": ["web/dist/"]}}, landed=("T1",), files=IGNORE)
    path = half_remove(kit)
    write(path / name, "x")
    call(kit, "sweep")
    assert path.exists() != goes
    if goes:
        return
    assert name in kit.item(path)["why"]


def test_a12_9_the_rest_of_a_task_that_left_the_plan_counts_as_its_own_work(tmp_path):
    kit = Kit(tmp_path, ONE, landed=("T1",), files=IGNORE)
    path = half_remove(kit)
    write(path / "lib" / "dist" / "out.js", "x")
    kit.do(lambda run: run.record["tasks"].update(T9=run.record["tasks"].pop("T1")))
    assert "lib/dist/out.js" in why(call(kit, "sweep").data["kept"], path)


def test_a12_9_converted_line_ends_count_as_the_same_content(tmp_path):
    kit = Kit(tmp_path, ONE, landed=("T1",), files={**IGNORE, ".gitattributes": "*.md text eol=crlf\n"})
    path = half_remove(kit)
    write(path / "README.md", "sample\r\n")
    call(kit, "sweep")
    assert not path.exists()


def test_a12_9_without_a_recorded_commit_nothing_is_compared_or_deleted(tmp_path):
    kit = Kit(tmp_path, ONE, landed=("T1",))
    path = half_remove(kit)
    kit.do(lambda run: run.record["tasks"].clear())
    result = call(kit, "sweep")
    assert result.exit == 5 and "names no commit" in why(result.data["unexplained"], path)
    assert (path / "README.md").exists()


# --------------------------------------------------------------------------- #
# After a crash (A12.4)
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(("point", "times"), [
    ("record-saved", 1), ("item-planned", 1), ("item-planned", 2), ("item-created", 1), ("item-created", 2),
])
def test_a12_4_a_start_killed_at_any_point_leaves_nothing_unexplained(tmp_path, point, times):
    kit = Kit(tmp_path, ONE)
    with pytest.raises(Stop):
        kit.start(deps=make_deps(install_root=kit.top / "install", fault=stop_at(point, times)))
    result = call(kit, "sweep")
    assert result.exit == 0 and not [item for item in kit.record["items"] if item["state"] == "planned"]
    for item in kit.record["items"]:
        exists = item["name"] in kit.branches() if item["type"] == "branch" else os.path.lexists(item["name"])
        assert exists == (item["state"] != "removed"), item


@pytest.mark.parametrize("times", range(1, 8))
def test_a12_4_a_sweep_killed_at_any_point_is_finished_by_the_next(tmp_path, times):
    kit = Kit(tmp_path, TWO, landed=("T1",))
    call(kit, "register-copy", purpose="mutation")
    write(outside(kit, "checks") / "copies" / "a" / "x.py", "x")
    kit.start("T2")
    write(kit.path("T2") / "b.txt", "work\n")
    path = kit.path()
    try:
        call(kit, "sweep", deps=make_deps(install_root=kit.top / "install", fault=stop_at("record-saved", times)))
    except Stop:
        pass
    assert call(kit, "sweep").exit == 0
    assert not path.exists() and not (outside(kit, "checks") / "copies").exists()
    assert (kit.path("T2") / "b.txt").read_text() == "work\n" and kit.state("T2") == "running"


@pytest.mark.parametrize("times", [1, 2, 3, 5, 8, 10])
def test_a12_4_a_close_killed_at_any_point_is_finished_by_the_next(tmp_path, times):
    kit = full_kit(tmp_path)
    with pytest.raises(Stop):
        close(kit, deps=make_deps(install_root=kit.top / "install", fault=stop_at("record-saved", times)))
    assert is_locked(kit)
    assert close(kit).exit == 0
    assert_closed(kit)


# --------------------------------------------------------------------------- #
# Copies
# --------------------------------------------------------------------------- #


def test_l19_mutation_copies_are_recorded_before_they_are_made_and_swept(tmp_path):
    kit = Kit(tmp_path, ONE)
    folder = outside(kit, "checks") / "copies"
    with pytest.raises(Stop):
        call(kit, "register-copy", purpose="mutation", deps=make_deps(install_root=kit.top / "install", fault=stop_at("item-planned")))
    assert kit.item(folder, "copy")["state"] == "planned" and not folder.exists()
    first = call(kit, "register-copy", purpose="mutation", path=None).data
    assert first["path"] == str(folder) and folder.is_dir() and not folder.is_relative_to(kit.repo)
    assert call(kit, "register-copy", purpose="mutation").data == first
    write(folder / "m1" / "a.txt", "mutated\n")
    assert str(folder) in names(call(kit, "sweep").data["removed"])
    assert not folder.exists() and kit.item(folder, "copy")["state"] == "removed"
    assert call(kit, "register-copy", purpose="mutation").data["path"] == str(folder)


def test_l19_a_folder_for_copies_that_is_still_in_use_is_not_given_out_again(tmp_path, monkeypatch):
    kit = Kit(tmp_path, ONE)
    folder = Path(call(kit, "register-copy", purpose="mutation").data["path"])
    with monkeypatch.context() as patch:
        patch.setattr(kw, "_delete_all", lambda root, rel: [rel])
        assert "still in use" in why(call(kit, "sweep").data["kept"], folder)
        with refused("still-in-use", str(folder)):
            call(kit, "register-copy", purpose="mutation")
    assert call(kit, "register-copy", purpose="mutation").data["path"] == str(folder) and folder.is_dir()


def test_l19_a_benchmark_copy_is_listed_and_never_deleted(tmp_path):
    kit = Kit(tmp_path, ONE)
    folder = kit.top / "bench" / "copies"  # its name alone makes it no mutation copy
    write(folder / "x.txt", "x")
    assert call(kit, "register-copy", purpose="benchmark", path=str(folder)).data["path"] == str(folder)
    for result in (call(kit, "sweep"), close(kit)):
        assert result.exit == 0 and "never deletes" in why(result.data["kept"], folder)
    assert (folder / "x.txt").exists()


def test_l19_copies_that_a_check_made_in_a_worktree_go_and_those_of_a_running_task_stay(tmp_path):
    kit = Kit(tmp_path, TWO, landed=("T1",))
    kit.start("T2")
    folders = [kit.path(task) / ".kata" / "copies" for task in ("T1", "T2")]
    for folder in folders:
        write(folder / "c" / "x.txt", "x")
        kit.do(lambda run, name=str(folder): krun_record.set_item(run, krun_record.plan_item(run, "copy", name, "copies"), "created"))
    data = call(kit, "sweep").data
    assert not kit.path("T1").exists() and "T2 is running" in why(data["kept"], folders[1])
    assert (folders[1] / "c" / "x.txt").exists()


@pytest.mark.parametrize(("args", "code"), [
    ({"purpose": "mutation", "path": "/x"}, "bad-arguments"), ({"purpose": "other"}, "bad-purpose"),
    ({"purpose": "benchmark"}, "bad-path"), ({"purpose": "benchmark", "path": "bench"}, "bad-path"),
])
def test_l32_register_copy_refuses_wrong_arguments(tmp_path, args, code):
    kit = Kit(tmp_path, ONE)
    before = kit.record
    with refused(code):
        call(kit, "register-copy", **args)
    assert kit.record == before


def test_l19_a_benchmark_copy_cannot_hide_files_of_the_project(tmp_path):
    kit = Kit(tmp_path, ONE, files={"src/a.py": "a\n"})
    for folder in (kit.repo, kit.top, kit.repo / "src", kit.repo / ".git", kit.repo / ".git" / "x"):
        with refused("bad-path"):
            call(kit, "register-copy", purpose="benchmark", path=str(folder))
    assert not [item for item in kit.record["items"] if item["type"] == "copy"]


# --------------------------------------------------------------------------- #
# Leftovers that nobody can explain (A12.7)
# --------------------------------------------------------------------------- #


def test_a12_7_a_leftover_without_an_explanation_exits_5_and_the_lock_is_released(tmp_path):
    kit = Kit(tmp_path, ONE, landed=("T1",))
    strange = [kit.integration.parent / "strange", outside(kit, "checks") / "strange", outside(kit, "packages") / "9"]
    for folder in strange:
        write(folder / "file.txt", "whose?\n")
    plain_git(kit.repo, "worktree", "add", "-q", "-b", f"kata/{RUN_ID}/task/T9", str(kit.top / "elsewhere"))
    result = call(kit, "sweep")
    assert result.exit == 5 and names(result.data["unexplained"]) == {str(path) for path in (*strange[:2], kit.top / "elsewhere")}
    assert "strange" in result.notes[0] and is_locked(kit)
    result = close(kit)
    assert result.exit == 5 and names(result.data["unexplained"]) == {str(path) for path in (*strange, kit.top / "elsewhere")}
    assert result.data["lock"] == "released" and not is_locked(kit)
    assert all((folder / "file.txt").exists() for folder in strange) and (kit.top / "elsewhere" / "README.md").exists()


def test_a12_7_a_recorded_worktree_that_belongs_to_nothing_is_unexplained(tmp_path):
    kit = Kit(tmp_path, ONE)
    path = kit.integration.parent / "T9"
    plain_git(kit.repo, "worktree", "add", "-q", "--detach", str(path))
    kit.do(lambda run: krun_record.set_item(run, krun_record.plan_item(run, "worktree", str(path), "?"), "created"))
    result = call(kit, "sweep")
    assert result.exit == 5 and "names no task" in why(result.data["unexplained"], path) and path.exists()


@pytest.mark.parametrize("step", ["_sweep", "_remove_packages", "_remove_integration", "_remove_empty_places", "compare_references",
                                  "_remove_push_block", "_remove_safety_copy"])
def test_a12_7_a_step_that_fails_does_not_keep_the_lock(tmp_path, monkeypatch, step):
    kit = full_kit(tmp_path)

    def fails(*args: object, **named: object) -> None:
        raise Refusal("git-failed", "Git said no")
    monkeypatch.setattr(krun_sweep, step, fails)
    result = close(kit)
    assert result.exit == 5 and [entry["why"] for entry in result.data["unexplained"] if entry["why"] == "Git said no"]
    assert not is_locked(kit)


def test_l22_a_folder_that_a_stopped_proof_left_goes_only_when_it_holds_nothing_else(tmp_path):
    kit = Kit(tmp_path, ONE)
    beside = kit.integration.parent
    left, other, full = (beside / f".kata-probe-{letter * 16}" for letter in "abc")
    write(left / "made-by-kata", "")
    write(left / left.name, "")
    other.mkdir()
    write(full / "made-by-kata", "somebody wrote here")
    result = call(kit, "sweep")
    assert result.exit == 5 and names(result.data["unexplained"]) == {str(full)}
    assert {str(left), str(other)} <= names(result.data["removed"])
    assert not left.exists() and not other.exists() and (full / "made-by-kata").exists()


# --------------------------------------------------------------------------- #
# Closing
# --------------------------------------------------------------------------- #


def full_kit(tmp_path: Path) -> Kit:
    """A run with everything that ``close`` removes: worktrees, packages, copies, push block and safety copy."""
    kit = Kit(tmp_path, ONE, landed=("T1",))
    call(kit, "register-copy", purpose="mutation")

    def make(run: Run) -> None:
        folder = outside(kit, "packages") / "1"
        item = krun_record.plan_item(run, "packages", str(folder), "npm")
        write(folder / "node_modules" / "x" / "index.js", "x")
        krun_record.set_item(run, item, "created")
        run.record["packages"]["set"] = str(folder)
        item = krun_record.plan_item(run, "hook", krun_pushblock.planned(run.repo, RUN_ID)["path"], "push block")
        run.record["pushBlock"] = krun_pushblock.install(run.repo, RUN_ID)
        krun_record.set_item(run, item, "created")
        data = (kit.repo / "README.md").read_bytes()
        krun_env.write_in(run.dir, "safety/files/README.md", data)
        run.record["refsAtStart"] = {f"refs/heads/{name}": tip for name, tip in kit.branches().items() if not name.startswith("kata/")}
    kit.do(make)
    write(kit.dir / "safety" / "manifest.json", json.dumps({"files": {"README.md": krun_fingerprint._entry(kit.repo, "README.md")}}))
    commits = [kit.attempt()["tip"], kit.record["integration"]["commit"]]
    write(kit.dir / "actions.jsonl", "".join(json.dumps({"op": "x", "commit": commit}) + "\n" for commit in commits))
    return kit


def assert_closed(kit: Kit) -> None:
    assert not is_locked(kit) and not (kit.repo / ".kata" / "worktrees" / RUN_ID).exists()
    assert not outside(kit, "packages").parent.exists() and not outside(kit, "checks").parent.exists()
    assert not (kit.repo / ".git" / "hooks" / "pre-push").exists() and not (kit.dir / "safety").exists()
    assert kit.listed().count("worktree ") == 1
    assert {item["state"] for item in kit.record["items"] if item["type"] != "branch"} == {"removed"}
    assert {f"kata/{RUN_ID}/integration", f"kata/{RUN_ID}/task/T1"} <= set(kit.branches())
    assert kit.record["pushBlock"]["state"] == "removed"


def test_l19_close_removes_everything_of_the_run_in_the_order_of_the_design(tmp_path, monkeypatch):
    kit, order = full_kit(tmp_path), []
    neighbour = outside(kit, "packages").parents[1] / "other-project" / "run" / "1"
    write(neighbour / "x", "x")
    steps = ("_sweep", "_remove_packages", "_remove_integration", "compare_references", "_remove_push_block", "_remove_safety_copy")
    for name in steps:
        def watched(*args: object, _name: str = name, _real: Callable = getattr(krun_sweep, name), **named: object) -> object:
            order.append(_name)
            assert is_locked(kit)
            return _real(*args, **named)
        monkeypatch.setattr(krun_sweep, name, watched)
    result = close(kit)
    assert order == list(steps)
    assert result.exit == 0 and result.data["unexplained"] == [] and result.data["kept"] == [] and result.data["references"] == []
    assert (result.data["pushBlock"], result.data["safetyCopy"], result.data["lock"], result.data["incomplete"]) == ("removed", "removed", "released", False)
    assert_closed(kit)
    assert (neighbour / "x").exists()
    entry = json.loads((kit.dir / "sweep.json").read_text())[-1]
    assert entry["op"] == "close" and entry["lock"] == "released"
    with refused("run-closed"):
        close(kit)


def test_l32_an_incomplete_close_keeps_what_the_next_session_needs(tmp_path):
    kit = full_kit(tmp_path)
    result = close(kit, incomplete=True)
    assert result.exit == 0 and result.data["lock"] == "kept" and is_locked(kit)
    assert names(result.data["kept"]) == {str(kit.integration), str(outside(kit, "packages") / "1")}
    assert kit.integration.exists() and (kit.repo / ".git" / "hooks" / "pre-push").exists() and (kit.dir / "safety").exists()
    assert result.data["pushBlock"] == "active" and result.data["safetyCopy"] == "kept"
    assert not kit.path().exists()  # finished work is cleaned up


def test_l32_parked_work_survives_every_close(tmp_path):
    kit = Kit(tmp_path, TWO, landed=("T1",))
    kit.start("T2")
    write(kit.path("T2") / "b.txt", "half\n")
    kit.stopped("T2")
    kit.do(lambda run: krun_record.ask(run, "task", "Which one?", task="T2"))
    for incomplete in (True, False):
        result = close(kit, incomplete=incomplete)
        assert result.exit == 0 and "not merged" in why(result.data["kept"], kit.path("T2"))
        assert (kit.path("T2") / "b.txt").read_text() == "half\n"
    assert kit.state("T2") == "parked"


def test_l6_a_normal_close_waits_for_workers(tmp_path):
    kit = Kit(tmp_path, ONE)
    kit.start()
    with refused("still-running", "T1"):
        close(kit)
    kit.do(lambda run: krun_record.ask(run, "task", "Which one?", task="T1"))
    with refused("still-running", "T1"):  # parked while its worker may still write
        close(kit)
    assert is_locked(kit) and close(kit, incomplete=True).exit == 0
    kit.stop_check()
    assert close(kit).exit == 0 and not is_locked(kit) and kit.path().exists()


def test_l28_packages_stay_while_a_kept_worktree_links_to_them(tmp_path):
    kit = full_kit(tmp_path)
    folder, path = outside(kit, "packages") / "1", kit.path()

    def link(run: Run) -> None:
        krun_record.set_item(run, krun_record.plan_item(run, "links", str(path), "package links"), "created")
        run.record["packages"]["links"][str(path)] = package_links.link_tree(folder, path)
    write(folder / "package.json", '{"dependencies": {"x": "1"}}')
    write(path / "package.json", '{"dependencies": {"x": "1"}}')  # and this makes it dirty
    kit.do(link)
    result = close(kit)
    assert "link to it" in why(result.data["kept"], folder) and (folder / "node_modules" / "x" / "index.js").exists()
    assert result.exit == 0 and path.exists() and not kit.integration.exists()


def test_l28_packages_stay_for_an_integration_worktree_that_stays(tmp_path):
    kit = full_kit(tmp_path)
    folder = outside(kit, "packages") / "1"

    def link(run: Run) -> None:
        krun_record.set_item(run, krun_record.plan_item(run, "links", str(kit.integration), "package links"), "created")
        run.record["packages"]["links"][str(kit.integration)] = {"node_modules/x": str(folder / "node_modules" / "x")}
    kit.do(link)
    write(kit.integration / "report.md", "not committed\n")
    result = close(kit)
    assert str(kit.integration) in why(result.data["kept"], folder) and (folder / "node_modules" / "x" / "index.js").exists()
    assert kit.item(folder, "packages")["state"] == "kept" and result.exit == 0


def test_l28_a_package_folder_outside_the_runs_own_place_is_never_deleted(tmp_path):
    kit = Kit(tmp_path, ONE)
    folder = kit.top / "install" / "packages" / "other" / "run" / "1"
    write(folder / "x", "x")
    kit.do(lambda run: krun_record.set_item(run, krun_record.plan_item(run, "packages", str(folder), "npm"), "created"))
    result = close(kit)
    assert result.exit == 5 and str(folder) in names(result.data["unexplained"]) and (folder / "x").exists()


def test_l19_a_changed_integration_worktree_stays_when_the_run_is_closed(tmp_path):
    kit = Kit(tmp_path, ONE, landed=("T1",))
    write(kit.integration / "report.md", "not committed\n")
    result = close(kit)
    assert result.exit == 0 and "report.md" in why(result.data["kept"], kit.integration)
    assert (kit.integration / "report.md").exists() and not is_locked(kit)


def test_l15_the_safety_copy_stays_when_a_file_changed(tmp_path):
    kit = full_kit(tmp_path)
    write(kit.repo / "README.md", "edited\n")
    result = close(kit)
    assert result.exit == 0 and "README.md" in why(result.data["kept"], kit.dir / "safety") and result.data["safetyCopy"] == "kept"
    assert (kit.dir / "safety" / "files" / "README.md").read_text() == "sample\n"
    assert any("safety copy" in note for note in result.notes)


def test_l15_a_safety_copy_without_its_list_is_kept(tmp_path):
    kit = full_kit(tmp_path)
    (kit.dir / "safety" / "manifest.json").unlink()
    assert "no manifest" in why(close(kit).data["kept"], kit.dir / "safety")
    assert (kit.dir / "safety" / "files" / "README.md").exists()


def test_l34_a_changed_push_hook_is_left_in_place(tmp_path):
    kit = full_kit(tmp_path)
    hook = kit.repo / ".git" / "hooks" / "pre-push"
    hook.write_text("#!/bin/sh\necho mine\n")
    result = close(kit)
    assert result.data["pushBlock"] == "no longer active" and str(hook) in names(result.data["kept"]) and result.exit == 0
    assert hook.read_text() == "#!/bin/sh\necho mine\n" and not is_locked(kit)


def test_l34_a_push_block_that_a_stopped_begin_left_is_removed(tmp_path):
    kit = Kit(tmp_path, ONE)
    krun_pushblock.install(kit.repo, RUN_ID)
    assert kit.record["pushBlock"] is None
    assert close(kit).data["pushBlock"] == "removed" and not (kit.repo / ".git" / "hooks" / "pre-push").exists()


# --------------------------------------------------------------------------- #
# Closing the run of another session (L6)
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("answer", [None, "", "  "])
def test_a4_7_an_old_run_is_not_closed_without_the_operators_words(tmp_path, answer):
    kit = full_kit(tmp_path)
    before, files = kit.record, everything(kit.repo)
    with refused("no-answer"):
        call(kit, "close-old", session="other", operator_confirms=answer)
    assert is_locked(kit) and kit.record == before and everything(kit.repo) == files


def test_a4_7_an_old_run_is_closed_after_the_answer_and_an_empty_search(tmp_path):
    kit = Kit(tmp_path, TWO, landed=("T1",))
    kit.start("T2")
    write(kit.path("T2") / "b.txt", "unfinished\n")
    with refused("other-session"):
        close(kit, session="other")
    result = call(kit, "close-old", session="other", operator_confirms="yes, it has ended")
    assert result.exit == 0 and not is_locked(kit)
    assert (result.data["processCheck"], result.data["confirmed"]) == ("confirmed", "yes, it has ended")
    assert json.loads((kit.dir / "sweep.json").read_text())[-1]["processCheck"] == "confirmed"
    assert "not merged" in why(result.data["kept"], kit.path("T2")) and (kit.path("T2") / "b.txt").exists()
    assert (kit.state("T2"), kit.attempt("T2")["stop"]) == ("unverified", "confirmed")
    assert not kit.path("T1").exists() and not kit.integration.exists()


def test_a4_7_an_old_run_stays_locked_while_a_program_may_run(tmp_path, monkeypatch):
    kit = Kit(tmp_path, ONE)
    kit.start()
    before = kit.record
    with monkeypatch.context() as patch:
        runs_in(patch, kit.path(), "node")
        with refused("still-running", "node (4242)"):
            call(kit, "close-old", session="other", operator_confirms="yes")

    def cannot() -> None:
        raise krun_process.CannotInspect("lsof failed")
    with monkeypatch.context() as patch:
        patch.setattr(krun_process, "list_processes", cannot)
        with refused("may-be-running"):
            call(kit, "close-old", session="other", operator_confirms="yes")
    assert is_locked(kit) and kit.record == before


def test_a4_7_where_nothing_can_be_looked_up_the_answer_is_enough_and_not_called_verified(tmp_path, monkeypatch):
    kit = Kit(tmp_path, ONE)
    kit.start()
    monkeypatch.setattr(krun_process, "can_inspect", lambda: False)
    with refused("no-answer"):
        call(kit, "close-old", session="other", operator_confirms=None)
    result = call(kit, "close-old", session="other", operator_confirms="yes")
    assert result.data["processCheck"] == "operator-stated, not verified"
    assert json.loads((kit.dir / "sweep.json").read_text())[-1]["processCheck"] == "operator-stated, not verified"
    assert kit.attempt()["stop"] == "operator-stated" and not is_locked(kit) and kit.path().exists()


def test_l6_a_run_whose_begin_was_killed_can_be_closed(tmp_path):
    kit = Kit(tmp_path, ONE, integration=False)
    with pytest.raises(Stop):
        kit.do(kw.create_integration, deps=make_deps(install_root=kit.top / "install", fault=stop_at("item-planned", 2)))
    for made in (kit, Kit(tmp_path / "earlier", ONE, integration=False)):  # the second one never got to the worktree
        result = call(made, "close-old", session="other", operator_confirms="yes")
        assert result.exit == 0 and result.data["references"] == [] and not is_locked(made)
        assert {item["state"] for item in made.record["items"]} <= {"removed"}


# --------------------------------------------------------------------------- #
# References (L46)
# --------------------------------------------------------------------------- #


def compared(kit: Kit) -> dict[str, str]:
    return {entry["name"]: entry["why"] for entry in kit.do(krun_sweep.compare_references)}


def test_t_l46_every_change_that_the_log_does_not_explain_is_flagged(tmp_path):
    kit = full_kit(tmp_path)
    assert compared(kit) == {}
    first, tip = kit.tip("main"), kit.record["integration"]["commit"]
    plain_git(kit.repo, "update-ref", "refs/remotes/origin/main", first)
    plain_git(kit.repo, "tag", "v1")
    plain_git(kit.repo, "branch", "mine")
    plain_git(kit.repo, "update-ref", "refs/heads/main", tip)  # a logged commit explains nothing about another branch
    plain_git(kit.repo, "update-ref", "refs/kata/other", first)
    assert compared(kit) == {"refs/remotes/origin/main": "it is new", "refs/tags/v1": "it is new", "refs/heads/mine": "it is new",
                             "refs/heads/main": "it changed"}
    result = close(kit)
    assert result.exit == 0 and any("refs/tags/v1" in note for note in result.notes)  # flagged, and not a leftover
    assert next(entry for entry in result.data["references"] if entry["name"] == "refs/heads/main") == {
        "name": "refs/heads/main", "before": first, "after": tip, "why": "it changed"}


def test_t_l46_a_reference_that_is_gone_is_flagged(tmp_path):
    kit = full_kit(tmp_path)
    kit.do(lambda run: run.record["refsAtStart"].update({"refs/tags/v0": "1" * 40}))
    plain_git(kit.repo, "worktree", "remove", str(kit.path()))
    plain_git(kit.repo, "branch", "-D", f"kata/{RUN_ID}/task/T1")
    assert compared(kit) == {"refs/tags/v0": "it is gone", f"refs/heads/kata/{RUN_ID}/task/T1": "a branch of this run is gone"}


def test_t_l46_a_commit_on_a_branch_of_the_run_needs_its_line_in_the_log(tmp_path):
    kit = full_kit(tmp_path)
    log = kit.dir / "actions.jsonl"
    lines = log.read_text().splitlines()
    log.write_text(lines[0] + "\n" + lines[1][:-9])  # the second line is damaged
    assert compared(kit) == {f"refs/heads/kata/{RUN_ID}/integration": "no logged command made this commit"}
    log.unlink()
    assert set(compared(kit)) == {f"refs/heads/kata/{RUN_ID}/integration", f"refs/heads/kata/{RUN_ID}/task/T1"}


def test_l46_commits_of_claude_codes_own_workers_are_expected(tmp_path):
    kit = Kit(tmp_path, ONE, host="claude")
    kit.start()
    plain_git(kit.path(), "commit", "-q", "--allow-empty", "-m", "by the worker")
    assert compared(kit) == {}
    kit = Kit(tmp_path / "codex", ONE)
    kit.start()
    plain_git(kit.path(), "commit", "-q", "--allow-empty", "-m", "by a worker")
    assert set(compared(kit)) == {f"refs/heads/kata/{RUN_ID}/task/T1"}


# --------------------------------------------------------------------------- #
# Deleting only inside recorded places
# --------------------------------------------------------------------------- #


def test_e_a_copy_with_a_changed_name_in_the_record_is_not_deleted(tmp_path):
    kit = Kit(tmp_path, ONE)
    victims = [kit.top / "copies", kit.top / "other" / ".kata" / "copies", outside(kit, "checks") / "x" / "copies"]
    for folder in victims:
        write(folder / "x", "x")
        kit.do(lambda run, name=str(folder): krun_record.set_item(run, krun_record.plan_item(run, "copy", name, "mutation copies"), "created"))
    call(kit, "sweep")
    close(kit)
    assert all((folder / "x").exists() for folder in victims)


@posix
def test_e_a_link_above_a_recorded_folder_leads_no_deletion_elsewhere(tmp_path):
    kit = Kit(tmp_path, TWO, landed=("T1",))
    kit.start("T2")
    kit.stopped("T2")
    copies, precious = kit.path("T2") / ".kata" / "copies", kit.top / "precious"
    kit.do(lambda run: krun_record.set_item(run, krun_record.plan_item(run, "copy", str(copies), "copies"), "created"))
    write(precious / "copies" / "file.txt", "keep\n")
    os.symlink(precious, kit.path("T2") / ".kata")  # by the worker
    assert "is a link" in why(call(kit, "sweep").data["kept"], copies)
    assert (precious / "copies" / "file.txt").exists()


@posix
def test_e_a_link_above_the_worktrees_keeps_the_rest_of_one(tmp_path):
    kit = Kit(tmp_path, ONE, landed=("T1",))
    path = half_remove(kit)
    moved = kit.top / "moved"
    os.rename(path.parent, moved)
    os.symlink(moved, path.parent)
    result = call(kit, "sweep")
    assert "a link leads to it" in why(result.data["kept"], path) and (moved / "T1" / "README.md").exists()


def test_e_a_sweep_leaves_a_missing_foreign_worktree_and_its_record_alone(tmp_path):
    kit = Kit(tmp_path, ONE, landed=("T1",))
    foreign = kit.top / "foreign"
    plain_git(kit.repo, "worktree", "add", "-q", "--detach", str(foreign))
    shutil.rmtree(foreign)
    assert call(kit, "sweep").exit == 0 and str(foreign) in kit.listed()


def test_l20_the_ignore_rules_of_the_project_decide_and_its_index_stays(tmp_path):
    kit = Kit(tmp_path, ONE, files={".gitignore": ".kata/\n/INTENT.md\n/kata.config\ndist/\nout/*\n!out/keep\n"})
    write(kit.repo / "dist" / "real.js", "x")  # it exists in <main>, the others do not
    index = kit.repo / ".git" / "index"
    before = (index.read_bytes(), index.stat().st_mtime_ns)
    ask = ["dist/real.js", "a/dist/x y.js", "out/b", "out/keep", "README.md", "new.txt", "dist/two\nlines"]
    assert kit.do(krun_sweep._ignored_names, ask) == {"dist/real.js", "a/dist/x y.js", "out/b"}
    assert (index.read_bytes(), index.stat().st_mtime_ns) == before and not list(kit.dir.glob("*.index*"))
    assert plain_git(kit.repo, "status", "--porcelain") == ""


def test_l19_objects_are_named_as_git_names_them(tmp_path):
    kit = Kit(tmp_path, ONE)
    blob = plain_git(kit.repo, "rev-parse", "HEAD:README.md")
    assert krun_sweep._object_id(b"sample\n", blob) == blob
    assert krun_sweep._object_id(b"x", "0" * 64) == hashlib.sha256(b"blob 1\0x").hexdigest()
