"""Tests for tools/project_copy.py and tools/disk_space.py: one copy for each worker, and none that stays (bounded-disk B3, B4, B7)."""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import disk_space
import mutation_run
import project_copy

TAG = b"Signature: 8a477f597d28d172789f06886806bc55\n"
posix = pytest.mark.skipif(os.name == "nt", reason="needs POSIX")


@pytest.fixture
def project(tmp_path, monkeypatch) -> Path:
    for name in ("KATA_COPY_ROOT", "KATA_PACKAGE_SOURCE", disk_space.VARIABLE):
        monkeypatch.delenv(name, raising=False)
    root = Path(os.path.realpath(tmp_path)) / "project"
    write(root / "pyproject.toml", "[project]\n")
    write(root / "a.py", "one = 1\ntwo = 2\nthree = 3\n")
    write(root / "sub" / "data.txt", "data")
    monkeypatch.setenv("KATA_COPY_ROOT", str(tmp_path / "copies"))
    return root


def write(path: Path, text: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text if isinstance(text, bytes) else text.encode())


def specs(project: Path, *lines: str) -> list[dict]:
    return [{"source_path": str(project / "a.py"), "asserted_line": line, "test_cmd": "x"} for line in lines]


def files(root: Path) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def copies(project: Path) -> list[Path]:
    folder = project.parent / "copies"
    return sorted(folder.iterdir()) if folder.exists() else []


def make(project: Path) -> project_copy.ProjectCopy:
    (project.parent / "copies").mkdir(exist_ok=True)
    return project_copy.ProjectCopy(project, str(project.parent / "copies"), None)


# one copy for each worker


def test_b3_many_proofs_use_one_copy_and_each_starts_from_the_project(project):
    seen, before = [], files(project)

    def runner(cmd, cwd):
        seen.append((cwd, files(Path(cwd))))
        write(Path(cwd) / "left" / "by-a-test", "x")
        write(Path(cwd) / "sub" / "data.txt", "changed")
        (Path(cwd) / "pyproject.toml").unlink(missing_ok=True)
        return True

    mutation_run.prove_many(specs(project, "one = 1", "two = 2", "three = 3"), runner=runner)
    assert len({cwd for cwd, _ in seen}) == 1 and len(seen) == 6
    assert [state for _, state in seen[::2]] == [before] * 3
    assert files(project) == before and copies(project) == []


def test_b3_as_many_copies_as_workers_and_no_more_than_proofs(project):
    seen, together = set(), threading.Barrier(2, timeout=20)

    def runner(cmd, cwd):
        if cwd not in seen:
            seen.add(cwd)
            together.wait()
        return True

    mutation_run.prove_many(specs(project, *["one = 1", "two = 2", "three = 3"] * 3), runner=runner, workers=2)
    assert len(seen) == 2 and copies(project) == []
    seen.clear()
    mutation_run.prove_many(specs(project, "one = 1"), runner=lambda cmd, cwd: not seen.add(cwd), workers=8)
    assert len(seen) == 1


def test_b3_marked_build_output_is_not_copied_but_stays_for_the_next_proof(project):
    write(project / "target" / "CACHEDIR.TAG", TAG)
    write(project / "target" / "big", "from the project")
    write(project / "notes" / "CACHEDIR.TAG", "just a name")
    write(project / "fixtures" / "CACHEDIR.TAG", TAG)  # a part of the project that a test needs
    seen = []

    def runner(cmd, cwd):
        place = Path(cwd)
        seen.append((place / "target" / "built").exists())
        assert not (place / "target" / "big").exists() and (place / "notes" / "CACHEDIR.TAG").exists()
        assert (place / "fixtures" / "CACHEDIR.TAG").exists()
        write(place / "target" / "CACHEDIR.TAG", TAG)
        write(place / "target" / "built", "x")
        write(place / ".pytest_cache" / "CACHEDIR.TAG", TAG)  # remembers failures, so it must not stay
        return True

    def checks(cmd, cwd):
        if len(seen) % 2 == 0:
            assert not (Path(cwd) / ".pytest_cache").exists()
        return runner(cmd, cwd)

    mutation_run.prove_many(specs(project, "one = 1", "two = 2"), runner=checks)
    assert seen == [False, True, True, True]


