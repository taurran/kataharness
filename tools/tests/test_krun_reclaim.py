"""Tests for krun_reclaim: real Git in ``tmp_path``. A folder with references below ``refs/remotes`` stands for what was pushed.

The process check is asked a made-up list, except where a test starts a real program. The clock is two days ahead, so that files that
a test has just written count as old.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from argparse import Namespace
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from krun_testkit import make_deps, make_repo, plain_git, put_text

import krun_disk
import krun_env
import krun_git
import krun_process
import krun_reclaim
from krun_env import Refusal

posix = pytest.mark.skipif(os.name == "nt", reason="needs POSIX")
real = pytest.mark.skipif(not krun_process.can_inspect(), reason="this system does not show the files of programs")
LIST_PROCESSES = krun_process.list_processes
LATER = datetime.now(UTC) + timedelta(days=2)
YES = "yes, remove them"
FILES = {".gitignore": ".kata/\ntarget/\nnode_modules/\n*.log\n.env\n", "Cargo.toml": "[package]\n", "src/lib.rs": "// lib\n", "run.sh": "echo\n"}


@pytest.fixture(autouse=True)
def nothing_runs(monkeypatch) -> list[krun_process.Entry]:
    """The list of programs holds only this test, and what a test adds."""
    listed = [krun_process.Entry(os.getpid(), 1, datetime.now(UTC), "python", os.path.abspath(os.sep))]
    monkeypatch.setattr(krun_process, "can_inspect", lambda: True)
    monkeypatch.setattr(krun_process, "list_processes", lambda: list(listed))
    return listed


@pytest.fixture(scope="module", autouse=True)
def ready_repo(tmp_path_factory):
    """The repository that each test copies. Making it takes a dozen Git processes, copying takes none."""
    _ready.append(make_repo(tmp_path_factory.mktemp("ready"), files=FILES))
    yield
    _ready.clear()


_ready: list[Path] = []


class Kit:
    """A repository whose ``main`` is on a remote, and its old worktrees in ``old/``."""

    def __init__(self, tmp_path: Path, *, pushed: bool = True) -> None:
        self.top = Path(os.path.realpath(tmp_path))
        self.repo = shutil.copytree(_ready[0], self.top / "main")
        self.common = self.repo / ".git"
        if pushed:
            self.push()

    def push(self, commit: str = "HEAD", branch: str = "main") -> None:
        plain_git(self.repo, "update-ref", f"refs/remotes/origin/{branch}", commit)

    def add(self, name: str, branch: str | None = None) -> Path:
        path = self.top / "old" / name
        plain_git(self.repo, "worktree", "add", "-q", *(("-b", branch) if branch else ("--detach",)), str(path))
        return path

    def commit(self, path: Path, name: str = "new.txt", text: str = "new\n") -> str:
        put_text(path / name, text)
        plain_git(path, "add", "-A")
        plain_git(path, "commit", "-q", "-m", f"add {name}")
        return plain_git(path, "rev-parse", "HEAD")

    def call(self, answer: str | None = None, *paths: object, **deps: object) -> krun_env.OpResult:
        args = Namespace(operator_confirms=answer, path=[str(path) for path in paths] or None)
        return krun_reclaim.reclaim(self.repo, args, make_deps(**{"now": lambda: LATER, **deps}))

    def plan(self, **deps: object) -> dict[str, dict]:
        return by_name(self.call(**deps))

    def do(self, **deps: object) -> dict[str, dict]:
        return by_name(self.call(YES, **deps))

    def listed(self) -> set[str]:
        return {Path(line[9:]).name for line in plain_git(self.repo, "worktree", "list", "--porcelain").splitlines() if line.startswith("worktree ")} - {"main"}

    def log(self) -> list[dict]:
        file = self.common / "kata" / "reclaim.jsonl"
        return [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()] if file.exists() else []

    def lock(self, run_id: str, record: object = None, lock: str | None = None) -> None:
        """An open run as ``krun`` leaves it: a lock, and a record that names its worktrees."""
        text = lock if lock is not None else json.dumps({"schema": 1, "runId": run_id, "host": "codex", "session": "s", "openedAt": "2026-01-01T00:00:00+00:00"})
        put_text(self.common / "kata" / "locks" / f"{run_id}.json", text)
        if record is not None:
            put_text(self.common / "kata" / "runs" / run_id / "record.json", record if isinstance(record, str) else json.dumps(record))


def build(path: Path) -> None:
    """What Cargo leaves in a worktree."""
    put_text(path / "target" / "CACHEDIR.TAG", "Signature: 8a477f597d28d172789f06886806bc55\n")
    put_text(path / "target" / "debug" / "app", "x" * 5000)


def by_name(result: krun_env.OpResult) -> dict[str, dict]:
    return {Path(one["path"]).name: one for one in result.data["worktrees"]}


def everything(top: Path) -> dict[str, tuple]:
    """Every entry below a folder with its content, kind, mode and time."""
    found = {}
    for folder, names, files in os.walk(top):
        for name in [*names, *files]:
            place = Path(folder, name)
            info = os.lstat(place)
            content = os.readlink(place) if place.is_symlink() else place.read_bytes() if place.is_file() else None
            found[place.relative_to(top).as_posix()] = (content, info.st_mode, info.st_mtime_ns)
    return found


def stays(kit: Kit, name: str, *codes: str, **deps: object) -> dict:
    """The plan skips a worktree for these reasons, and with the answer it is as before, byte for byte, also in Git's folder."""
    assert kit.plan(**deps)[name]["reasons"] == list(codes)
    before = everything(kit.top)
    done = kit.do(**deps)[name]
    assert (done["action"], done["reasons"], done["freed"]) == ("skip", list(codes), 0)
    assert everything(kit.top) == before
    return done


