"""Tests for krun_fingerprint: fingerprints, the evidence copy and the main checkout (plan task T12, DESIGN L15, L18).

Real repositories, worktrees and files; no model.
"""
from __future__ import annotations

import errno
import json
import os
import shutil
from argparse import Namespace
from datetime import timedelta
from pathlib import Path

import pytest
from krun_runkit import PLAN_PATH, attempt, make_run, plan_text, put_in_state
from krun_testkit import NOW, make_deps, make_repo, plain_git

import krun_env
import krun_fingerprint as fp
import krun_git
import krun_record
from krun_env import Refusal
from krun_fingerprint import (
    accept_inputs,
    accept_main,
    compare,
    compare_inputs,
    compare_main,
    copy_main,
    measure_main,
    op_fingerprint,
    restore_evidence,
    settle,
    take,
)

posix_only = pytest.mark.skipif(os.name == "nt", reason="Windows unverified")
needs_rights = pytest.mark.skipif(os.name == "nt" or getattr(os, "geteuid", lambda: 1)() == 0, reason="needs a user without all rights")

FILES = {"a.txt": "a\n", "b.txt": "b\n", "sub/c.txt": "c\n", "uv.lock": "lock 1\n"}


def refused(code: str, *items: str):
    return pytest.raises(Refusal, check=lambda refusal: refusal.code == code and (not items or refusal.items == items))


def write(root: Path, rel: str, text: str = "new\n") -> Path:
    place = root / rel
    place.parent.mkdir(parents=True, exist_ok=True)
    place.write_text(text, encoding="utf-8", newline="\n")
    return place


def ticking():
    """A clock that goes on by a second with every look."""
    seen = iter(range(100_000))
    return lambda: NOW + timedelta(seconds=next(seen))


class World:
    """A run whose integration worktree has evidence, and whose main checkout is recorded."""

    def __init__(self, tmp_path: Path, **given) -> None:
        given = {"files": FILES, "worktree": True, "deps": make_deps(now=ticking()), **given}
        self.repo, self.commit, self.run = make_run(tmp_path, **given)
        self.tree = Path(self.run.record["integration"]["path"])
        for name in ("RESULT.json", "footprint.json", "evidence/log.txt"):
            write(self.tree, f".kata/{name}", f"{name} 1\n")
        copy_main(self.run, measure_main(self.repo))

    def file(self, number: int) -> dict:
        return json.loads((self.run.dir / "fingerprints" / f"{number}.json").read_text(encoding="utf-8"))

    def operation(self, **args) -> krun_env.OpResult:
        return op_fingerprint(self.run, Namespace(**{"role": None, "compare": None, **args}))

    def merge(self, rel: str, text: str = "merged\n") -> str:
        """Kata's own work in the integration worktree: one more commit, and the record follows."""
        write(self.tree, rel, text)
        plain_git(self.tree, "add", "-A")
        plain_git(self.tree, "commit", "-q", "-m", "merge")
        self.run.record["integration"]["commit"] = plain_git(self.tree, "rev-parse", "HEAD")
        return self.run.record["integration"]["commit"]

    def restore_worktree(self) -> None:
        """What restore-integration (T11) does to the worktree itself."""
        plain_git(self.tree, "reset", "-q", "--hard")
        plain_git(self.tree, "clean", "-fdq")

    def task_worktree(self, task: str = "T1", state: str = "parked") -> Path:
        given = attempt(self.run, task)
        plain_git(self.repo, "worktree", "add", "-q", "-b", given["branch"], given["path"], self.commit)
        krun_record.move(self.run, task, "running", attempt=given)
        if state == "parked":
            krun_record.ask(self.run, "task", "Which one?", task=task)
        return Path(given["path"])


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def snapshot(*roots: Path) -> dict[str, bytes]:
    """Every file below the roots, with its content; Git's own folders in detail too, except the index's stat data."""
    return {str(path): path.read_bytes() for root in roots for path in sorted(root.rglob("*"))
            if path.is_file() and not path.is_symlink() and path.name != "index"}


# --------------------------------------------------------------------------- #
# The file
# --------------------------------------------------------------------------- #


def test_l18_the_file_has_the_agreed_shape(world):
    write(world.repo, "note.txt")
    path = world.task_worktree()
    accept_main(world.run, compare_main(world.run).sha256)
    number = take(world.run, "evaluator")
    found = world.file(number)
    assert set(found) == {"id", "role", "state", "takenAt", "commit", "parts", "changed", "diff"}
    assert (found["id"], found["role"], found["state"], found["commit"]) == (1, "evaluator", "open", world.commit)
    assert (found["changed"], found["diff"]) == ({}, None)
    parts = found["parts"]
    assert set(parts) == {"integration", "evidence", "inputs", "main", "kept"}
    assert set(parts["integration"]) == {"index", "files", "submodules", "links"}
    assert parts["integration"]["files"]["sub/c.txt"] == f"100644 {fp._sha(b'c' + bytes([10]))}"
    assert set(parts["evidence"]) == {"RESULT.json", "footprint.json", "evidence/log.txt"}
    assert set(parts["inputs"]) == {"INTENT.md", "kata.config", PLAN_PATH, "uv.lock"}
    assert set(parts["main"]) == {"note.txt"}
    assert "a.txt" in parts["kept"]["T1#1"] and path.is_dir()
    assert krun_record.open_fingerprints(world.run) == [found]
    assert (world.run.dir / "fingerprints/1.json").read_text(encoding="utf-8").endswith("}\n")
    assert take(world.run, "researcher") == 2


def test_l18_only_a_judge_gets_a_copy_of_the_evidence(world):
    for role in ("evaluator", "red-team", "researcher"):
        number = take(world.run, role)
        copy = world.run.dir / "evidence" / str(number)
        if role in fp.JUDGES:
            assert (copy / "evidence/log.txt").read_text(encoding="utf-8") == "evidence/log.txt 1\n"
        else:
            assert not copy.exists()


def test_l18_a_number_is_not_used_again_after_a_crash(world):
    (world.run.dir / "evidence/4").mkdir(parents=True)
    assert take(world.run, "evaluator") == 5


def test_l18_a_role_has_one_spelling(world):
    for bad in ("", "Evaluator", "red_team", "a b", "../x", None, "-x"):
        with refused("bad-role"):
            take(world.run, bad)
    for near in ("redteam", "eval-uator", "slopcheck"):
        with refused("bad-role", near):
            take(world.run, near)
    assert world.file(take(world.run, "design-author"))["role"] == "design-author"


# --------------------------------------------------------------------------- #
# A6.1: one change in each part
# --------------------------------------------------------------------------- #