def test_b3_a_restored_file_looks_new_to_a_build_tool(project):
    old = time.time() - 1000
    os.utime(project / "a.py", (old, old))
    copy = make(project)
    assert abs((copy.root / "a.py").stat().st_mtime - old) < 2
    write(copy.root / "a.py", "mutant")
    built = time.time()
    assert copy.restore() and (copy.root / "a.py").stat().st_mtime >= built - 0.05
    assert copy.remove()


def test_b3_the_copy_is_not_used_again_after_a_timeout_or_an_error(project, monkeypatch):
    seen = []

    def slow(cmd, **given):
        if isinstance(cmd, list):
            raise OSError("no Git here")
        seen.append(given["cwd"])
        raise subprocess.TimeoutExpired(cmd, 1)

    monkeypatch.setattr(mutation_run, "_place", lambda path, root: {})
    monkeypatch.setattr(mutation_run.subprocess, "run", slow)
    mutation_run.prove_many(specs(project, "one = 1", "two = 2"))
    assert len(set(seen)) == 2 and copies(project) == []

    def fails(cmd, cwd):
        raise RuntimeError("boom")
    with pytest.raises(RuntimeError):
        mutation_run.prove_many(specs(project, "one = 1"), runner=fails)
    assert copies(project) == []


def test_b3_a_source_file_that_changes_under_the_proofs_is_never_mixed_with_its_old_state(project, monkeypatch):
    seen = []

    def runner(cmd, cwd):
        seen.append((Path(cwd) / "a.py").read_text())
        write(project / "a.py", "one = 1\ntwo = 2\nthree = 4\n")
        return True

    mutation_run.prove_many(specs(project, "one = 1", "two = 2"), runner=runner)
    assert "three = 3" in seen[0] and "three = 4" in seen[2]
    monkeypatch.setattr(project_copy.ProjectCopy, "restore", lambda self: True)
    write(project / "a.py", "one = 1\ntwo = 2\nthree = 3\n")
    with pytest.raises(ValueError, match="was changed while proofs were running"):
        mutation_run.prove_many(specs(project, "one = 1", "two = 2"), runner=runner)
    assert copies(project) == []


def test_b3_a_copy_with_an_added_link_is_made_again(project):
    if os.name == "nt":
        pytest.skip("needs links")
    seen = []

    def runner(cmd, cwd):
        if cwd not in seen:
            seen.append(cwd)
            os.symlink(project, Path(cwd) / "way-back")
        return True

    mutation_run.prove_many(specs(project, "one = 1", "two = 2"), runner=runner)
    assert len(seen) == 2 and copies(project) == [] and (project / "a.py").exists()


def test_b4_a_red_baseline_in_a_used_copy_is_tried_again_in_a_new_one(project, monkeypatch):
    """What a mutant leaves can spoil the next proof in ways that no comparison of files sees."""
    monkeypatch.setattr(project_copy.ProjectCopy, "restore", lambda self: bool(write(self.root / "a.py", "one = 1\ntwo = 2\nthree = 3\n")) or True)

    def runner(cmd, cwd):
        fine = not (Path(cwd) / "left").exists()
        write(Path(cwd) / "left", "x")
        return fine and all(line in (Path(cwd) / "a.py").read_text() for line in ("one = 1", "two = 2"))

    def tidy(cmd, cwd):
        good = runner(cmd, cwd)
        if good:
            (Path(cwd) / "left").unlink()
        return good

    found = mutation_run.prove_many(specs(project, "one = 1", "two = 2"), runner=tidy)
    assert [one["nonVacuous"] for one in found] == [True, True] and copies(project) == []


def test_b4_python_does_not_run_the_old_compiled_file(project):
    write(project / "n.py", "def f(n):\n    if n < 0:\n        return 1\n    return 0\n")
    command = f'"{sys.executable}" -c "import n, sys; sys.exit(n.f(-1) != 1)"'
    one = {"source_path": str(project / "n.py"), "asserted_line": "    if n < 0:", "test_cmd": command}
    assert [found["nonVacuous"] for found in mutation_run.prove_many([one] * 4)] == [True] * 4