# --------------------------------------------------------------------------- #
# What goes
# --------------------------------------------------------------------------- #


def test_a_clean_and_pushed_worktree_goes_with_its_build_output(tmp_path):
    kit = Kit(tmp_path)
    path = kit.add("done", "work")
    build(path)
    put_text(path / "node_modules" / "pad" / "index.js", "// pad\n")
    planned = kit.plan()["done"]
    assert (planned["action"], planned["branch"], planned["dirty"], planned["unpushed"], planned["reasons"]) == ("remove", "work", 0, 0, [])
    assert planned["frees"] == planned["size"] == krun_disk.size(path) > 5000
    assert sorted(planned["deletes"]) == ["node_modules", "target"] and "go these folders" in planned["why"]
    result = kit.call(YES)
    done = by_name(result)["done"]
    assert (done["action"], done["freed"], result.exit, done["deletes"]) == ("remove", planned["size"], 0, planned["deletes"])
    assert not path.exists() and kit.listed() == set()
    assert plain_git(kit.repo, "rev-parse", "work") == plain_git(kit.repo, "rev-parse", "main")  # no branch is deleted
    assert result.data["totals"]["bytes"] == planned["size"] and result.data["totals"]["remove"] == 1
    assert kit.repo.joinpath("src/lib.rs").exists()


def test_the_removal_is_never_forced_and_git_does_it(tmp_path, monkeypatch):
    kit = Kit(tmp_path)
    kit.add("done")
    calls = []

    def spy(argv, **named):
        calls.append([os.fspath(part) for part in argv])
        return run(argv, **named)
    run = krun_env.run
    monkeypatch.setattr(krun_env, "run", spy)
    kit.do()
    assert calls[-1][-3:] == ["worktree", "remove", str(kit.top / "old" / "done")]
    assert not [argv for argv in calls if {"--force", "-f", "-D", "-d"} & set(argv)]
    commands = [next(part for part in argv if part in ("for-each-ref", "status", "rev-list", "ls-files", "worktree")) for argv in calls]
    assert commands == ["for-each-ref", "status", "rev-list", "ls-files", "worktree"]  # the first is for all worktrees together


def test_git_is_called_as_everywhere_else(tmp_path, monkeypatch):
    """``_Git`` exists for speed only: the same options, folder and environment as ``krun_git.git``."""
    kit = Kit(tmp_path)
    path = kit.add("one")
    calls = []
    monkeypatch.setattr(krun_env, "run", lambda argv, **named: calls.append((list(argv), named)) or krun_env.Completed((), 0, "", ""))
    tree = krun_reclaim._Worktree(path, kit.common / "worktrees" / "one", None, None)
    fast = krun_reclaim._Git(kit.repo, kit.common)
    for args in (("status", "--branch"), ("diff-index", "--cached", "HEAD"), ("rev-list", "HEAD")):
        krun_git.git(kit.repo, *args, worktree=path, env={"GIT_INDEX_FILE": "x"})
        fast(*args, tree=tree, index=Path("x"))
        krun_git.git(kit.repo, *args)
        fast(*args)
    assert calls[::2] == calls[1::2]


def test_the_plan_changes_nothing_at_all(tmp_path):
    kit = Kit(tmp_path)
    for name in ("clean", "dirty", "stale", "gone"):
        kit.add(name)
    put_text(kit.top / "old" / "dirty" / "README.md", "changed\n")
    shutil.rmtree(kit.top / "old" / "gone")
    readme = kit.top / "old" / "stale" / "README.md"  # the same content with a new time: `git status` would write the index for it
    os.utime(readme, (1_000_000_000, 1_000_000_000))
    before, known = everything(kit.top), plain_git(kit.repo, "for-each-ref")
    result = kit.call()
    assert everything(kit.top) == before and plain_git(kit.repo, "for-each-ref") == known
    assert {name: one["action"] for name, one in by_name(result).items()} == {"clean": "remove", "dirty": "skip", "gone": "forget", "stale": "remove"}
    assert result.data["done"] is False and result.exit == 0


def test_one_path_limits_the_call_and_an_unknown_one_is_refused(tmp_path):
    kit = Kit(tmp_path)
    one, two = kit.add("one"), kit.add("two")
    assert set(by_name(kit.call(None, one))) == {"one"}
    for wrong in (kit.repo, kit.top / "old", kit.top / "old" / "three"):
        with pytest.raises(Refusal) as refusal:
            kit.call(YES, one, wrong)
        assert refusal.value.code == "unknown-worktree" and refusal.value.items == (str(wrong),)
    kit.call(YES, two)
    assert kit.listed() == {"one"} and one.exists()


@pytest.mark.parametrize("answer", ["", "  "])
def test_an_empty_answer_is_refused(tmp_path, answer):
    kit = Kit(tmp_path)
    path = kit.add("done")
    with pytest.raises(Refusal) as refusal:
        kit.call(answer)
    assert refusal.value.code == "no-answer" and path.exists()


def test_it_starts_from_the_main_checkout_only(tmp_path):
    kit = Kit(tmp_path)
    path = kit.add("done")
    with pytest.raises(Refusal) as refusal:
        krun_reclaim.reclaim(path, Namespace(operator_confirms=YES, path=None), make_deps())
    assert refusal.value.code == "linked-worktree" and path.exists()