def test_a6_1_no_change_matches(world):
    done = world.operation(role="evaluator")
    assert done.exit == 0 and done.data == {"fingerprint": 1, "role": "evaluator", "commit": world.commit}
    assert "installed package is not detected" in done.notes[0]
    done = world.operation(compare=1)
    assert done.exit == 0
    assert done.data == {"fingerprint": 1, "role": "evaluator", "state": "matched", "changed": {}, "then": "accept",
                         "diff": None, "shown": None, "question": None}
    assert world.file(1)["state"] == "matched" and not (world.run.dir / "diffs").exists()


INTEGRATION_CHANGES = {
    "tracked file": (lambda tree: write(tree, "a.txt"), ["a.txt"]),
    "deleted file": (lambda tree: (tree / "a.txt").unlink(), ["a.txt"]),
    "untracked file": (lambda tree: write(tree, "x/new.txt"), ["x/new.txt"]),
    "staged only": (lambda tree: (write(tree, "a.txt"), plain_git(tree, "add", "a.txt"), write(tree, "a.txt", "a\n")), ["(index)"]),
    "commit": (lambda tree: plain_git(tree, "commit", "-q", "--allow-empty", "-m", "x"), ["(commit)"]),
    "bracket folder": (lambda tree: write(tree, "(group)/page.tsx"), ["(group)/page.tsx"]),
}


def test_a6_1_a_change_in_the_integration_worktree_voids(world):
    take(world.run, "evaluator")
    for name, (act, expected) in INTEGRATION_CHANGES.items():
        plain_git(world.tree, "reset", "-q", "--hard", world.commit)
        plain_git(world.tree, "clean", "-fdq")
        assert compare(world.run, 1).matched, f"before: {name}"
        act(world.tree)
        found = compare(world.run, 1)
        assert (found.matched, found.then, found.changed) == (False, "again", {"integration": expected}), name
    done = world.operation(compare=1)
    assert done.exit == 1 and done.data["state"] == "void" and done.data["changed"] == {"integration": expected}
    assert (world.run.dir / done.data["diff"] / "integration/(group)/page.tsx").exists()


@posix_only
def test_a6_1_the_mode_and_a_link_count(world):
    take(world.run, "evaluator")
    (world.tree / "a.txt").chmod(0o755)
    (world.tree / "b.txt").unlink()
    (world.tree / "b.txt").symlink_to("a.txt")
    assert compare(world.run, 1).changed == {"integration": ["a.txt", "b.txt"]}
    settle(world.run, 1)
    saved = json.loads((world.run.dir / "diffs/fingerprint-1/difference.json").read_text(encoding="utf-8"))
    assert saved["parts"]["integration"]["b.txt"]["after"] == "120000 a.txt" and saved["notCopied"] == ["integration/b.txt"]


@posix_only
def test_a6_1_a_folder_replaced_by_a_link_hides_nothing(world, tmp_path):
    take(world.run, "evaluator")
    outside = tmp_path / "outside"
    shutil.copytree(world.tree / "sub", outside)
    shutil.rmtree(world.tree / "sub")
    (world.tree / "sub").symlink_to(outside)
    assert compare(world.run, 1).changed == {"integration": ["sub", "sub/c.txt"]}


def test_a6_1_a_change_that_git_was_told_not_to_watch_is_seen(world):
    take(world.run, "evaluator")
    plain_git(world.tree, "update-index", "--assume-unchanged", "a.txt")
    write(world.tree, "a.txt")
    assert plain_git(world.tree, "status", "--porcelain") == ""
    assert compare(world.run, 1).changed == {"integration": ["(index)", "a.txt"]}


def test_a6_1_looking_with_git_is_no_change(world):
    take(world.run, "evaluator")
    os.utime(world.tree / "a.txt", (1, 1))
    index = world.repo / ".git/worktrees/integration/index"
    before = index.read_bytes()
    plain_git(world.tree, "status")
    assert index.read_bytes() != before  # Git rewrites the file on a mere look
    assert compare(world.run, 1).matched


def test_a6_1_a_nested_repository_or_a_rewritten_pointer_voids(world):
    take(world.run, "evaluator")
    nested = world.tree / "x"
    nested.mkdir()
    plain_git(nested, "init", "-q")
    names = compare(world.run, 1).changed["integration"]
    assert len(names) == 1 and names[0].startswith("(cannot be compared: another repository inside")
    shutil.rmtree(nested)
    write(world.tree, ".git", "gitdir: /nowhere\n")
    assert "names another repository" in compare(world.run, 1).changed["integration"][0]
    assert world.operation(compare=1).data["state"] == "void"


def test_a6_1_ignored_rebuildable_and_report_files_do_not_count(world):
    world.merge(".gitignore", ".kata/\n*.log\n")
    take(world.run, "evaluator")
    for name in ("x.log", ".kata/reports/evaluation/r.json", "node_modules/p/index.js", "sub/__pycache__/c.pyc",
                 "env/pyvenv.cfg", "env/lib/x.py", "kata.graph.json"):
        write(world.tree, name)
    assert compare(world.run, 1).matched


def test_a6_1_a_rebuildable_name_cannot_hide_tracked_work(world):
    world.merge("node_modules/kept.js")
    take(world.run, "evaluator")
    write(world.tree, "node_modules/kept.js", "changed\n")
    write(world.tree, "node_modules/more.js")
    write(world.tree, "sub/pyvenv.cfg")
    assert compare(world.run, 1).changed == {"integration": ["node_modules/kept.js", "node_modules/more.js", "sub/pyvenv.cfg"]}


def test_l20_the_config_of_the_run_adds_rebuildable_names(tmp_path):
    world = World(tmp_path, config={"mode": "essential", "rebuildable": [".turbo"]})
    take(world.run, "evaluator")
    write(world.tree, ".turbo/x")
    write(world.repo, ".turbo/x")
    assert compare(world.run, 1).matched and compare_main(world.run).files == ()
    write(world.repo, "kata.config", json.dumps({"mode": "essential", "rebuildable": [".turbo", ".mine"]}))
    write(world.tree, ".mine/x")
    assert compare(world.run, 1).changed["integration"] == [".mine/x"]  # the live file adds nothing


def test_a6_1_a_submodule_folder_counts(tmp_path):
    world = submodule_world(tmp_path)
    assert world.file(take(world.run, "evaluator"))["parts"]["integration"]["submodules"] == {"libs/sub": []}
    write(world.tree, "libs/sub/x/hidden.txt")
    assert plain_git(world.tree, "status", "--porcelain") == ""
    assert compare(world.run, 1).changed == {"integration": ["libs/sub/x/hidden.txt"]}
    with refused("integration-not-clean", "libs/sub/x/hidden.txt"):
        take(world.run, "red-team")


