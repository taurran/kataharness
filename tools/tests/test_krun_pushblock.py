"""Tests for krun_pushblock (DESIGN L34). Real Git, and only repositories that the tests make."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest
from krun_testkit import make_repo, plain_git

import krun_env
import krun_pushblock
from krun_env import Refusal

RUN = "20260102-sample-1a2b"
posix = pytest.mark.skipif(os.name == "nt", reason="Windows unverified")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch) -> Path:
    """A repository with a second worktree ``wt`` beside it, and no settings of this machine."""
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    empty = tmp_path / "no-settings"
    empty.write_text("")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "none"))
    made = make_repo(tmp_path)
    plain_git(made, "worktree", "add", "-q", "-b", "side", str(made.parent / "wt"))
    return made


def hook(repo: Path) -> Path:
    return repo / ".git" / "hooks" / "pre-push"


def push(folder: Path, tmp_path: Path) -> bool:
    """Push for real, as a user would, to a bare repository of this test. True when it arrived."""
    target = tmp_path / "target.git"
    if not target.exists():
        plain_git(tmp_path, "init", "-q", "--bare", str(target))
    plain_git(folder, "push", "-q", str(target), "HEAD:refs/heads/arrived", check=False)
    arrived = bool(plain_git(target, "for-each-ref"))
    if arrived:
        plain_git(target, "update-ref", "-d", "refs/heads/arrived")
    return arrived


def no_process(monkeypatch):
    """Fail when a hook runs. Reading a setting with Git is allowed."""
    real = krun_env.run

    def guarded(argv, **more):
        assert "hook" not in argv, "a hook was started"
        return real(argv, **more)
    monkeypatch.setattr(krun_env, "run", guarded)


@posix
def test_a5_4_install_and_prove_from_main_and_a_worktree(repo, tmp_path):
    worktree = repo.parent / "wt"
    assert push(repo, tmp_path) and push(worktree, tmp_path)
    state = krun_pushblock.install(repo, RUN)
    assert state == {"state": "active", "path": str(hook(repo)), "sha256": hashlib.sha256(hook(repo).read_bytes()).hexdigest()}
    assert krun_pushblock.prove(repo, worktree) is True
    assert krun_pushblock.prove(repo, repo) is True
    assert not push(repo, tmp_path) and not push(worktree, tmp_path)


@posix
def test_a5_4_the_message_names_the_run_and_how_to_remove_it(tmp_path):
    repo = make_repo(tmp_path, name="it's $HOME `x`")
    krun_pushblock.install(repo, RUN)
    done = krun_env.run([str(hook(repo))], cwd=tmp_path, env={"PATH": os.environ["PATH"]}, timeout=30)
    assert done.exit == 1 and done.out == ""
    first, second, path = done.err.splitlines()
    assert RUN in first and "delete this file" in second and path == str(hook(repo))
    assert krun_pushblock.prove(repo, repo)


@posix
def test_a5_4_prove_also_works_inside_the_own_environment(repo):
    krun_pushblock.install(repo, RUN)
    with krun_env.own_environment(repo):
        assert krun_pushblock.prove(repo, repo.parent / "wt") is True


@posix
def test_a5_4_prove_is_false_without_a_hook_that_refuses(repo):
    worktree = repo.parent / "wt"
    assert krun_pushblock.prove(repo, worktree) is False  # Git fails when there is no hook. That is no refusal
    krun_pushblock.install(repo, RUN)
    hook(repo).chmod(0o644)
    assert krun_pushblock.prove(repo, worktree) is False
    text = hook(repo).read_text()
    for changed in (text.replace("exit 1", "exit 0"), "#!/bin/sh\nexit 1\n"):
        hook(repo).write_text(changed)
        hook(repo).chmod(0o755)
        assert krun_pushblock.prove(repo, worktree) is False


@posix
def test_a5_4_prove_sees_a_setting_that_only_the_worktree_has(repo, tmp_path):
    worktree = repo.parent / "wt"
    krun_pushblock.install(repo, RUN)
    plain_git(repo, "config", "extensions.worktreeConfig", "true")
    plain_git(worktree, "config", "--worktree", "core.hooksPath", str(tmp_path / "elsewhere"))
    assert push(worktree, tmp_path)
    assert krun_pushblock.prove(repo, worktree) is False
    assert krun_pushblock.prove(repo, repo) is True
    plain_git(worktree, "config", "--worktree", "--unset", "core.hooksPath")
    assert krun_pushblock.prove(repo, worktree) is True
    plain_git(repo, "config", "--worktree", "core.hooksPath", str(tmp_path / "elsewhere"))  # only <main>
    assert krun_pushblock.prove(repo, worktree) is False


def test_a5_4_a_hook_that_hangs_proves_nothing_and_gets_no_git_variable_of_kata(repo, monkeypatch):
    real, seen = krun_env.run, []

    def run(argv, **more):
        if "hook" not in argv:
            return real(argv, **more)
        seen.append(more["env"])
        return krun_env.Completed(tuple(argv), 1, "", "KataHarness: pushing", timed_out)
    monkeypatch.setattr(krun_env, "run", run)
    with krun_env.own_environment(repo):
        for timed_out in (False, True):
            assert krun_pushblock.prove(repo, repo) is not timed_out
    assert seen and not any(name.startswith("GIT_") for env in seen for name in env)


def test_a5_4_verify_after_a_changed_file_starts_no_hook(repo, monkeypatch):
    state = krun_pushblock.install(repo, RUN)
    no_process(monkeypatch)
    assert krun_pushblock.verify(repo, state) == "active"
    text = hook(repo).read_bytes()
    hook(repo).write_bytes(text + b"\n")
    assert krun_pushblock.verify(repo, state) == "no longer active"
    hook(repo).write_bytes(text)
    assert krun_pushblock.verify(repo, {**state, "state": "no longer active"}) == "active"
    hook(repo).unlink()
    assert krun_pushblock.verify(repo, state) == "no longer active"


@posix
def test_a5_4_verify_after_a_link_or_a_lost_permission(repo, tmp_path):
    state = krun_pushblock.install(repo, RUN)
    hook(repo).chmod(0o644)
    assert krun_pushblock.verify(repo, state) == "no longer active"
    hook(repo).chmod(0o755)
    hook(repo).rename(tmp_path / "copy")
    hook(repo).symlink_to(tmp_path / "copy")
    assert krun_pushblock.verify(repo, state) == "no longer active"


@pytest.mark.parametrize("scope", ["--local", "--global"])
def test_a5_4_verify_after_a_changed_setting(repo, scope, monkeypatch):
    if scope == "--global" and os.name == "nt":
        pytest.skip("Windows unverified")
    state = krun_pushblock.install(repo, RUN)
    plain_git(repo, "config", scope, "core.hooksPath", ".husky")
    no_process(monkeypatch)
    assert krun_pushblock.verify(repo, state) == "no longer active"
    with krun_env.own_environment(repo):
        assert krun_pushblock.verify(repo, state) == "no longer active"


def test_a5_4_verify_ignores_katas_own_setting(repo):
    state = krun_pushblock.install(repo, RUN)
    with krun_env.own_environment(repo):
        assert krun_pushblock.verify(repo, state) == "active"


@pytest.mark.parametrize("scope", ["--local", "--global"])
def test_a5_4_not_installed_when_the_hooks_path_is_set(repo, scope):
    if scope == "--global" and os.name == "nt":
        pytest.skip("Windows unverified")
    plain_git(repo, "config", scope, "core.hooksPath", ".husky")
    problem = krun_pushblock.obstacle(repo)
    assert problem.code == "hooks-path-set" and ".husky" in problem.message and "No push block is active" in problem.message
    state = krun_pushblock.install(repo, RUN)
    assert state["state"] == "unavailable" and state["sha256"] is None and not hook(repo).exists()


def test_a5_4_a_foreign_hook_is_kept(repo):
    hook(repo).parent.mkdir(exist_ok=True)
    hook(repo).write_text("#!/bin/sh\necho mine\n")
    problem = krun_pushblock.obstacle(repo)
    assert problem.code == "push-hook-exists" and problem.items == (str(hook(repo)),)
    state = krun_pushblock.install(repo, RUN)
    assert state["state"] == "unavailable"
    assert krun_pushblock.verify(repo, state) == "unavailable"
    assert krun_pushblock.remove(repo, state) == "unavailable"
    assert hook(repo).read_text() == "#!/bin/sh\necho mine\n"


def test_a5_4_a_hook_that_appears_during_the_install_is_kept(repo, monkeypatch):
    hook(repo).parent.mkdir(exist_ok=True)
    hook(repo).write_text("theirs")
    monkeypatch.setattr(krun_pushblock, "obstacle", lambda repo: None)
    assert krun_pushblock.install(repo, RUN)["state"] == "unavailable"
    assert hook(repo).read_text() == "theirs"


@posix
def test_a5_4_nothing_is_written_through_a_linked_hook_folder(repo, tmp_path, monkeypatch):
    folder = hook(repo).parent
    for name in os.listdir(folder) if folder.exists() else ():
        (folder / name).unlink()
    if folder.exists():
        folder.rmdir()
    (tmp_path / "shared").mkdir()
    folder.symlink_to(tmp_path / "shared")
    assert krun_pushblock.obstacle(repo).code == "hooks-folder-is-link"
    assert krun_pushblock.install(repo, RUN)["state"] == "unavailable"
    monkeypatch.setattr(krun_pushblock, "obstacle", lambda repo: None)  # the link came after the look
    with pytest.raises(Refusal, match="is a link"):
        krun_pushblock.install(repo, RUN)
    assert os.listdir(tmp_path / "shared") == []


def test_a5_4_the_hook_folder_is_made_when_missing(repo):
    folder = hook(repo).parent
    if folder.exists():
        for name in os.listdir(folder):
            (folder / name).unlink()
        folder.rmdir()
    assert krun_pushblock.obstacle(repo) is None
    assert krun_pushblock.install(repo, RUN)["state"] == "active"


def test_a5_4_removed_only_when_unchanged(repo, tmp_path):
    state = krun_pushblock.install(repo, RUN)
    text = hook(repo).read_bytes()
    hook(repo).write_bytes(text + b"# mine\n")
    assert krun_pushblock.remove(repo, state) == "no longer active"
    assert hook(repo).read_bytes() == text + b"# mine\n"
    hook(repo).write_bytes(text)
    assert krun_pushblock.remove(repo, {**state, "sha256": None}) == "no longer active"
    assert krun_pushblock.remove(repo, {**state, "state": "removed"}) == "removed" and hook(repo).exists()
    assert krun_pushblock.remove(repo, {**state, "state": "declined"}) == "declined" and hook(repo).exists()
    assert krun_pushblock.remove(repo, krun_pushblock.planned(repo, "20260102-other-1a2b")) == "no longer active"
    assert krun_pushblock.remove(repo, {**state, "state": "no longer active"}) == "removed"
    assert not hook(repo).exists()
    assert krun_pushblock.remove(repo, state) == "removed"
    assert push(repo, tmp_path)


def test_a5_4_a_block_left_by_a_crash_can_be_removed_without_its_record(repo):
    krun_pushblock.install(repo, RUN)
    assert krun_pushblock.remove(repo, krun_pushblock.planned(repo, RUN)) == "removed"
    assert not hook(repo).exists()


def test_a5_4_a_recorded_path_is_never_used_to_delete(repo, tmp_path):
    state = krun_pushblock.install(repo, RUN)
    copy = tmp_path / "copy"
    copy.write_bytes(hook(repo).read_bytes())
    assert krun_pushblock.remove(repo, {**state, "path": str(copy)}) == "removed"
    assert copy.exists() and not hook(repo).exists()


@pytest.mark.parametrize("name", ["", "UPPER-case", "a'; touch x; '", "../up"])
def test_only_a_run_id_gets_into_the_script(repo, name):
    with pytest.raises(Refusal, match="not a run id"):
        krun_pushblock.install(repo, name)
    assert not hook(repo).exists()