# --------------------------------------------------------------------------- #
# Not committed
# --------------------------------------------------------------------------- #


def dirty_untracked(path: Path) -> None:
    put_text(path / "notes" / "idea.txt", "only here\n")


def dirty_changed(path: Path) -> None:
    put_text(path / "README.md", "changed\n")


def dirty_deleted(path: Path) -> None:
    (path / "README.md").unlink()


def dirty_staged(path: Path) -> None:
    put_text(path / "README.md", "staged\n")
    plain_git(path, "add", "README.md")


def dirty_staged_then_put_back(path: Path) -> None:
    """The folder looks as in the commit; only the index knows the other text."""
    dirty_staged(path)
    put_text(path / "README.md", "sample\n")


def dirty_conflict(path: Path) -> None:
    blob = plain_git(path, "hash-object", "-w", "README.md")
    given = "".join(f"100644 {blob} {stage}\tclash.txt\n" for stage in (1, 2, 3))
    subprocess.run(["git", "update-index", "--index-info"], cwd=path, input=given.encode(), check=True)


@pytest.mark.parametrize("change", [dirty_untracked, dirty_changed, dirty_deleted, dirty_staged, dirty_staged_then_put_back, dirty_conflict])
def test_a_worktree_with_work_that_is_not_committed_stays_as_it_is(tmp_path, change: Callable[[Path], None]):
    kit = Kit(tmp_path)
    path = kit.add("busy")
    build(path)  # a skipped one is not made smaller either
    change(path)
    done = stays(kit, "busy", "dirty")
    assert done["dirty"] == 1 and "1 file not committed" in done["why"] and done["size"] > 0


def test_a_change_of_the_same_size_right_after_staging_is_seen(tmp_path):
    """Git judges by the time of its index whether such a file could have changed. The copy of the index must keep that time."""
    kit = Kit(tmp_path)
    path = kit.add("racy")
    plain_git(kit.repo, "config", "core.trustctime", "false")  # a test cannot set that time back
    readme, moment = path / "README.md", (1_700_000_000, 1_700_000_000)
    os.utime(readme, moment)
    plain_git(path, "update-index", "--refresh")
    put_text(readme, "SAMPLE\n")
    for place in (readme, kit.common / "worktrees" / "racy" / "index"):
        os.utime(place, moment)
    stays(kit, "racy", "dirty")


@pytest.mark.parametrize("mark", ["--assume-unchanged", "--skip-worktree"])
def test_a_change_that_git_was_told_not_to_look_at_keeps_the_worktree(tmp_path, mark):
    kit = Kit(tmp_path)
    path = kit.add("hidden")
    plain_git(path, "update-index", mark, "README.md")
    put_text(path / "README.md", "secretly changed\n")
    assert "README.md" in stays(kit, "hidden", "hidden")["why"]


@pytest.mark.parametrize("name", ["MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_LOG", "rebase-merge", "rebase-apply", "sequencer"])
def test_an_unfinished_operation_keeps_the_worktree(tmp_path, name):
    kit = Kit(tmp_path)
    kit.add("halfway")
    entry = kit.common / "worktrees" / "halfway" / name
    entry.mkdir() if name.islower() else put_text(entry, plain_git(kit.repo, "rev-parse", "HEAD") + "\n")
    stays(kit, "halfway", "unfinished")


# --------------------------------------------------------------------------- #
# Ignored files
# --------------------------------------------------------------------------- #


def test_an_ignored_file_that_nobody_knows_keeps_the_worktree(tmp_path):
    kit = Kit(tmp_path)
    path = kit.add("litter")
    put_text(path / "src" / "result.log", "measured for hours\n")
    put_text(path / ".kata" / "reports" / "T1.md", "report\n")
    build(path)
    why = stays(kit, "litter", "ignored")["why"]
    assert "2 files that Git ignores" in why and "src/result.log" in why and ".kata/reports/T1.md" in why


def test_an_ignored_file_that_the_main_checkout_has_too_does_not_keep_it(tmp_path):
    kit = Kit(tmp_path)
    same, other = kit.add("same"), kit.add("other")
    put_text(kit.repo / ".env", "KEY=1\n")
    put_text(same / ".env", "KEY=1\n")
    put_text(other / ".env", "KEY=2\n")  # as long, but not the same
    found = kit.do()
    assert found["same"]["action"] == "remove" and not same.exists()
    assert found["other"]["reasons"] == ["ignored"] and (other / ".env").read_text(encoding="utf-8") == "KEY=2\n"


def test_a_folder_that_ignores_itself_counts_as_a_whole(tmp_path):
    kit = Kit(tmp_path)
    cache, other = kit.add("cache"), kit.add("other")
    for folder in (cache / ".pytest_cache", other / "tool"):
        put_text(folder / ".gitignore", "*\n")
        put_text(folder / "data", "x\n")
        put_text(folder / "CACHEDIR.TAG", "Signature: 8a477f597d28d172789f06886806bc55\n")  # says nothing about who put data there
    found = kit.do()
    assert found["cache"]["deletes"] == [".pytest_cache"] and not cache.exists()
    assert found["other"]["reasons"] == ["ignored"] and (other / "tool" / "data").exists()