def test_b4_a_red_test_on_a_full_drive_proves_nothing(project, monkeypatch):
    def full_after_a_mutant(cmd, cwd):
        if "one = 1" in (Path(cwd) / "a.py").read_text():
            return True
        monkeypatch.setattr(disk_space, "usage", lambda place: (10_000_000, 500 * disk_space.GB))
        return False
    with pytest.raises(disk_space.NoRoom, match="proves nothing"):
        mutation_run.prove_many(specs(project, "one = 1"), runner=full_after_a_mutant)
    assert copies(project) == []


@posix
def test_b4_one_file_that_cannot_be_deleted_keeps_only_itself_and_the_lock_file(project, monkeypatch):
    copy, real = make(project), os.unlink
    held = copy.root / "sub" / "data.txt"

    def unlink(path, *args, **more):
        if os.path.basename(path) == "data.txt":
            raise PermissionError("in use")
        return real(path, *args, **more)
    monkeypatch.setattr(project_copy, "_WAITS", ())
    with monkeypatch.context() as patch:
        patch.setattr(os, "unlink", unlink)
        assert not copy.remove()
    assert files(copy.holder).keys() == {held.relative_to(copy.holder).as_posix(), "owner.lock"}
    assert project_copy.clear_dead(copy.holder.parent) == 1 and copies(project) == []


@posix
def test_b4_a_new_copy_that_another_start_takes_for_a_dead_one_is_made_again(project, monkeypatch):
    real, seen = project_copy.fcntl.flock, []

    def flock(handle, how):
        if not seen:
            seen.append(copies(project)[0])
            shutil.rmtree(seen[0])
        return real(handle, how)
    monkeypatch.setattr(project_copy.fcntl, "flock", flock)
    copy = make(project)
    assert copy.holder != seen[0] and (copy.holder / "owner.lock").exists() and project_copy.clear_dead(copy.holder.parent) == 0
    assert copy.remove()


def test_b10_a_path_of_more_than_260_characters_is_copied_measured_restored_and_deleted(project):
    deep = project / "/".join(["a-folder-with-a-rather-long-name-for-a-test"] * 6)
    os.makedirs(project_copy.long_path(deep))
    with open(project_copy.long_path(deep / "file.txt"), "w") as file:
        file.write("x" * 5000)
    copy = make(project)
    there = project_copy.long_path(copy.root / deep.relative_to(project) / "file.txt")
    assert len(there) > 260 and os.path.getsize(there) == 5000 and project_copy.size(copy.holder) > 5000
    with open(there, "w") as file:
        file.write("changed")
    assert copy.restore() and os.path.getsize(there) == 5000
    assert copy.remove() and copies(project) == []
    assert project_copy.delete_folder(project / "a-folder-with-a-rather-long-name-for-a-test")


# copies of dead processes

HOLD = """
import os, sys, time
sys.path.insert(0, sys.argv[1])
import project_copy
from pathlib import Path
copy = project_copy.ProjectCopy(Path(sys.argv[2]), sys.argv[3], None)
print(copy.holder, flush=True)
time.sleep(120)
"""


def test_b4_the_copy_of_a_killed_process_goes_with_the_next_start_and_a_living_one_stays(project):
    parent = project.parent / "copies"
    parent.mkdir()
    program = subprocess.Popen([sys.executable, "-B", "-c", HOLD, str(Path(project_copy.__file__).parent), str(project), str(parent)],
                               stdout=subprocess.PIPE, text=True)
    try:
        left = Path(program.stdout.readline().strip())
        assert left.is_dir() and project_copy.clear_dead(parent) == 0 and left.is_dir()
    finally:
        program.kill() if os.name == "nt" else os.kill(program.pid, signal.SIGKILL)
        program.wait()
        program.stdout.close()
    assert left.is_dir()
    mutation_run.prove_many(specs(project, "one = 1"), runner=lambda cmd, cwd: True)
    assert copies(project) == []