@posix_only
def test_a6_1_a_package_link_counts(world, tmp_path):
    package = tmp_path / "package"
    package.mkdir()
    link = world.tree / "node_modules/p"
    link.parent.mkdir()
    link.symlink_to(package)
    world.run.record["packages"]["links"][str(world.tree)] = {"node_modules/p": str(package)}
    assert world.file(take(world.run, "evaluator"))["parts"]["integration"]["links"] == {"node_modules/p": str(package)}
    assert compare(world.run, 1).matched
    link.unlink()
    link.symlink_to(tmp_path)
    assert compare(world.run, 1).changed == {"integration": ["node_modules/p"]}
    with refused("link-changed", "node_modules/p"):
        take(world.run, "red-team")
    links = world.run.record["packages"]["links"][str(world.tree)]
    links["node_modules/p"] = str(tmp_path)  # a judge that also edits the record gains nothing
    assert compare(world.run, 1).changed == {"integration": ["node_modules/p"]}
    links["node_modules/p"] = str(package)
    link.unlink()
    assert compare(world.run, 1).changed == {"integration": ["node_modules/p"]}


@posix_only
def test_a6_6_a_package_link_counts_after_a_merge_too(world, tmp_path):
    world.merge(".gitignore", ".kata/\nnode_modules/\n")
    link = world.tree / "node_modules/p"
    link.parent.mkdir()
    link.symlink_to(world.repo)
    world.run.record["packages"]["links"][str(world.tree)] = {"node_modules/p": str(world.repo)}
    take(world.run, "researcher")
    world.merge("a.txt")
    assert compare(world.run, 1).matched
    link.unlink()
    link.symlink_to(tmp_path)
    assert compare(world.run, 1).changed == {"integration": ["node_modules/p"]}


def test_a6_1_a_change_in_the_evidence_voids(world):
    take(world.run, "evaluator")
    for name in (*fp.EVIDENCE_FILES, "evidence/log.txt", "evidence/deep/new.txt"):
        place = world.tree / ".kata" / name
        old = place.read_bytes() if place.exists() else None
        write(world.tree, f".kata/{name}", "forged\n")
        found = compare(world.run, 1)
        assert (found.then, found.changed) == ("again", {"evidence": [name]})
        place.unlink() if old is None else place.write_bytes(old)
    assert compare(world.run, 1).matched


@posix_only
def test_a6_1_evidence_behind_a_link_voids(world, tmp_path):
    take(world.run, "evaluator")
    kata = world.tree / ".kata"
    shutil.copy(kata / "RESULT.json", tmp_path / "same.json")
    (kata / "RESULT.json").unlink()
    (kata / "RESULT.json").symlink_to(tmp_path / "same.json")
    assert compare(world.run, 1).changed == {"evidence": ["RESULT.json"]}
    with refused("evidence-unreadable", "RESULT.json"):
        take(world.run, "evaluator")
    kata.rename(tmp_path / "moved")
    kata.symlink_to(tmp_path / "moved")
    assert "is not a plain folder" in compare(world.run, 1).changed["evidence"][0]
    with refused("link-in-path"):
        take(world.run, "evaluator")


def test_a6_1_a_changed_input_voids_without_a_retry(world):
    take(world.run, "evaluator")
    for name in ("INTENT.md", "kata.config", PLAN_PATH, "uv.lock"):
        old = (world.repo / name).read_bytes()
        write(world.repo, name, "{}\n")
        found = compare(world.run, 1)
        assert (found.matched, found.then, found.changed) == (False, "operator", {"inputs": [name]})
        assert found.inputs == compare_inputs(world.run)
        with refused("inputs-changed", name):  # nobody judges again before the operator has decided
            take(world.run, "evaluator")
        (world.repo / name).write_bytes(old)
        assert compare(world.run, 1).matched
    write(world.repo, "uv.lock")
    done = world.operation(compare=1)
    assert done.exit == 1 and (done.data["state"], done.data["then"]) == ("void", "operator")
    assert done.data["shown"] == compare_inputs(world.run).sha256


def test_a6_1_an_input_changed_in_the_integration_worktree_is_no_retry_either(world):
    take(world.run, "evaluator")
    for name in ("uv.lock", "web/package-lock.json", PLAN_PATH):
        write(world.tree, name)
        found = compare(world.run, 1)
        assert (found.then, found.changed, found.inputs.files) == ("operator", {"integration": [name], "inputs": [name]}, ())
        world.restore_worktree()


def test_a6_1_a_change_in_main_is_only_reported(world):
    take(world.run, "evaluator")
    mine = write(world.repo, "a.txt", "mine\n")
    write(world.repo, "note.txt")
    done = world.operation(compare=1)
    assert done.exit == 0 and (done.data["state"], done.data["then"]) == ("matched", "accept")
    assert done.data["changed"] == {"main": ["a.txt", "note.txt"]}
    assert done.notes == ("Changed in the main checkout, reported only: a.txt, note.txt",)
    assert mine.read_text(encoding="utf-8") == "mine\n"
    saved = json.loads((world.run.dir / done.data["diff"] / "difference.json").read_text(encoding="utf-8"))
    assert set(saved["parts"]["main"]) == {"a.txt", "note.txt"}


def test_a6_1_a_change_in_a_kept_worktree_is_only_reported(world):
    path = world.task_worktree()
    take(world.run, "evaluator")
    write(path, "a.txt")
    write(path, "new.txt")
    done = world.operation(compare=1)
    assert done.exit == 0 and done.data["changed"] == {"kept": ["T1#1: a.txt", "T1#1: new.txt"]}
    assert "kept task worktrees" in done.notes[0]


def test_l18_a_worktree_at_work_is_not_a_kept_one(world):
    path = world.task_worktree(state="running")
    assert world.file(take(world.run, "researcher"))["parts"]["kept"] == {}
    write(path, "a.txt")
    assert compare(world.run, 1).changed == {}


def test_l18_a_kept_worktree_that_git_may_not_read_is_hashed_without_git(world):
    path = world.task_worktree()
    (path / "x").mkdir()
    plain_git(path / "x", "init", "-q")
    write(path, "x/f.txt")
    assert "x/f.txt" in world.file(take(world.run, "evaluator"))["parts"]["kept"]["T1#1"]
    write(path, "x/f.txt", "again\n")
    assert compare(world.run, 1).changed == {"kept": ["T1#1: x/f.txt"]}
    shutil.rmtree(path)
    assert compare(world.run, 1).changed == {"kept": ["T1#1: the worktree is gone"]}


# --------------------------------------------------------------------------- #
# When no fingerprint can be taken
# --------------------------------------------------------------------------- #