def ignore(kit: Kit, *names: str) -> None:
    """Rules of the machine, so that the commit stays the same."""
    plain_git(kit.repo, "config", "core.excludesFile", str(kit.top / "ignore"))
    put_text(kit.top / "ignore", "".join(f"{name}\n" for name in names))


@pytest.mark.parametrize(("rule", "name", "beside"), [
    ("build/", "build/release-key.pem", None),  # the three that a reviewer lost: no project file of a tool beside it
    ("coverage/", "coverage/hand.txt", None),
    ("local/", "local/build/notes.txt", None),  # only the folder above is ignored
    ("local/", "local/node_modules/pad/index.js", None),
    ("target/", "target/CACHEDIR.TAG", "sub/Cargo.toml"),  # the project file lies elsewhere
    ("dist/", "dist/app.js", None),
    ("local/", "local/app.js", "package.json"),  # no tool is known to fill it
    ("build/", "build/release-key.pem", "package.json"),  # with a project file, but no tool makes these
    ("build/", "build/signing-key.json", "package.json"),
    ("coverage/", "coverage/hand.txt", "pyproject.toml"),
    ("target/", "target/notes.txt", "Cargo.toml"),
])
def test_the_only_copy_in_a_folder_with_the_name_of_build_output_is_kept(tmp_path, rule, name, beside):
    kit = Kit(tmp_path)
    path = kit.add("precious")
    if beside != "Cargo.toml":
        plain_git(path, "rm", "-q", "Cargo.toml")
    for extra in filter(None, [beside]):
        put_text(path / extra, "{}\n")
    kit.commit(path, "more.txt")
    kit.push(plain_git(path, "rev-parse", "HEAD"), "precious")
    ignore(kit, rule)
    put_text(path / name, "only here\n")
    done = stays(kit, "precious", "ignored")
    assert name in done["why"] and done["deletes"] == []


@pytest.mark.parametrize(("name", "file"), [("dist", "app.min.js"), ("coverage", "lcov.info"), (".next", "BUILD_ID"), ("build", "lib/app.py")])
def test_packaged_output_beside_its_project_file_goes(tmp_path, name, file):
    kit = Kit(tmp_path)
    path = kit.add("packed")
    put_text(path / "web" / "package.json", "{}\n")
    kit.push(kit.commit(path), "packed")
    ignore(kit, f"{name}/")
    put_text(path / "web" / name / file, "made\n")
    done = kit.do()["packed"]
    assert (done["action"], done["deletes"]) == ("remove", [f"web/{name}"]) and not path.exists()


@posix
def test_no_link_is_followed(tmp_path):
    kit = Kit(tmp_path)
    outside = kit.top / "outside"
    put_text(outside / "keep.txt", "keep\n")
    inner, own = kit.add("inner"), kit.add("own")
    build(inner)
    os.symlink(outside, inner / "target" / "debug" / "linked")  # inside build output: the link goes, its target stays
    os.symlink(outside, own / "node_modules")  # a link itself is no folder that can be built again
    ignore(kit, "node_modules")
    found = kit.do()
    assert found["inner"]["deletes"] == ["target"] and found["inner"]["action"] == "remove" and not inner.exists()
    assert found["own"]["reasons"] == ["ignored"] and own.exists()
    assert (outside / "keep.txt").read_text(encoding="utf-8") == "keep\n"


# --------------------------------------------------------------------------- #
# Not pushed
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("branch", ["work", None])
def test_commits_on_no_remote_keep_the_worktree(tmp_path, branch):
    kit = Kit(tmp_path)
    path = kit.add("ahead", branch)
    kit.commit(path, "one.txt")
    tip = kit.commit(path, "two.txt")
    done = stays(kit, "ahead", "unpushed")
    assert done["unpushed"] == 2 and "2 commits on no remote" in done["why"]
    kit.push(tip, "work")
    assert kit.do()["ahead"]["action"] == "remove" and not path.exists()


def test_a_worktree_can_be_dirty_and_not_pushed(tmp_path):
    kit = Kit(tmp_path)
    path = kit.add("both", "work")
    kit.commit(path)
    dirty_changed(path)
    dirty_untracked(path)
    done = stays(kit, "both", "dirty", "unpushed")
    assert (done["dirty"], done["unpushed"]) == (2, 1)


def test_without_a_remote_every_worktree_stays(tmp_path):
    kit = Kit(tmp_path, pushed=False)
    kit.add("one")
    kit.add("two", "work")
    stays(kit, "one", "unpushed")
    result = kit.call(YES)
    assert result.data["totals"]["skip"] == 2 and kit.listed() == {"one", "two"}
    assert "knows no branch on a remote" in result.notes[0]


def test_a_real_push_counts_and_the_answer_says_that_nothing_was_fetched(tmp_path):
    kit = Kit(tmp_path, pushed=False)
    plain_git(kit.top, "init", "-q", "--bare", str(kit.top / "remote.git"))
    plain_git(kit.repo, "remote", "add", "origin", str(kit.top / "remote.git"))
    path = kit.add("pushed", "work")
    kit.commit(path)
    assert kit.plan()["pushed"]["reasons"] == ["unpushed"]
    plain_git(path, "push", "-q", "origin", "work")
    result = kit.call(YES)
    assert by_name(result)["pushed"]["action"] == "remove" and not path.exists()
    assert "Nothing was fetched" in result.notes[0]