def test_b4_a_copy_of_an_older_kata_goes_after_a_day_and_what_is_not_a_copy_stays(project):
    parent = project.parent / "copies"
    old, new, other, named = (parent / f"kata-mutation-{name}" for name in ("old", "new", "other", "file"))
    for folder in (old, new, other):
        write(folder / "tree" / "x", "x")
    write(other / "work.txt", "somebody's")
    write(named, "a file")
    long_ago = time.time() - 2 * 24 * 3600
    for folder in (old, other):
        os.utime(folder, (long_ago, long_ago))
    assert project_copy.clear_dead(parent) == 1
    assert copies(project) == sorted([new, other, named])
    assert project_copy.clear_dead(parent / "missing") == 0


@posix
def test_b4_a_link_with_the_name_of_a_copy_is_not_followed(project):
    parent = project.parent / "copies"
    parent.mkdir()
    os.symlink(project, parent / "kata-mutation-link")
    assert project_copy.clear_dead(parent) == 0 and (project / "a.py").exists()


@posix
def test_b4_read_only_files_and_closed_folders_do_not_keep_a_copy(project):
    copy = make(project)
    write(copy.root / "closed" / "file", "x")
    (copy.root / "closed" / "file").chmod(0o400)
    (copy.root / "closed").chmod(0o000)
    assert copy.remove() and copies(project) == []


def test_b4_what_cannot_be_deleted_is_named(project, monkeypatch, capsys):
    copy = make(project)
    with monkeypatch.context() as patch:
        patch.setattr(project_copy.time, "sleep", lambda seconds: None)
        patch.setattr(project_copy.shutil, "rmtree", lambda *_, **__: None)
        assert copy.remove() is False
    assert str(copy.holder) in capsys.readouterr().err
    assert project_copy.clear_dead(copy.holder.parent) == 1


# free space


def test_b7_the_reserve_is_a_share_of_the_drive_with_a_limit():
    assert disk_space.reserve(100 * disk_space.GB, expected=9 * disk_space.GB) == 5 * disk_space.GB
    assert disk_space.reserve(4000 * disk_space.GB, expected=9 * disk_space.GB) == 20 * disk_space.GB
    assert disk_space.reserve(4000 * disk_space.GB) == 2 * disk_space.GB  # a small project on a large, nearly full drive
    assert disk_space.reserve(100, 0.5) == disk_space.GB // 2
    for text, value in (("", None), ("3", 3.0), ("0", 0.0), ("-1", None), ("inf", None), ("nan", None), ("much", None)):
        assert disk_space.named_reserve({disk_space.VARIABLE: text}) == value


def test_b7_missing_counts_what_is_needed_and_the_reserve(monkeypatch, tmp_path):
    monkeypatch.setattr(disk_space, "usage", lambda place: (30 * disk_space.GB, 1000 * disk_space.GB))
    assert disk_space.missing(tmp_path, 25 * disk_space.GB) == 0
    assert disk_space.missing(tmp_path, 15 * disk_space.GB, expected=5 * disk_space.GB) == 2 * disk_space.GB
    assert disk_space.missing(tmp_path, 15 * disk_space.GB, 0) == 0
    with pytest.raises(disk_space.NoRoom, match="30 GB free, which is 7.0 GB too little"):
        disk_space.require(tmp_path, 35 * disk_space.GB)


def test_b7_usage_answers_for_a_folder_that_is_not_there_yet(tmp_path):
    free, total = disk_space.usage(tmp_path / "not" / "yet")
    assert 0 < free <= total


def test_b7_a_copy_stops_before_the_drive_is_full_and_leaves_nothing(project, monkeypatch):
    monkeypatch.setenv(disk_space.VARIABLE, "1000000000")
    with pytest.raises(disk_space.NoRoom) as caught:
        mutation_run.prove_many(specs(project, "one = 1"), runner=lambda cmd, cwd: True)
    assert "too little" in str(caught.value) and copies(project) == []
    monkeypatch.setenv(disk_space.VARIABLE, "0")
    assert len(mutation_run.prove_many(specs(project, "one = 1"), runner=lambda cmd, cwd: True)) == 1


def test_sizes_are_shown_for_people():
    assert [disk_space.shown(size) for size in (12, 2_500, 191_000_000, 1_200_000_000, 56_000_000_000)] == ["12 bytes", "2.5 kB", "191 MB", "1.2 GB", "56 GB"]