def test_l18_taking_needs_a_clean_worktree_at_the_recorded_commit(world):
    write(world.tree, "a.txt")
    with refused("integration-not-clean", "a.txt"):
        take(world.run, "evaluator")
    world.restore_worktree()
    write(world.tree, "new.txt")
    with refused("integration-not-clean", "new.txt"):
        take(world.run, "researcher")
    world.restore_worktree()
    write(world.tree, "a.txt")
    plain_git(world.tree, "add", "a.txt")
    with refused("integration-not-clean", "a.txt"):  # staged, so the files equal the index
        take(world.run, "evaluator")
    world.restore_worktree()
    plain_git(world.tree, "update-index", "--assume-unchanged", "b.txt")
    with refused("integration-not-clean", "b.txt"):
        take(world.run, "evaluator")
    plain_git(world.tree, "update-index", "--no-assume-unchanged", "b.txt")
    plain_git(world.tree, "commit", "-q", "--allow-empty", "-m", "x")
    with refused("integration-moved"):
        take(world.run, "evaluator")
    assert not (world.run.dir / "fingerprints").exists()
    world.run.record["integration"]["path"] = None
    with refused("no-integration"):
        take(world.run, "evaluator")


@needs_rights
def test_l18_a_part_that_cannot_be_read_fails_the_gate(world):
    def locked(place, act):
        place.chmod(0)
        try:
            return act()
        finally:
            place.chmod(0o755)

    def taking(code):
        with refused(code):
            take(world.run, "evaluator")

    result, evidence, sub = world.tree / ".kata/RESULT.json", world.tree / ".kata/evidence", world.tree / "sub"
    result.chmod(0o755)
    locked(result, lambda: taking("evidence-unreadable"))
    locked(evidence, lambda: taking("unreadable-folder"))
    locked(sub, lambda: taking("unreadable-folder"))
    take(world.run, "evaluator")
    assert locked(result, lambda: compare(world.run, 1)).changed == {"evidence": ["RESULT.json"]}
    assert set(locked(evidence, lambda: compare(world.run, 1)).changed) == {"integration", "evidence"}
    assert "cannot be read" in locked(sub, lambda: compare(world.run, 1)).changed["integration"][0]
    (evidence / "new").mkdir()
    assert locked(evidence / "new", lambda: compare(world.run, 1)).changed["evidence"] == ["evidence/new"]
    assert compare(world.run, 1).matched


# --------------------------------------------------------------------------- #
# Comparing, closing, the second mismatch
# --------------------------------------------------------------------------- #


def test_l18_compare_only_reads(world):
    world.task_worktree()
    take(world.run, "evaluator")
    write(world.tree, "a.txt")
    write(world.repo, "note.txt")
    before = snapshot(world.repo)
    first = compare(world.run, 1)
    assert compare(world.run, 1) == first and not first.matched
    assert snapshot(world.repo) == before


def test_l18_a_closed_fingerprint_is_not_compared_again(world):
    take(world.run, "evaluator")
    settle(world.run, 1)
    for call in (compare, settle, fp.void):
        with refused("fingerprint-closed", "1"):
            call(world.run, 1)
    with refused("no-fingerprint", "7"):
        compare(world.run, 7)


def test_a6_2_a_second_mismatch_stops(world):
    for number, then in ((1, "again"), (2, "stop")):
        take(world.run, "evaluator")
        write(world.tree, "a.txt")
        done = world.operation(compare=number)
        assert done.exit == 1 and done.data["then"] == then
        world.restore_worktree()
    question = world.run.record["questions"][0]
    assert json.loads((world.run.dir / "record.json").read_text(encoding="utf-8"))["questions"] == [question]
    assert done.data["question"] == question["id"] and question["scope"] == "run" and "a.txt" in question["text"]
    with refused("question-open"):
        krun_record.require_open_for_work(world.run)
    for unattended in (False, True):
        world.run.record["attended"] = not unattended
        with refused("run-stopped", str(question["id"])):
            take(world.run, "evaluator")
    assert take(world.run, "red-team") == 3  # another role has its own count
    question["answer"] = "evaluate again"
    assert take(world.run, "evaluator") == 4
    write(world.tree, ".kata/RESULT.json", "forged\n")
    assert settle(world.run, 4).then == "stop"


def test_a6_2_a_match_or_a_change_of_an_input_does_not_count(world):
    take(world.run, "evaluator")
    write(world.tree, "a.txt")
    assert settle(world.run, 1).then == "again"
    world.restore_worktree()
    take(world.run, "evaluator")
    assert settle(world.run, 2).then == "accept"
    take(world.run, "evaluator")
    old = (world.repo / "INTENT.md").read_text(encoding="utf-8")
    write(world.repo, "INTENT.md")
    assert settle(world.run, 3).then == "operator"
    write(world.repo, "INTENT.md", old)
    take(world.run, "evaluator")
    fp.void(world.run, 4)
    assert world.file(4)["state"] == "void"
    take(world.run, "evaluator")
    write(world.tree, "a.txt")
    assert settle(world.run, 5).then == "again"


def test_a6_2_an_attempt_beside_this_one_is_no_first_attempt(world):
    take(world.run, "researcher")
    take(world.run, "researcher")
    write(world.tree, "a.txt")
    assert settle(world.run, 1).then == "again"
    assert settle(world.run, 2).then == "again"


def test_a6_6_a_researcher_may_overlap_a_merge(world):
    take(world.run, "researcher")
    commit = world.merge("a.txt")
    found = compare(world.run, 1)
    assert found.matched and world.run.record["integration"]["commit"] == commit != world.file(1)["commit"]
    take(world.run, "evaluator")
    world.merge("b.txt")
    # Nothing may be merged beside a judge.
    assert compare(world.run, 2).changed == {"integration": ["(commit)", "(index)", "b.txt"]}


def test_a6_6_a_mismatch_during_a_merge_is_discarded_retried_once_and_parked(world):
    for number, then in ((1, "again"), (2, "park")):
        take(world.run, "researcher")
        world.merge("a.txt", f"merged {number}\n")
        write(world.tree, "sub/c.txt")
        write(world.tree, "x.txt")
        done = world.operation(compare=number)
        assert done.exit == 1 and done.data["then"] == then
        assert done.data["changed"] == {"integration": ["sub/c.txt", "x.txt"]}
        world.restore_worktree()
    assert done.data["question"] is None and world.run.record["questions"] == []
    krun_record.require_open_for_work(world.run)  # the run goes on
    take(world.run, "researcher")


def test_a6_6_a_researcher_ends_at_the_recorded_commit(world):
    take(world.run, "researcher")
    plain_git(world.tree, "commit", "-q", "--allow-empty", "-m", "not by Kata")
    assert compare(world.run, 1).changed == {"integration": ["(commit)"]}
    world.run.record["integration"]["commit"] = plain_git(world.tree, "rev-parse", "HEAD")
    plain_git(world.tree, "reset", "-q", "--hard", "HEAD~1")
    assert compare(world.run, 1).changed == {"integration": ["(commit)"]}