def test_a_commit_that_only_the_history_of_the_worktree_knows_keeps_it(tmp_path):
    kit = Kit(tmp_path)
    path = kit.add("reset")
    base = plain_git(path, "rev-parse", "HEAD")
    kit.commit(path, "one.txt")
    lost = kit.commit(path, "two.txt")
    plain_git(path, "reset", "-q", "--hard", base)
    done = stays(kit, "reset", "history")
    assert "2 commits" in done["why"] and done["unpushed"] == 0
    assert plain_git(path, "rev-parse", "HEAD@{1}") == lost
    plain_git(kit.repo, "branch", "found-again", lost)  # now a branch knows it
    assert kit.do()["reset"]["action"] == "remove" and plain_git(kit.repo, "cat-file", "-t", lost) == "commit"


def test_a_commit_that_the_history_of_a_branch_still_knows_does_not_keep_it(tmp_path):
    """An amended commit is the usual case. Git keeps the history of the branch when the worktree goes."""
    kit = Kit(tmp_path)
    path = kit.add("amended", "work")
    old = kit.commit(path)
    plain_git(path, "commit", "-q", "--amend", "-m", "better")
    kit.push(plain_git(path, "rev-parse", "HEAD"), "work")
    assert kit.do()["amended"]["action"] == "remove" and not path.exists()
    assert plain_git(kit.repo, "rev-parse", "work@{1}") == old


def test_a_damaged_history_keeps_only_its_own_worktree(tmp_path):
    kit = Kit(tmp_path)
    kit.add("damaged")
    kit.add("fine")
    with open(kit.common / "worktrees" / "damaged" / "logs" / "HEAD", "ab") as file:
        file.write(b"\0" * 40 + b"\n")
    assert {name: one["action"] for name, one in kit.plan().items()} == {"damaged": "skip", "fine": "remove"}
    found = kit.do()
    assert found["damaged"]["reasons"] == ["unreadable"] and kit.listed() == {"damaged"}


def test_a_history_with_a_hole_does_not_speak_for_the_others(tmp_path):
    """All histories are asked together. When that fails, each is asked by itself."""
    kit = Kit(tmp_path)
    reset, holed, fine = kit.add("a-reset"), kit.add("b-holed"), kit.add("c-fine")
    for path in (reset, fine):
        kit.commit(path, f"{path.name}.txt")
        plain_git(path, "reset", "-q", "--hard", "HEAD~1")
    plain_git(kit.repo, "branch", "known", plain_git(fine, "rev-parse", "HEAD@{1}"))
    text = plain_git(kit.repo, "cat-file", "commit", "HEAD").replace("author", f"parent {'12' * 20}\nauthor", 1)
    (kit.top / "commit").write_text(text + "\n", encoding="utf-8", newline="\n")
    broken = plain_git(kit.repo, "hash-object", "-t", "commit", "-w", "--literally", str(kit.top / "commit"))
    with open(kit.common / "worktrees" / "b-holed" / "logs" / "HEAD", "a", encoding="utf-8", newline="\n") as file:
        file.write(f"{broken} {plain_git(holed, 'rev-parse', 'HEAD')} Test <test@example.invalid> 1767323045 +0000\treset\n")
    assert {name: one["reasons"] for name, one in kit.plan().items()} == {"a-reset": ["history"], "b-holed": ["unreadable"], "c-fine": []}


def test_a_head_that_cannot_be_read_keeps_only_its_own_worktree(tmp_path):
    kit = Kit(tmp_path)
    for name in ("broken", "missing", "fine"):
        kit.add(name)
    put_text(kit.common / "worktrees" / "broken" / "HEAD", "nonsense\n")
    put_text(kit.common / "worktrees" / "missing" / "HEAD", "1234567812345678123456781234567812345678\n")  # no such commit
    assert kit.plan()["fine"]["action"] == "remove"
    before = everything(kit.top / "old" / "broken") | everything(kit.top / "old" / "missing")
    found = kit.do()
    assert found["broken"]["reasons"] == found["missing"]["reasons"] == ["unreadable"] and not (kit.top / "old" / "fine").exists()
    assert everything(kit.top / "old" / "broken") | everything(kit.top / "old" / "missing") == before


# --------------------------------------------------------------------------- #
# Maybe in use
# --------------------------------------------------------------------------- #


def test_a_locked_worktree_stays(tmp_path):
    kit = Kit(tmp_path)
    plain_git(kit.repo, "worktree", "lock", str(kit.add("locked")))
    assert "maybe in use" in stays(kit, "locked", "maybe-in-use")["why"]


@pytest.mark.parametrize("what", ["file", "index", "HEAD", "logs/HEAD"])
def test_a_recent_change_keeps_the_worktree(tmp_path, what):
    kit = Kit(tmp_path)
    path = kit.add("fresh")
    place = path / "src" / "lib.rs" if what == "file" else kit.common / "worktrees" / "fresh" / what
    moment = (LATER - timedelta(hours=23)).timestamp()
    os.utime(place, (moment, moment))
    assert "changed in the last 24 hours" in stays(kit, "fresh", "maybe-in-use")["why"]
    assert kit.do(now=lambda: LATER + timedelta(hours=2))["fresh"]["action"] == "remove"


@posix  # Windows lists no working folders; there the next real test counts
def test_a_program_in_the_worktree_keeps_it(tmp_path, nothing_runs):
    kit = Kit(tmp_path)
    nothing_runs.append(krun_process.Entry(99, 1, datetime.now(UTC), "editor", str(kit.add("open") / "src")))
    assert "a program uses it: editor (99)" in stays(kit, "open", "maybe-in-use")["why"]


def test_the_worktree_of_the_program_that_started_this_stays(tmp_path, nothing_runs):
    """The host and its shell are parents of this command, and those are left out when users are looked for."""
    kit = Kit(tmp_path)
    path = kit.add("host")
    nothing_runs[0] = krun_process.Entry(os.getpid(), 99, datetime.now(UTC), "python", str(kit.repo))
    nothing_runs.append(krun_process.Entry(99, 1, datetime.now(UTC), "host", str(path)))
    stays(kit, "host", "maybe-in-use")


def test_the_worktree_that_the_command_is_called_from_stays(tmp_path, monkeypatch):
    kit = Kit(tmp_path)
    monkeypatch.chdir(kit.add("here") / "src")
    assert "started from it" in stays(kit, "here", "maybe-in-use")["why"]


@real
def test_a_real_program_keeps_its_worktree(tmp_path, monkeypatch):
    kit = Kit(tmp_path)
    path = kit.add("open")
    monkeypatch.setattr(krun_process, "list_processes", LIST_PROCESSES)
    with subprocess.Popen([sys.executable, "-c", "print(flush=True); input()"], cwd=path, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as program:
        program.stdout.readline()
        assert kit.do()["open"]["reasons"] == ["maybe-in-use"] and path.exists()
        program.stdin.close()
    assert kit.do()["open"]["action"] == "remove"


@pytest.mark.skipif(os.name != "nt", reason="only Windows keeps a folder that is in use")
@pytest.mark.parametrize("code", ["print(flush=True); input()", "file = open('lib.rs'); print(flush=True); input()"])
def test_on_windows_a_real_program_keeps_its_worktree_whole(tmp_path, monkeypatch, code):
    kit = Kit(tmp_path)
    path = kit.add("open")
    monkeypatch.setattr(krun_process, "can_inspect", lambda: False)
    before = everything(path)
    with subprocess.Popen([sys.executable, "-c", code], cwd=path / "src", stdin=subprocess.PIPE, stdout=subprocess.PIPE) as program:
        program.stdout.readline()
        done = kit.do()["open"]
        assert done["reasons"] == ["maybe-in-use"] and "still in use" in done["why"]
        assert everything(path) == before and kit.listed() == {"open"}
        program.stdin.close()
    assert kit.do()["open"]["action"] == "remove" and not path.exists()


def test_when_programs_cannot_be_listed_every_worktree_stays(tmp_path, monkeypatch):
    kit = Kit(tmp_path)
    kit.add("unknown")

    def refuse() -> list:
        raise krun_process.CannotInspect("not allowed here")
    monkeypatch.setattr(krun_process, "list_processes", refuse)
    assert "it cannot be seen which programs use it" in stays(kit, "unknown", "maybe-in-use")["why"]


@posix
def test_a_system_that_shows_no_programs_and_is_not_windows_removes_nothing(tmp_path, monkeypatch):
    kit = Kit(tmp_path)
    kit.add("unknown")
    monkeypatch.setattr(krun_process, "can_inspect", lambda: False)
    stays(kit, "unknown", "maybe-in-use")


def test_on_windows_the_folder_is_tried_right_before_it_goes(tmp_path, monkeypatch):
    kit = Kit(tmp_path)
    path = kit.add("held")
    monkeypatch.setattr(krun_disk, "why_held", lambda place, os_name: f"still in use: {place.name} on {os_name}")
    assert kit.plan()["held"]["action"] == "remove"  # trying would rename it, and a plan changes nothing
    before = everything(kit.top)
    done = kit.do(os_name="nt")["held"]
    assert done["reasons"] == ["maybe-in-use"] and "still in use: held on nt" in done["why"]
    assert path.exists() and everything(kit.top) == before


def test_a_folder_that_a_stopped_try_left_under_another_name_comes_back(tmp_path):
    kit = Kit(tmp_path)
    path = kit.add("tried")
    dirty_untracked(path)
    before = everything(path)
    path.rename(krun_disk._aside(path))
    assert kit.plan()["tried"]["reasons"] == ["misplaced"] and not path.exists()
    assert kit.do()["tried"]["reasons"] == ["dirty"] and everything(path) == before


# --------------------------------------------------------------------------- #
# Open runs
# --------------------------------------------------------------------------- #

RUN = "20260101-sample-0a1b"


def record(**more: object) -> dict:
    return {"items": [], "tasks": {}, "integration": {"path": None}, **more}


def test_the_worktrees_of_an_open_run_stay_however_they_are_known(tmp_path):
    kit = Kit(tmp_path)
    item, attempt, integration = kit.add("item"), kit.add("attempt"), kit.add("integration")
    kit.add("branch", f"kata/{RUN}/task/T1")
    kit.add("free", "kata/20250101-other-0a1b/task/T1")
    below = kit.repo / ".kata" / "worktrees" / RUN / "check"
    plain_git(kit.repo, "worktree", "add", "-q", "--detach", str(below))
    kit.lock(RUN, record(items=[{"type": "worktree", "name": str(item)}], tasks={"T1": {"attempts": [{"path": str(attempt)}]}},
                         integration={"path": str(integration)}))
    before = everything(kit.top / "old")
    found = kit.do()
    assert {name for name, one in found.items() if one["reasons"] == ["open-run"]} == {"item", "attempt", "integration", "branch", "check"}
    assert found["free"]["action"] == "remove" and kit.listed() == {"item", "attempt", "integration", "branch", "check"}
    after = everything(kit.top / "old")
    assert after == {name: facts for name, facts in before.items() if name.split("/")[0] != "free"}
    (kit.common / "kata" / "locks" / f"{RUN}.json").unlink()  # the run was closed
    assert {one["action"] for one in kit.do().values()} == {"remove"} and kit.listed() == set()


@pytest.mark.parametrize("damage", [{"record": "{"}, {"record": {"items": 3}}, {"lock": "{"}, {}])
def test_an_open_run_that_cannot_be_read_keeps_whatever_could_be_its_own(tmp_path, damage):
    kit = Kit(tmp_path)
    kit.add("branch", f"kata/{RUN}/task/T1")
    kit.add("detached")  # such as a worktree for a check, wherever the run put it
    kit.add("free", "work")
    kit.lock(RUN, **damage)
    found = kit.do()
    assert {name: one["reasons"] for name, one in found.items()} == {"branch": ["open-run"], "detached": ["open-run"], "free": []}
    assert kit.listed() == {"branch", "detached"}


# --------------------------------------------------------------------------- #
# Not where or what Git says
# --------------------------------------------------------------------------- #


def test_a_folder_that_names_another_repository_stays(tmp_path):
    kit = Kit(tmp_path)
    path, other = kit.add("stolen"), kit.add("other")
    put_text(path / ".git", (other / ".git").read_text(encoding="utf-8"))
    before = everything(path)
    found = kit.do()
    assert found["stolen"]["reasons"] == ["misplaced"] and everything(path) == before


@posix
def test_a_worktree_behind_a_link_stays(tmp_path):
    kit = Kit(tmp_path)
    path = kit.add("linked")
    path.rename(kit.top / "elsewhere")
    os.symlink(kit.top / "elsewhere", path)
    stays(kit, "linked", "misplaced")


def test_another_repository_inside_keeps_the_worktree(tmp_path):
    kit = Kit(tmp_path)
    path = kit.add("outer")
    make_repo(path / "target", "inner")
    assert "target/inner" in stays(kit, "outer", "repository")["why"].replace(os.sep, "/")


def test_another_worktree_inside_keeps_the_outer_one(tmp_path):
    kit = Kit(tmp_path)
    outer = kit.add("outer")
    inner = outer / "target" / "inner"
    plain_git(kit.repo, "worktree", "add", "-q", "--detach", str(inner))
    (inner / ".git").unlink()  # nothing in the folder shows it, but Git still lists it
    stays(kit, "outer", "misplaced")


def test_a_worktree_with_submodules_stays(tmp_path):
    kit = Kit(tmp_path)
    plain_git(kit.repo, "update-index", "--add", "--cacheinfo", f"160000,{plain_git(kit.repo, 'rev-parse', 'HEAD')},vendor/lib")
    plain_git(kit.repo, "commit", "-q", "-m", "submodule")
    kit.push()
    path = kit.add("modules")
    assert "only by force" in stays(kit, "modules", "submodule")["why"]
    put_text(path / "vendor" / "lib" / "work.txt", "Git lists nothing written here\n")
    assert "work.txt" in stays(kit, "modules", "submodule")["why"]


@posix
def test_a_folder_that_cannot_be_read_keeps_the_worktree(tmp_path):
    """Git passes over such a folder and calls the worktree clean."""
    kit = Kit(tmp_path)
    closed = kit.add("closed") / "src" / "private"
    put_text(closed / "work.txt", "only here\n")
    closed.chmod(0)
    try:
        assert kit.do()["closed"]["reasons"][0] == "unreadable"
    finally:
        closed.chmod(0o700)
    assert (closed / "work.txt").exists()


# --------------------------------------------------------------------------- #
# The folder is gone
# --------------------------------------------------------------------------- #


def test_the_note_of_a_folder_that_is_gone_goes_when_its_commit_is_on_a_remote(tmp_path):
    kit = Kit(tmp_path)
    pushed, ahead = kit.add("pushed", "one"), kit.add("ahead", "two")
    kit.commit(ahead)
    shutil.rmtree(pushed)
    shutil.rmtree(ahead)
    found = kit.do()
    assert found["pushed"]["action"] == "forget" and found["ahead"]["reasons"] == ["unpushed"]
    assert {path.name for path in (kit.common / "worktrees").iterdir()} == {"ahead"}


def test_what_was_staged_or_only_in_the_history_keeps_the_note(tmp_path):
    kit = Kit(tmp_path)
    staged, reset = kit.add("staged"), kit.add("reset")
    dirty_staged(staged)
    kit.commit(reset)
    plain_git(reset, "reset", "-q", "--hard", "HEAD~1")
    for path in (staged, reset):
        shutil.rmtree(path)
    found = kit.do()
    assert (found["staged"]["reasons"], found["reset"]["reasons"]) == (["dirty"], ["history"])
    assert kit.listed() == {"staged", "reset"}


def test_a_folder_that_was_renamed_or_cannot_be_reached_keeps_its_note(tmp_path):
    kit = Kit(tmp_path)
    renamed = kit.add("renamed")
    renamed.rename(renamed.with_name("new-name"))
    away = kit.top / "drive" / "away"
    plain_git(kit.repo, "worktree", "add", "-q", "--detach", str(away))
    away.parent.rename(kit.top / "unplugged")
    found = kit.do()
    assert found["renamed"]["reasons"] == found["away"]["reasons"] == ["misplaced"]
    assert "new-name" in found["renamed"]["why"] and kit.listed() == {"renamed", "away"}


# --------------------------------------------------------------------------- #
# One after another
# --------------------------------------------------------------------------- #


def test_a_failure_in_the_middle_does_not_stop_the_rest_and_a_second_call_goes_on(tmp_path, monkeypatch, capsys):
    kit = Kit(tmp_path)
    paths = {name: kit.add(name) for name in ("a", "b", "c")}
    build(paths["b"])
    delete = krun_disk.delete_quickly
    monkeypatch.setattr(krun_disk, "delete_quickly", lambda folder: None)  # as when a program has a file open there
    result = kit.call(YES)
    found = by_name(result)
    assert (found["a"]["action"], found["b"]["action"], found["c"]["action"], result.exit) == ("remove", "skip", "remove", 5)
    assert found["b"]["failed"] and "only in part" in found["b"]["why"] and found["b"]["freed"] == 0
    assert kit.listed() == {"b"} and (paths["b"] / "README.md").exists()
    said = capsys.readouterr()
    assert said.out == "" and [line.split(" (")[0] for line in said.err.splitlines()] == [f"[kata] removed {paths[name]}" for name in ("a", "c")]
    monkeypatch.setattr(krun_disk, "delete_quickly", delete)
    again = kit.call(YES)
    assert set(by_name(again)) == {"b"} and again.exit == 0 and kit.listed() == set()
    lines = [(Path(line["path"]).name, line["action"], line["failed"] is None, line["answer"]) for line in kit.log()]
    assert lines == [("a", "remove", True, YES), ("b", "skip", False, YES), ("c", "remove", True, YES), ("b", "remove", True, YES)]
    assert kit.log()[0]["head"] == plain_git(kit.repo, "rev-parse", "HEAD") and kit.log()[0]["freed"] > 0


def test_an_unexpected_error_at_one_worktree_does_not_stop_the_rest(tmp_path, monkeypatch):
    kit = Kit(tmp_path)
    kit.add("a")
    kit.add("b")
    remove = krun_reclaim._Reclaim._remove

    def fail(self, look):
        if look.tree.path.name == "a":
            raise RuntimeError("boom")
        return remove(self, look)
    monkeypatch.setattr(krun_reclaim._Reclaim, "_remove", fail)
    result = kit.call(YES)
    assert by_name(result)["a"]["reasons"] == ["failed"] and result.exit == 5 and kit.listed() == {"a"}


def test_each_worktree_is_looked_at_again_right_before_it_goes(tmp_path, monkeypatch):
    """A file that appears while an earlier worktree is removed is seen."""
    kit = Kit(tmp_path)
    kit.add("a")
    later = kit.add("b")
    remove = krun_reclaim._Reclaim._remove

    def and_meanwhile(self, look):
        dirty_untracked(later)
        return remove(self, look)
    monkeypatch.setattr(krun_reclaim._Reclaim, "_remove", and_meanwhile)
    found = kit.do()
    assert found["a"]["action"] == "remove" and found["b"]["reasons"] == ["dirty"]
    assert (later / "notes" / "idea.txt").read_text(encoding="utf-8") == "only here\n"


@pytest.mark.parametrize("change", [dirty_untracked, dirty_changed, dirty_staged])
def test_git_itself_refuses_when_a_file_changes_after_the_look(tmp_path, monkeypatch, change):
    kit = Kit(tmp_path)
    path = kit.add("late")
    remove = krun_reclaim._Reclaim._remove

    def and_before(self, look):
        change(path)
        return remove(self, look)
    monkeypatch.setattr(krun_reclaim._Reclaim, "_remove", and_before)
    result = kit.call(YES)
    done = by_name(result)["late"]
    assert (done["action"], done["reasons"], done["freed"], result.exit) == ("skip", ["failed"], 0, 5) and "Git refused" in done["why"]
    assert kit.listed() == {"late"} and (path / "src" / "lib.rs").exists() and plain_git(path, "status", "--porcelain")


@posix
def test_a_removal_that_git_finishes_only_in_part_is_named(tmp_path):
    kit = Kit(tmp_path)
    path = kit.add("part")
    (path / "src").chmod(0o500)
    try:
        result = kit.call(YES)
    finally:
        (path / "src").chmod(0o700)
    done = by_name(result)["part"]
    assert done["failed"] and result.exit == 5 and "only a part of the folder" in done["why"]
    assert "1 worktree could not be removed in full" in result.notes[-1]


def test_a_full_drive_that_takes_no_copy_of_the_index_still_gets_its_room_back(tmp_path, monkeypatch):
    kit = Kit(tmp_path)
    path = kit.add("done")

    def full(*args, **named):
        raise OSError(krun_reclaim.errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(krun_reclaim.tempfile, "mkdtemp", full)
    assert kit.do()["done"]["action"] == "remove" and not path.exists()


def test_the_answer_adds_up(tmp_path):
    kit = Kit(tmp_path)
    kit.add("a")
    dirty_changed(kit.add("b"))
    dirty_untracked(kit.add("c"))
    result = kit.call()
    totals = result.data["totals"]
    assert (totals["worktrees"], totals["remove"], totals["skip"], totals["reasons"]) == (3, 1, 2, {"dirty": 2})
    assert totals["bytes"] == by_name(result)["a"]["frees"] and result.data["free"] > 0
    assert "1 worktree can go" in result.notes[1] and "2 worktrees skipped" in result.notes[1]