# --------------------------------------------------------------------------- #
# Saving and restoring
# --------------------------------------------------------------------------- #


def spoil(world: World) -> None:
    write(world.tree, "a.txt", "judge\n")
    write(world.tree, "new/x.txt", "judge\n")
    write(world.tree, ".kata/RESULT.json", "forged\n")
    write(world.tree, ".kata/mutation.json", "forged\n")
    (world.tree / ".kata/footprint.json").unlink()


def test_l18_after_a_void_verdict_both_equal_the_before_value(world):
    take(world.run, "evaluator")
    before = world.file(1)["parts"]
    spoil(world)
    done = world.operation(compare=1)
    diff = world.run.dir / done.data["diff"]
    assert (diff / "integration/a.txt").read_text(encoding="utf-8") == "judge\n"
    assert (diff / "integration/new/x.txt").exists() and (diff / "evidence/RESULT.json").read_text(encoding="utf-8") == "forged\n"
    assert world.file(1)["diff"] == "diffs/fingerprint-1"
    with refused("not-restored", "a.txt", "new/x.txt"):  # the worktree comes first
        restore_evidence(world.run, 1)
    world.restore_worktree()
    assert restore_evidence(world.run, 1) is None
    parts = world.file(take(world.run, "evaluator"))["parts"]
    assert parts["integration"] == before["integration"] and parts["evidence"] == before["evidence"]
    assert not (world.tree / ".kata/mutation.json").exists()


def test_l18_evidence_replaced_by_folders_is_restored(world):
    take(world.run, "evaluator")
    kata = world.tree / ".kata"
    (kata / "RESULT.json").unlink()
    write(kata, "RESULT.json/deep/x")
    shutil.rmtree(kata / "evidence")
    write(kata, "evidence")
    settle(world.run, 1)
    restore_evidence(world.run, 1)
    assert compare(world.run, take(world.run, "evaluator")).matched
    assert (kata / "evidence/log.txt").read_text(encoding="utf-8") == "evidence/log.txt 1\n"


@posix_only
def test_l18_restoring_follows_no_link(world, tmp_path):
    take(world.run, "evaluator")
    kata, outside = world.tree / ".kata", write(tmp_path, "outside/log.txt", "mine\n")
    shutil.rmtree(kata / "evidence")
    (kata / "evidence").symlink_to(outside.parent)
    (kata / "RESULT.json").unlink()
    (kata / "RESULT.json").symlink_to(outside)
    settle(world.run, 1)
    restore_evidence(world.run, 1)
    assert outside.read_text(encoding="utf-8") == "mine\n" and not (kata / "evidence").is_symlink()


def test_l18_what_may_not_be_restored(world):
    take(world.run, "evaluator")
    with refused("not-void", "1"):  # an open one would match again, and the judge's edit would be forgotten
        restore_evidence(world.run, 1)
    fp.void(world.run, 1)
    take(world.run, "researcher")
    fp.void(world.run, 2)
    with refused("no-evidence-copy"):
        restore_evidence(world.run, 2)
    spoil(world)
    write(world.run.dir, "evidence/1/RESULT.json", "damaged\n")
    with refused("copy-damaged", "RESULT.json"):
        restore_evidence(world.run, 1)
    write(world.run.dir, "evidence/1/RESULT.json", "RESULT.json 1\n")
    assert (world.tree / ".kata/RESULT.json").read_text(encoding="utf-8") == "forged\n"
    commit = world.run.record["integration"]["commit"]
    world.run.record["integration"]["commit"] = "0" * 40
    with refused("older-fingerprint"):
        restore_evidence(world.run, 1)
    world.run.record["integration"]["commit"] = commit
    world.restore_worktree()
    restore_evidence(world.run, 1)  # resume saved no difference, so this does, before it restores
    saved = world.run.dir / world.file(1)["diff"] / "evidence/RESULT.json"
    assert saved.read_text(encoding="utf-8") == "forged\n"


# --------------------------------------------------------------------------- #
# Accepting
# --------------------------------------------------------------------------- #


def test_a_b5_an_accepted_config_matches_and_is_used(world):
    take(world.run, "evaluator")
    old = (world.run.dir / "inputs/kata.config").read_bytes()
    write(world.repo, "kata.config", '{"mode": "standard"}\n')
    assert not compare(world.run, 1).matched and krun_record.config(world.run)["mode"] == "essential"
    accept_inputs(world.run, compare_inputs(world.run).sha256)
    assert compare(world.run, 1).matched
    assert krun_record.config(world.run)["mode"] == "standard"
    assert (world.run.dir / "inputs/kata.config.before-1").read_bytes() == old
    write(world.repo, "kata.config", '{"mode": "advanced"}\n')
    accept_inputs(world.run, compare_inputs(world.run).sha256)
    assert (world.run.dir / "inputs/kata.config.before-2").read_bytes() == b'{"mode": "standard"}\n'
    assert sorted(path.name for path in world.run.dir.iterdir() if path.name.startswith("inputs")) == ["inputs"]


def test_l18_accepting_updates_the_recorded_hashes(tmp_path):
    world = World(tmp_path, files={**FILES, ".gitignore": ".kata/\n"})  # the inputs are untracked, so main records them
    files = world.run.record["main"]["files"]
    assert {"INTENT.md", "kata.config"} <= set(files)
    text = plan_text({"T1": ["a.txt"]})
    for name, content in {"INTENT.md": "# More\n", "kata.config": "{}\n", PLAN_PATH: text, "uv.lock": "lock 2\n"}.items():
        write(world.repo, name, content)
    assert compare_main(world.run).files == (PLAN_PATH, "INTENT.md", "kata.config", "uv.lock")
    accept_inputs(world.run, compare_inputs(world.run).sha256)
    assert compare_main(world.run).files == () == compare_inputs(world.run).files
    assert world.run.record["main"]["files"]["INTENT.md"] == f"100644 {fp._sha(b'# More' + bytes([10]))}"
    assert krun_record.saved_plan(world.run).tasks == ("T1",)
    assert json.loads((world.run.dir / "record.json").read_text(encoding="utf-8")) == world.run.record


def test_l18_an_input_that_appears_or_goes(tmp_path):
    world = World(tmp_path)
    (world.repo / "INTENT.md").unlink()
    accept_inputs(world.run, compare_inputs(world.run).sha256)
    assert not (world.run.dir / "inputs/INTENT.md").exists() and compare_inputs(world.run).files == ()
    write(world.repo, "INTENT.md", "# Back\n")
    assert compare_inputs(world.run).files == ("INTENT.md",)
    accept_inputs(world.run, compare_inputs(world.run).sha256)
    assert (world.run.dir / "inputs/INTENT.md").read_text(encoding="utf-8") == "# Back\n"
    (world.repo / PLAN_PATH).unlink()
    with refused("no-plan"):
        accept_inputs(world.run, compare_inputs(world.run).sha256)


@pytest.mark.parametrize("name, code", [("kata.config", "bad-config"), (PLAN_PATH, "plan-invalid")])
def test_l18_an_input_that_cannot_be_used_is_not_taken_over(world, name, code):
    write(world.repo, name, "{")
    before, record = snapshot(world.run.dir), json.dumps(world.run.record)
    with refused(code):
        accept_inputs(world.run, compare_inputs(world.run).sha256)
    assert snapshot(world.run.dir) == before and json.dumps(world.run.record) == record


def test_l18_accepting_again_after_a_crash(world, monkeypatch):
    write(world.repo, PLAN_PATH, plan_text({"T1": ["a.txt"]}))
    real = krun_env.write_in

    def fails(root, rel, data, **more):
        if rel == "inputs/PLAN.md":
            raise OSError(errno.EIO, "stop")
        real(root, rel, data, **more)

    monkeypatch.setattr(krun_env, "write_in", fails)
    with pytest.raises(OSError):
        accept_inputs(world.run, compare_inputs(world.run).sha256)
    monkeypatch.undo()
    assert compare_inputs(world.run).files == (PLAN_PATH,)
    accept_inputs(world.run, compare_inputs(world.run).sha256)
    assert krun_record.saved_plan(world.run).tasks == ("T1",)


def test_r_n6_an_edit_while_it_is_accepted_is_refused(world, monkeypatch):
    write(world.repo, "INTENT.md", "# Seen\n")
    shown, real = compare_inputs(world.run).sha256, fp._refuse_other_than

    def edited_after(*args):
        real(*args)
        write(world.repo, "INTENT.md", "# Not seen\n")

    monkeypatch.setattr(fp, "_refuse_other_than", edited_after)
    with refused("difference-changed", "INTENT.md"):
        accept_inputs(world.run, shown)
    assert (world.run.dir / "inputs/INTENT.md").read_text(encoding="utf-8") == "# Intent\n"


@pytest.mark.parametrize("name, accept, look", [("kata.config", accept_inputs, compare_inputs), ("a.txt", accept_main, compare_main)])
def test_r_n6_only_the_shown_difference_is_accepted(world, name, accept, look):
    with refused("no-difference"):
        accept(world.run, look(world.run).sha256)
    write(world.repo, name, '{"mode": "standard"}\n')
    shown = look(world.run)
    for missing in (None, ""):
        with pytest.raises(Refusal) as caught:
            accept(world.run, missing)
        assert caught.value.code == "difference-changed" and caught.value.items == (name,)
        assert caught.value.message.endswith(shown.sha256)
    write(world.repo, name, '{"mode": "advanced"}\n')
    before = snapshot(world.run.dir)
    with pytest.raises(Refusal) as caught:
        accept(world.run, shown.sha256)
    assert caught.value.items == (name,) and caught.value.message.endswith(look(world.run).sha256) and look(world.run).sha256 != shown.sha256
    assert snapshot(world.run.dir) == before
    accept(world.run, look(world.run).sha256)
    assert look(world.run).files == ()


def test_r_n6_through_the_choice_operation(world):
    args = {"kind": "accept-inputs", "name": None, "scope": None, "reason": None, "answer": "Yes, take it."}
    write(world.repo, "INTENT.md", "# More\n")
    with refused("difference-changed", "INTENT.md"):
        krun_record.op_choice(world.run, Namespace(**args, shown=None))
    assert world.run.record["choices"] == []
    krun_record.op_choice(world.run, Namespace(**args, shown=compare_inputs(world.run).sha256))
    write(world.repo, "a.txt")
    krun_record.op_choice(world.run, Namespace(**{**args, "kind": "accept-main-change"}, shown=compare_main(world.run).sha256))
    assert [choice["kind"] for choice in world.run.record["choices"]] == ["accept-inputs", "accept-main-change"]


# --------------------------------------------------------------------------- #
# The main checkout (L15)
# --------------------------------------------------------------------------- #


def test_l15_the_copy_holds_changed_and_untracked_files(tmp_path):
    made = make_run(tmp_path, files=FILES)
    write(made.repo, "a.txt", "mine\n")
    write(made.repo, "new/n.txt", "mine\n")
    write(made.repo, "[id].tsx", "mine\n")
    write(made.repo, "b.txt", "staged\n")
    plain_git(made.repo, "add", "b.txt")
    (made.repo / "sub/c.txt").unlink()
    write(made.repo, ".kata/board/x")
    write(made.repo, "kata.graph.json")
    write(made.repo, "node_modules/p/i.js")
    state = measure_main(made.repo)
    copied = ("[id].tsx", "a.txt", "b.txt", "new/n.txt")
    assert state.copies == copied and state.size == 3 * 5 + 7 and not state.too_large and state.uncovered == ()
    assert set(state.files) == {*copied, "sub/c.txt"} and state.files["sub/c.txt"] == "deleted"
    assert (state.path, state.branch, state.commit) == (str(made.repo), "main", made.commit)
    copy_main(made.run, state)
    safety = made.run.dir / "safety"
    assert (safety / "files/new/n.txt").read_text(encoding="utf-8") == "mine\n"
    manifest = json.loads((safety / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["files"] == {name: state.files[name] for name in copied}
    saved = json.loads((made.run.dir / "record.json").read_text(encoding="utf-8"))["main"]
    assert saved == {"path": str(made.repo), "branch": "main", "commit": made.commit, "files": state.files, "uncovered": []}
    assert compare_main(made.run) == fp.Difference((), fp._digest([]))
    with refused("copy-exists"):
        copy_main(made.run, state)
    assert fp.changed_since_copy(made.run) == []
    write(made.repo, "a.txt", "later\n")
    (made.repo / "new/n.txt").unlink()
    assert fp.changed_since_copy(made.run) == ["a.txt", "new/n.txt"]


@posix_only
def test_l15_a_link_is_recorded_as_a_link(tmp_path):
    made = make_run(tmp_path)
    secret = write(tmp_path, "secret.txt", "secret\n")
    (made.repo / "link").symlink_to(secret)
    (made.repo / "folder").symlink_to(tmp_path)
    state = measure_main(made.repo)
    assert state.files == {"link": f"120000 {secret}", "folder": f"120000 {tmp_path}"} and state.copies == ()
    copy_main(made.run, state)
    assert not (made.run.dir / "safety/files").exists()
    assert (made.run.dir / "safety").stat().st_mode & 0o777 == 0o700
    write(tmp_path, "secret.txt", "other\n")
    assert compare_main(made.run).files == ()
    (made.repo / "link").unlink()
    (made.repo / "link").symlink_to(made.repo)
    assert compare_main(made.run).files == ("link",)


def test_l15_a_config_that_cannot_be_used_is_refused_before_the_run(tmp_path):
    repo = make_repo(tmp_path)
    for text in ("{", "[]", '{"rebuildable": "x"}', '{"rebuildable": [1]}'):
        write(repo, "kata.config", text)
        with refused("bad-config", "kata.config"):
            measure_main(repo)


def test_l15_a_large_copy_needs_an_answer(tmp_path, monkeypatch):
    repo = make_repo(tmp_path)
    write(repo, "big", "12345")
    monkeypatch.setattr(fp, "COPY_LIMIT", 5)
    assert not measure_main(repo).too_large
    monkeypatch.setattr(fp, "COPY_LIMIT", 4)
    assert measure_main(repo).too_large


@needs_rights
def test_l15_what_cannot_be_read_is_named(tmp_path):
    made = make_run(tmp_path, files={**FILES, ".gitignore": ".kata/\n/INTENT.md\n/kata.config\n/hidden/\n"})
    for name in ("locked/x", "hidden/x", "file.txt"):
        write(made.repo, name)
    for name in ("locked", "hidden", "file.txt"):
        (made.repo / name).chmod(0)
    try:
        state = measure_main(made.repo)
        assert state.uncovered == ("file.txt", "locked") and state.files == {} and state.copies == ()
        copy_main(made.run, state)
        assert compare_main(made.run).files == ()
        (made.repo / "sub").chmod(0)
        difference = compare_main(made.run)
        assert difference.files == ("sub", "sub/c.txt")
        accept_main(made.run, difference.sha256)
        assert compare_main(made.run).files == ()
    finally:
        for name in ("locked", "hidden", "file.txt", "sub"):
            (made.repo / name).chmod(0o755)
    assert compare_main(made.run).files == ("file.txt", "locked/x")  # sub/c.txt is as committed


def test_l15_a_full_disk_leaves_no_copy(tmp_path, monkeypatch):
    made = make_run(tmp_path, files=FILES)
    for name in ("a.txt", "b.txt"):
        write(made.repo, name)
    state, record = measure_main(made.repo), json.dumps(made.run.record)
    real, seen = krun_env.write_in, []

    def full(root, rel, data, **more):
        seen.append(rel)
        if len(seen) == 2:
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        real(root, rel, data, **more)

    monkeypatch.setattr(krun_env, "write_in", full)
    with refused("copy-failed"):
        copy_main(made.run, state)
    assert not (made.run.dir / "safety").exists() and json.dumps(made.run.record) == record
    monkeypatch.undo()
    write(made.repo, "b.txt", "edited meanwhile\n")
    with refused("main-changed", "b.txt"):
        copy_main(made.run, state)
    assert not (made.run.dir / "safety").exists()


def test_l15_main_is_compared_and_never_changed(world):
    before = snapshot(world.repo / "sub", world.repo / ".planning")
    write(world.repo, "a.txt", "mine\n")
    write(world.repo, "new.txt")
    (world.repo / "b.txt").unlink()
    found = compare_main(world.run)
    assert found.files == ("a.txt", "b.txt", "new.txt") and found.notes == () and compare_main(world.run) == found
    accept_main(world.run, found.sha256)
    assert compare_main(world.run).files == ()
    assert (world.repo / "a.txt").read_text(encoding="utf-8") == "mine\n" and snapshot(world.repo / "sub", world.repo / ".planning") == before
    write(world.repo, "a.txt", "a\n")  # back to the commit is a change too
    assert compare_main(world.run).files == ("a.txt",)


def test_l15_a_commit_of_the_same_content_is_no_change(tmp_path):
    made = make_run(tmp_path, files=FILES)
    write(made.repo, "a.txt", "mine\n")
    write(made.repo, "new.txt")
    copy_main(made.run, measure_main(made.repo))
    plain_git(made.repo, "add", "-A")
    plain_git(made.repo, "commit", "-q", "-m", "mine")
    assert compare_main(made.run).files == ()


def test_b_m7_a_changed_steering_file_is_only_reported(world):
    for text in ("one\n", "two\n"):  # new, then changed again
        write(world.repo, "STEERING.md", text)
        found = compare_main(world.run)
        assert found.files == () and len(found.notes) == 1 and found.notes[0].startswith("STEERING.md changed")
    with refused("no-difference"):
        accept_main(world.run, found.sha256)
    take(world.run, "evaluator")
    write(world.repo, "STEERING.md", "three\n")
    done = world.operation(compare=1)
    assert done.exit == 0 and done.data["changed"] == {} and done.notes[0].startswith("STEERING.md changed")
    write(world.repo, "a.txt")
    accept_main(world.run, compare_main(world.run).sha256)
    assert compare_main(world.run).notes  # accepting something else does not silence it


def test_b_m7_a_steering_file_that_git_ignores_is_watched_too(tmp_path):
    made = make_run(tmp_path, files={".gitignore": ".kata/\n/INTENT.md\n/kata.config\nSTEERING.md\n"})
    write(made.repo, "STEERING.md")
    state = measure_main(made.repo)
    assert state.copies == ()
    copy_main(made.run, state)
    assert compare_main(made.run).notes == ()
    write(made.repo, "STEERING.md", "later\n")
    assert compare_main(made.run).notes


def test_l15_the_run_s_own_worktrees_in_main_are_left_out(world):
    place = world.repo / "trees/T1"
    given = attempt(world.run, "T1", path=str(place))
    plain_git(world.repo, "worktree", "add", "-q", "-b", given["branch"], str(place), world.commit)
    assert compare_main(world.run).files
    krun_record.move(world.run, "T1", "running", attempt=given)
    assert compare_main(world.run).files == ()


# --------------------------------------------------------------------------- #
# Submodules and nested repositories in <main>
# --------------------------------------------------------------------------- #


def submodule_world(tmp_path: Path) -> World:
    library = make_repo(tmp_path, "library", {"x.txt": "x\n", "y.txt": "y\n"})

    class WithSubmodule(World):
        def __init__(self) -> None:
            self.repo, self.commit, self.run = make_run(tmp_path, files=FILES, deps=make_deps(now=ticking()))
            plain_git(self.repo, "-c", "protocol.file.allow=always", "submodule", "--quiet", "add", str(library), "libs/sub")
            plain_git(self.repo, "commit", "-q", "-m", "submodule")
            self.commit = plain_git(self.repo, "rev-parse", "HEAD")
            branch = self.run.record["integration"]["branch"]
            self.tree = self.repo / ".kata/worktrees/integration"
            plain_git(self.repo, "worktree", "add", "-q", "-b", branch, str(self.tree), self.commit)
            self.run.record["integration"].update(path=str(self.tree), commit=self.commit)
            copy_main(self.run, measure_main(self.repo))

    return WithSubmodule()


def test_l15_nested_repositories_are_hashed_file_by_file(tmp_path, monkeypatch):
    world = submodule_world(tmp_path)
    shutil.rmtree(world.run.dir / "safety")
    sub, nested = world.repo / "libs/sub", world.repo / "deep/nested"
    write(sub, "x.txt", "mine\n")
    nested.mkdir(parents=True)
    plain_git(nested, "init", "-q")
    write(nested, "n.txt")
    write(nested, "node_modules/p/i.js")
    write(nested, "inner/i.txt")
    plain_git(nested / "inner", "init", "-q")
    state = measure_main(world.repo)
    everything = {"libs/sub/x.txt", "libs/sub/y.txt", "libs/sub/README.md", "libs/sub/.gitignore", "deep/nested/n.txt", "deep/nested/inner/i.txt"}
    assert set(state.files) == everything and state.uncovered == ()
    assert state.copies == ("deep/nested/inner/i.txt", "deep/nested/n.txt", "libs/sub/x.txt")
    copy_main(world.run, state)

    real, used = krun_git.git, []

    def watched(repo, *args, worktree=None, **more):
        used.append(Path(repo))
        return real(repo, *args, worktree=worktree, **more)

    monkeypatch.setattr(krun_git, "git", watched)
    plain_git(sub, "config", "filter.x.clean", "touch ran")  # settings that would run now
    write(sub, "y.txt", "later\n")
    write(nested, "more.txt")
    (nested / "n.txt").unlink()
    assert compare_main(world.run).files == ("deep/nested/more.txt", "deep/nested/n.txt", "libs/sub/y.txt")
    assert set(used) == {world.repo}


def test_l15_a_nested_repository_that_could_run_a_program_is_not_listed_with_git(tmp_path):
    made = make_run(tmp_path)
    nested = made.repo / "nested"
    nested.mkdir()
    plain_git(nested, "init", "-q")
    write(nested, "n.txt")
    write(nested, ".gitattributes", "* filter=x\n")
    plain_git(nested, "config", "filter.x.clean", "touch ran")
    state = measure_main(made.repo)
    assert state.uncovered == ("nested",) and "nested/n.txt" in state.files and state.copies == ()
    assert not (nested / "ran").exists()
    copy_main(made.run, state)
    write(nested, "n.txt", "later\n")
    assert compare_main(made.run).files == ("nested/n.txt",)


def test_l15_a_submodule_that_git_cannot_read_is_named_and_hashed(tmp_path):
    world = submodule_world(tmp_path)
    write(world.repo, "libs/sub/.git", "gitdir: /nowhere\n")
    write(world.repo, "libs/sub/x.txt", "mine\n")
    state = measure_main(world.repo)
    assert state.uncovered == ("libs/sub",) and "libs/sub/x.txt" in state.files and state.copies == ()
    assert compare_main(world.run).files == ("libs/sub/x.txt",)


def test_l15_files_in_an_empty_submodule_folder_are_seen(tmp_path):
    world = submodule_world(tmp_path)
    plain_git(world.repo, "submodule", "--quiet", "deinit", "-f", "libs/sub")
    write(world.repo, "libs/sub/lost.txt")
    state = measure_main(world.repo)
    assert state.copies == ("libs/sub/lost.txt",)


def test_a6_1_a_folder_replaced_by_a_file_hides_nothing(world):
    take(world.run, "evaluator")
    shutil.rmtree(world.tree / "sub")
    write(world.tree, "sub")
    assert compare(world.run, 1).changed == {"integration": ["sub", "sub/c.txt"]}


def test_l15_kata_s_own_folder_is_left_out_also_when_git_does_not_ignore_it(tmp_path):
    repo = make_repo(tmp_path, files={".gitignore": ""})
    write(repo, ".kata/board/x")
    write(repo, ".kata/tree/x")
    plain_git(repo / ".kata/tree", "init", "-q")
    assert measure_main(repo).files == {}


def test_l15_a_submodule_replaced_by_a_file_is_a_change(tmp_path):
    world = submodule_world(tmp_path)
    shutil.rmtree(world.repo / "libs/sub")
    write(world.repo, "libs/sub")
    assert compare_main(world.run).files == ("libs/sub", "libs/sub/.gitignore", "libs/sub/README.md", "libs/sub/x.txt", "libs/sub/y.txt")
    assert "libs/sub" in measure_main(world.repo).copies


@needs_rights
def test_l15_what_is_odd_in_a_nested_repository_is_named(tmp_path):
    repo = make_repo(tmp_path)
    nested = repo / "nested"
    write(nested, "locked/x")
    plain_git(nested, "init", "-q")
    os.mkfifo(nested / "pipe")
    (nested / "locked").chmod(0)
    try:
        state = measure_main(repo)
    finally:
        (nested / "locked").chmod(0o755)
    assert state.files == {"nested/pipe": "special"} and state.uncovered == ("nested/locked",) and state.copies == ()


def test_l15_a_plan_that_the_run_took_over_is_no_change(world):
    text = plan_text({"T1": ["a.txt"]})
    write(world.repo, PLAN_PATH, text)
    assert compare_main(world.run).files == (PLAN_PATH,)
    write(world.run.dir, "inputs/PLAN.md", text)  # as start-checks does after the plan was frozen again
    assert compare_main(world.run).files == ()



# --------------------------------------------------------------------------- #
# The operation, and its words
# --------------------------------------------------------------------------- #


def test_l32_the_operation_takes_one_of_its_two_arguments(world):
    for args in ({}, {"role": "evaluator", "compare": 1}):
        with refused("bad-arguments"):
            world.operation(**args)
    world.operation(role="evaluator")
    assert world.operation(compare="1").exit == 0


def test_l18_kata_says_detected():
    text = Path(fp.__file__).read_text(encoding="utf-8").lower()
    assert "detects" in text and "prevent" not in text


def test_l15_an_edit_that_git_was_told_to_overlook_is_copied_and_watched(world):
    """Such files hold local settings, and nobody would hear that they are missing in the run."""
    for option, name in (("--skip-worktree", "a.txt"), ("--assume-unchanged", "b.txt")):
        plain_git(world.repo, "update-index", option, name)
    assert not {"a.txt", "b.txt"} & set(measure_main(world.repo).files)
    write(world.repo, "a.txt", "local\n")
    write(world.repo, "b.txt", "local\n")
    state = measure_main(world.repo)
    assert {"a.txt", "b.txt"} <= set(state.files) and {"a.txt", "b.txt"} <= set(state.copies)
    (world.repo / "a.txt").unlink()  # with this mark a missing file is what the operator asked Git for
    (world.repo / "b.txt").unlink()
    found = measure_main(world.repo).files
    assert "a.txt" not in found and found["b.txt"] == "deleted"
