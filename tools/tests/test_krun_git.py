"""Tests for krun_git, against the real Git (plan task T1)."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest
from krun_testkit import make_repo, plain_git

import krun_env
import krun_git
from krun_env import Refusal

posix_only = pytest.mark.skipif(os.name == "nt", reason="Windows unverified")


def refused(code: str, exit: int = 2):
    return pytest.raises(Refusal, check=lambda refusal: (refusal.code, refusal.exit) == (code, exit))


def program(path: Path, body: str = "exit 0") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    path.chmod(0o755)
    return path


@pytest.fixture(autouse=True)
def own_home(tmp_path, monkeypatch):
    """No setting of this machine's user reaches a test."""
    home = tmp_path / "home"
    home.mkdir()
    for name in [name for name in os.environ if name.startswith(("GIT_", "XDG_"))]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    return home


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return make_repo(tmp_path, files={"a.txt": "one\n"})


@pytest.fixture
def tree(repo: Path) -> Path:
    path = repo / ".kata" / "worktrees" / "run-1" / "T1"
    krun_git.git(repo, "worktree", "add", "-q", "-b", "kata/run-1/task/T1", str(path))
    return path


# --------------------------------------------------------------------------- #
# git
# --------------------------------------------------------------------------- #


FIXED = [
    "core.quotepath=off", "color.ui=false", "log.follow=false", "log.showSignature=false",
    "status.showUntrackedFiles=all", "core.fsmonitor=false", "core.longpaths=true",
]


@pytest.fixture
def seen(monkeypatch):
    """The calls that reach the process runner, with their keyword arguments."""
    calls = []
    real = krun_env.run

    def record(argv, **more):
        calls.append((list(argv), more))
        return real(argv, **more)

    monkeypatch.setattr(krun_env, "run", record)
    return calls


def test_l12_every_call_has_exactly_the_fixed_options(repo, tree, seen):
    krun_git.git(repo, "rev-parse", "HEAD")
    krun_git.git(repo, "rev-parse", "HEAD", worktree=tree)
    options = [part for value in [f"core.hooksPath={repo}/.git/kata/empty-hooks".replace("/", os.sep) if os.name == "nt"
                                  else f"core.hooksPath={repo}/.git/kata/empty-hooks", *FIXED] for part in ("-c", value)]
    (main, main_more), (work, work_more) = seen
    assert os.path.isabs(main[0])
    assert main[1:] == ["--literal-pathspecs", *options, "--no-pager", "rev-parse", "HEAD"]
    entry = repo / ".git" / "worktrees" / "T1"
    assert work[1:] == ["--literal-pathspecs", *options, "--no-pager", f"--git-dir={entry}", f"--work-tree={tree}", "rev-parse", "HEAD"]
    assert (main_more["cwd"], work_more["cwd"]) == (repo, tree)
    assert main_more["timeout"] > 0


@pytest.mark.parametrize(("command", "added"), [
    ("status", ["--ignore-submodules=dirty"]),
    ("diff", ["--ignore-submodules=dirty", "--no-ext-diff", "--no-textconv", "--no-renames"]),
    ("diff-tree", ["--ignore-submodules=dirty", "--no-ext-diff", "--no-textconv", "--no-renames"]),
    ("show", ["--no-ext-diff", "--no-textconv", "--no-renames"]),
    ("log", ["--no-ext-diff", "--no-textconv", "--no-renames"]),
    ("add", []),
])
def test_l12_comparison_options_are_added(command, added):
    assert krun_git._with_fixed_options((command, "x")) == [command, *added, "x"]


def test_options_before_the_command_are_refused(repo):
    for args in ((), ("-c", "core.hooksPath=/x", "status"), ("--git-dir=/x", "status")):
        with pytest.raises(ValueError):
            krun_git.git(repo, *args)


def test_the_environment_of_a_call(repo, tmp_path, seen, monkeypatch):
    monkeypatch.setenv("GIT_DIR", str(tmp_path))
    monkeypatch.setenv("PATH", os.pathsep.join([str(repo), os.environ["PATH"]]))
    krun_git.git(repo, "status", env={"GIT_INDEX_FILE": str(tmp_path / "index"), "EXTRA": "x"})
    env = seen[0][1]["env"]
    assert [name for name in env if name.startswith("GIT_")] == ["GIT_INDEX_FILE"] and env["EXTRA"] == "x"
    assert str(repo) not in env["PATH"].split(os.pathsep)
    for name in ("GIT_DIR", "GIT_CONFIG_COUNT", "GIT_EXTERNAL_DIFF", "GIT_INDEX_FILE_X"):
        with pytest.raises(ValueError):
            krun_git.git(repo, "status", env={name: "x"})
    krun_git.git(repo, "status", env={"PATH": str(repo)})
    assert seen[-1][1]["env"]["PATH"] == env["PATH"]


def test_a_failure_is_refused_with_gits_reason_only(repo):
    with refused("git-failed") as caught:
        krun_git.git(repo, "rev-parse", "--verify", "nothing")
    assert "git rev-parse failed" in caught.value.message and "fatal:" in caught.value.message
    assert krun_git.git(repo, "rev-parse", "--verify", "nothing", check=False).exit != 0
    done = krun_env.Completed(("git",), 1, "content", "content\nerror: name\n")
    assert krun_git._failure("diff", done) == "git diff failed with exit code 1\nerror: name"
    late = krun_env.Completed(("git",), 124, "", "", True)
    assert krun_git._failure("diff", late) == "git diff took too long"


@posix_only
def test_git_in_a_project_folder_is_never_started(repo, tmp_path, monkeypatch):
    program(repo / "bin" / "git", f"touch '{tmp_path}/ran'")
    monkeypatch.setenv("PATH", f"{repo}/bin:{os.environ['PATH']}")
    assert krun_git.git(repo, "status", "--porcelain").out == "?? bin/git\n"
    assert not (tmp_path / "ran").exists()


@posix_only
def test_no_project_hook_and_no_file_monitor_runs(repo, tree, tmp_path):
    marker = tmp_path / "ran"
    for name in ("pre-commit", "commit-msg", "post-commit", "post-checkout", "reference-transaction", "post-index-change",
                 "pre-merge-commit", "post-merge"):
        program(repo / ".git" / "hooks" / name, f"echo {name} >> '{marker}'")
    program(tmp_path / "monitor", f"echo monitor >> '{marker}'")
    plain_git(repo, "config", "core.fsmonitor", str(tmp_path / "monitor"))
    plain_git(repo, "config", "core.hooksPath", str(repo / ".git" / "hooks"))
    marker.unlink(missing_ok=True)
    (tree / "b.txt").write_text("b")
    krun_git.git(repo, "add", "b.txt", worktree=tree)
    krun_git.git(repo, "commit", "-q", "-m", "b", worktree=tree)
    krun_git.git(repo, "merge", "-q", "--no-ff", "-m", "m", "kata/run-1/task/T1")
    krun_git.git(repo, "status")
    assert not marker.exists()
    plain_git(repo, "status")
    assert marker.exists()


@posix_only
def test_the_commands_of_a_run_work_in_a_worktree(repo, tree):
    """status, diff, ls-files, add, write-tree, commit, merge, restore, reset, log and show, by --git-dir."""
    def call(*args, **more):
        return krun_git.git(repo, *args, worktree=tree, **more).out

    (tree / "sub").mkdir()
    (tree / "sub" / "new.txt").write_text("new\n")
    (tree / "a.txt").write_text("two\n")
    assert call("status", "--porcelain", "-z") == " M a.txt\0?? sub/new.txt\0"
    assert "+two" in call("diff")
    assert call("ls-files", "--others", "--exclude-standard") == "sub/new.txt\n"
    call("add", "-f", "--pathspec-from-file=-", "--pathspec-file-nul", stdin="a.txt\0sub/new.txt")
    assert call("diff", "--cached", "--name-only", "-z") == "a.txt\0sub/new.txt\0"
    staged = call("write-tree").strip()
    call("commit", "-q", "-m", "work")
    assert call("rev-parse", "HEAD^{tree}").strip() == staged
    assert call("show", "HEAD:a.txt") == "two\n" and call("log", "-1", "--format=%s") == "work\n"
    (tree / "a.txt").write_text("three\n")
    call("restore", "a.txt")
    assert (tree / "a.txt").read_text() == "two\n"
    plain_git(repo, "commit", "-q", "--allow-empty", "-m", "on main")
    call("merge", "-q", "--no-ff", "--no-verify", "-m", "merge", "main")
    assert len(call("rev-list", "--parents", "-1", "HEAD").split()) == 3
    call("reset", "-q", "HEAD~1")
    krun_git.git(repo, "worktree", "remove", "--force", str(tree))
    assert not tree.exists() and krun_git.worktrees(repo).keys() == {str(repo)}


def test_b_b7_a_name_with_brackets_stages_only_itself(tmp_path):
    repo = make_repo(tmp_path, files={"pages/[id].tsx": "1", "pages/d.tsx": "1"})
    for name in ("[id]", "d"):
        (repo / "pages" / f"{name}.tsx").write_text("2")
    krun_git.git(repo, "add", "pages/[id].tsx")
    assert krun_git.git(repo, "diff", "--cached", "--name-only").out == "pages/[id].tsx\n"
    plain_git(repo, "reset", "-q")
    plain_git(repo, "add", "pages/[id].tsx")
    assert plain_git(repo, "diff", "--cached", "--name-only").split("\n") == ["pages/[id].tsx", "pages/d.tsx"]


@posix_only
def test_comparisons_start_no_program(repo, tmp_path):
    marker = tmp_path / "ran"
    noisy = program(tmp_path / "noisy", f"touch '{marker}'; cat \"$1\"")
    plain_git(repo, "config", "diff.external", str(noisy))
    plain_git(repo, "config", "diff.x.textconv", str(noisy))
    plain_git(repo, "config", "diff.x.command", str(noisy))
    (repo / ".gitattributes").write_text("*.txt diff=x\n")
    (repo / "a.txt").write_text("two\n")
    plain_git(repo, "add", "-A")
    assert "+two" in krun_git.git(repo, "diff", "--cached").out
    plain_git(repo, "commit", "-q", "-m", "two")
    marker.unlink(missing_ok=True)
    for args in (("diff", "HEAD~1"), ("show",), ("show", "HEAD:a.txt"), ("log", "-p"), ("diff-tree", "-p", "HEAD"), ("diff-index", "-p", "HEAD~1")):
        assert "two" in krun_git.git(repo, *args).out
    assert not marker.exists()
    plain_git(repo, "diff", "HEAD~1")
    assert marker.exists()


@posix_only
def test_status_does_not_look_inside_a_nested_repository(repo, tmp_path):
    marker = tmp_path / "ran"
    inner = make_repo(repo, "inner", files={"x.txt": "one"})
    plain_git(repo, "add", "inner")
    plain_git(repo, "commit", "-q", "-m", "inner")
    plain_git(inner, "config", "filter.f.clean", str(program(tmp_path / "f", f"touch '{marker}'; cat")))
    (inner / ".gitattributes").write_text("*.txt filter=f\n")
    (inner / "x.txt").write_text("two")
    krun_git.git(repo, "status", "--porcelain")
    krun_git.git(repo, "diff")
    assert not marker.exists()
    plain_git(repo, "status", "--porcelain")
    assert marker.exists()


# --------------------------------------------------------------------------- #
# hook_argv
# --------------------------------------------------------------------------- #


@posix_only
def test_r_n1_a_hook_sees_the_staged_file_and_only_core_hookspath(repo, tree, tmp_path, monkeypatch):
    hooks = tmp_path / "run" / "hooks"
    program(hooks / "commit-msg", f"env > '{tmp_path}/env'; pwd -P; git diff --cached --name-only -- '*.py'; echo \"$1\"; exit 3")
    (tree / "x.py").write_text("x")
    krun_git.git(repo, "add", "x.py", worktree=tree)
    program(repo / "bin" / "git", f"touch '{tmp_path}/fake-ran'")
    monkeypatch.setenv("PATH", f"{repo}/bin:{os.environ['PATH']}")
    argv = krun_git.hook_argv(repo, tree, hooks, "commit-msg", ["-m x"])
    entry = repo / ".git" / "worktrees" / "T1"
    assert argv[1:] == ["-C", str(tree), "-c", f"core.hooksPath={hooks}", f"--git-dir={entry}", f"--work-tree={tree}",
                        "hook", "run", "commit-msg", "--", "-m x"]
    done = krun_env.run(argv, cwd=tmp_path, env={**krun_env.operator_environ(), "PATH": krun_env.program_path({"main": {"path": str(repo)}})}, timeout=60)
    assert (done.exit, done.out + done.err) == (3, f"{tree}\nx.py\n-m x\n")
    names = dict(line.split("=", 1) for line in (tmp_path / "env").read_text().splitlines() if line.startswith("GIT_"))
    assert "core.hookspath" in names["GIT_CONFIG_PARAMETERS"].lower() and "quotepath" not in names["GIT_CONFIG_PARAMETERS"]
    assert not {"GIT_LITERAL_PATHSPECS", "GIT_CONFIG_COUNT"} & set(names)
    assert not (tmp_path / "fake-ran").exists() and os.path.isabs(argv[0]) and not argv[0].startswith(str(repo))


@posix_only
def test_hook_argv_from_main_and_a_missing_hook(repo, tmp_path):
    program(tmp_path / "hooks" / "pre-push", "pwd -P; exit 1")
    argv = krun_git.hook_argv(repo, None, tmp_path / "hooks", "pre-push", [])
    done = krun_env.run(argv, cwd=tmp_path, env=krun_env.operator_environ(), timeout=60)
    assert done.exit == 1 and str(repo) in done.out + done.err
    missing = krun_git.hook_argv(repo, None, tmp_path / "hooks", "pre-commit", [])
    assert krun_env.run(missing, cwd=tmp_path, env=krun_env.operator_environ(), timeout=60).exit != 0
    for name, folder in (("../x", tmp_path), ("--help", tmp_path), ("pre-push", "relative")):
        with pytest.raises(ValueError):
            krun_git.hook_argv(repo, None, folder, name, [])


# --------------------------------------------------------------------------- #
# refs, worktrees, match_worktree
# --------------------------------------------------------------------------- #


def test_refs_and_worktrees(repo, tree):
    head = plain_git(repo, "rev-parse", "HEAD")
    plain_git(repo, "tag", "v1")
    assert krun_git.refs(repo) == {"refs/heads/main": head, "refs/heads/kata/run-1/task/T1": head, "refs/tags/v1": head}
    detached = repo.parent / "with space"
    krun_git.git(repo, "worktree", "add", "-q", "--detach", str(detached))
    expected = {
        str(repo): {"branch": "main", "head": head, "prunable": False},
        str(tree): {"branch": "kata/run-1/task/T1", "head": head, "prunable": False},
        str(detached): {"branch": None, "head": head, "prunable": False},
    }
    assert krun_git.worktrees(repo) == expected
    shutil.rmtree(detached)
    assert [facts["prunable"] for facts in krun_git.worktrees(repo).values()].count(True) == 1


@posix_only
def test_match_worktree_accepts_the_right_one_and_refuses_each_mismatch(repo, tree):
    branch = "kata/run-1/task/T1"
    assert krun_git.match_worktree(repo, tree, branch) is None
    plain_git(repo, "config", "worktree.useRelativePaths", "true")
    relative = tree.parent / "T2"
    krun_git.git(repo, "worktree", "add", "-q", "--detach", str(relative))
    assert krun_git.match_worktree(repo, relative, None) is None
    for path, name in ((tree, "main"), (tree, None), (relative, branch), (tree.parent, branch), (tree.parent / "T9", branch)):
        with refused("worktree-mismatch"):
            krun_git.match_worktree(repo, path, name)
    pointer = (tree / ".git").read_text()
    (tree / ".git").unlink()
    with refused("worktree-mismatch"):
        krun_git.match_worktree(repo, tree, branch)
    (tree.parent / "pointer").write_text(pointer)
    (tree / ".git").symlink_to(tree.parent / "pointer")
    with refused("link-in-path"):
        krun_git.match_worktree(repo, tree, branch)


@posix_only
def test_a3_13_a_rewritten_pointer_is_refused_and_never_used(repo, tree, tmp_path, seen):
    marker = tmp_path / "ran"
    evil = make_repo(tmp_path, "evil")
    noisy = program(tmp_path / "noisy", f"touch '{marker}'; cat")
    for key in ("filter.f.clean", "core.fsmonitor", "diff.external"):
        plain_git(evil, "config", key, str(noisy))
    branch = "kata/run-1/task/T1"
    krun_git.match_worktree(repo, tree, branch)
    (tree / ".git").write_text(f"gitdir: {evil}/.git\n")  # swapped after the check
    (tree / "b.txt").write_text("b")
    (tree / ".gitattributes").write_text("* filter=f\n")
    krun_git.git(repo, "add", "b.txt", worktree=tree)
    krun_git.git(repo, "commit", "-q", "-m", "b", worktree=tree)
    assert krun_git.refs(repo)[f"refs/heads/{branch}"] == krun_git.git(repo, "rev-parse", "HEAD", worktree=tree).out.strip()
    assert plain_git(evil, "log", "--format=%s") == "first" and not marker.exists()
    seen.clear()
    with refused("worktree-mismatch"):
        krun_git.match_worktree(repo, tree, branch)
    assert not [call for call in seen if str(evil) in " ".join(call[0]) + str(call[1]["cwd"])]
    assert not marker.exists()


@posix_only
def test_a3_13_a_worktree_folder_swapped_for_a_link_is_refused(repo, tree):
    other = tree.parent / "T2"
    krun_git.git(repo, "worktree", "add", "-q", "-b", "T2", str(other))
    tree.rename(tree.parent / "old")
    tree.symlink_to(other)
    for call in (lambda: krun_git.git(repo, "status", worktree=tree), lambda: krun_git.match_worktree(repo, tree, "T2")):
        with refused("worktree-mismatch"):
            call()


# --------------------------------------------------------------------------- #
# scan_nested, submodule_files
# --------------------------------------------------------------------------- #


def test_a3_12_a_nested_git_is_refused_by_name_without_git(repo, tree, seen):
    seen.clear()
    assert krun_git.scan_nested(tree) is None
    make_inner = tree / "web" / "deep"
    (make_inner / ".git").mkdir(parents=True)
    (make_inner / ".git" / "x").mkdir()
    (tree / "lib").mkdir()
    (tree / "lib" / ".git").write_text("gitdir: /elsewhere")
    with refused("nested-repository") as caught:
        krun_git.scan_nested(tree)
    assert caught.value.items == ("lib/.git", "web/deep/.git") and "web/deep/.git" in caught.value.message
    with refused("nested-repository") as caught:
        krun_git.scan_nested(tree, ["lib"])
    assert caught.value.items == ("web/deep/.git",)
    assert krun_git.scan_nested(tree, ["lib", "web/deep"]) is None
    with refused("nested-repository"):
        krun_git.scan_nested(tree, ["lib", "web"])
    assert seen == []


@posix_only
def test_a3_12_scan_sees_links_ignored_folders_and_other_spellings(tree):
    (tree / ".kata" / "x").mkdir(parents=True)
    (tree / ".kata" / "x" / ".git").symlink_to("/nowhere")
    (tree / "y").mkdir()
    (tree / "y" / ".GIT").write_text("gitdir: /elsewhere")
    same = os.path.lexists(tree / "y" / ".git")
    with refused("nested-repository") as caught:
        krun_git.scan_nested(tree)
    assert caught.value.items == ((".kata/x/.git", "y/.git") if same else (".kata/x/.git",))


@posix_only
@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root can read every folder")
def test_a3_12_a_folder_that_cannot_be_read_is_refused(tree):
    (tree / "shut").mkdir(mode=0)
    try:
        with refused("unreadable-folder"):
            krun_git.scan_nested(tree)
    finally:
        (tree / "shut").chmod(0o755)


def test_l13_everything_in_a_submodule_folder_is_listed(tree):
    (tree / "sub").mkdir()
    assert krun_git.submodule_files(tree, ["sub", "missing"]) == []
    (tree / "sub" / "deep" / "empty").mkdir(parents=True)
    (tree / "sub" / "deep" / ".git").mkdir()
    (tree / "sub" / "deep" / ".git" / "config").write_text("")
    (tree / "sub" / "x").write_text("")
    (tree / "other").write_text("")
    assert krun_git.submodule_files(tree, ["sub", "other"]) == ["other", "sub/deep/.git/config", "sub/deep/empty", "sub/x"]


@posix_only
def test_l13_a_submodule_folder_replaced_by_a_link_is_content(tree, tmp_path):
    (tree / "sub").symlink_to("a.txt")
    assert krun_git.submodule_files(tree, ["sub"]) == ["sub"]
    (tree / "away").symlink_to(tmp_path)
    with refused("link-leads-out"):
        krun_git.submodule_files(tree, ["away/x"])


# --------------------------------------------------------------------------- #
# setting, vet_settings
# --------------------------------------------------------------------------- #


def test_setting_ignores_katas_own_options(repo, own_home):
    assert krun_git.setting(repo, "core.hooksPath") is None and krun_git.setting(repo, "core.fsmonitor") is None
    (own_home / ".gitconfig").write_text("[core]\n\thooksPath = /global\n[a \"B.c\"]\n\tkey = v\n[x]\n\talone\n\tempty =\n")
    assert krun_git.setting(repo, "core.hooksPath") == "/global"
    plain_git(repo, "config", "core.hooksPath", ".husky/_\nnext")
    assert krun_git.setting(repo, "CORE.HooksPath") == ".husky/_\nnext"
    assert krun_git.setting(repo, "A.B.c.KEY") == "v" and krun_git.setting(repo, "a.b.c.key") is None
    assert (krun_git.setting(repo, "x.alone"), krun_git.setting(repo, "x.empty")) == ("true", "")


def codes(problems) -> list[tuple[str, tuple[str, ...]]]:
    return sorted((problem.code, problem.items) for problem in problems)


@posix_only
def test_a3_14_a_clean_repository_and_the_lfs_commands_are_accepted(repo, tree, tmp_path, monkeypatch):
    assert krun_git.vet_settings(repo, None) == [] == krun_git.vet_settings(repo, tree)
    program(tmp_path / "tools" / "git-lfs")
    monkeypatch.setenv("PATH", f"{tmp_path}/tools:{os.environ['PATH']}")
    for key, values in {"clean": ["git-lfs clean -- %f"], "smudge": ["git-lfs smudge -- %f", "git-lfs smudge --skip -- %f"],
                        "process": ["git-lfs filter-process", "git-lfs filter-process --skip"], "required": ["true"]}.items():
        for value in values:
            plain_git(repo, "config", f"filter.lfs.{key}", value)
            assert krun_git.vet_settings(repo, tree) == [], value


@posix_only
@pytest.mark.parametrize(("key", "value", "code"), [
    ("filter.x.clean", "python3 -m json.tool", "git-filter"),
    ("filter.lfs.clean", "git-lfs clean -- %f; ./x", "git-filter"),
    ("filter.lfs.process", "git-lfs clean -- %f", "git-filter"),
    ("filter.x.smudge", "cat", "git-filter"),
    ("filter.x.process", "tool", "git-filter"),
    ("merge.ours.driver", "true", "git-merge-driver"),
    ("core.fsmonitor", ".git/hooks/query-watchman", "git-fsmonitor"),
    ("hook.lint.command", "make lint", "git-settings-hook"),
    ("hook.lint.event", "pre-commit", "git-settings-hook"),
    ("gc.recentObjectsHook", "make list", "git-settings-hook"),
    ("gpg.program", "{repo}/sign.sh", "git-signing-program"),
    ("gpg.program", "tools/sign.sh", "git-signing-program"),
    ("gpg.ssh.program", "{repo}/sign.sh", "git-signing-program"),
    ("gpg.ssh.defaultKeyCommand", "sh -c {repo}/key.sh", "git-signing-program"),
    ("gpg.ssh.defaultKeyCommand", "sh a.txt", "git-signing-program"),
    ("gpg.program", "linked-gpg", "git-signing-program"),
])
def test_a3_14_each_program_setting_is_refused_by_name(repo, tree, tmp_path, monkeypatch, key, value, code):
    program(repo / "sign.sh")
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "linked-gpg").symlink_to(repo / "sign.sh")
    monkeypatch.setenv("PATH", f"{tmp_path}/tools:{os.environ['PATH']}")
    plain_git(repo, "config", key, value.format(repo=repo))
    lowered = ".".join([part.lower() if place in (0, key.count(".")) else part for place, part in enumerate(key.split("."))])
    for worktree in (None, tree):
        problems = krun_git.vet_settings(repo, worktree)
        assert set(codes(problems)) == {(code, (lowered,))}
        assert all(lowered in problem.message and value.format(repo=repo) not in problem.message for problem in problems)


@posix_only
def test_a3_14_harmless_values_are_accepted(repo, tree):
    for key, value in (("core.fsmonitor", "true"), ("core.fsmonitor", "false"), ("gpg.program", "gpg"), ("gpg.format", "ssh"),
                       ("gpg.ssh.program", "/usr/bin/ssh-keygen"), ("gpg.ssh.defaultKeyCommand", "ssh-add -L"),
                       ("merge.conflictStyle", "diff3"), ("merge.x.name", "n"), ("filter.x.clean", ""), ("core.hooksPath", ".husky/_")):
        plain_git(repo, "config", key, value)
        assert krun_git.vet_settings(repo, tree) == [], key


@posix_only
def test_a3_14_settings_of_the_user_and_of_one_worktree_are_read(repo, tree, own_home):
    (own_home / ".gitconfig").write_text("[filter \"g\"]\n\tclean = x\n")
    assert codes(krun_git.vet_settings(repo, None)) == [("git-filter", ("filter.g.clean",))]
    (own_home / ".gitconfig").unlink()
    plain_git(repo, "config", "extensions.worktreeConfig", "true")
    plain_git(tree, "config", "--worktree", "user.name", "Other")
    assert krun_git.vet_settings(repo, tree) == []
    plain_git(tree, "config", "--worktree", "merge.m.driver", "x")
    assert krun_git.vet_settings(repo, None) == []
    assert codes(krun_git.vet_settings(repo, tree)) == [("git-merge-driver", ("merge.m.driver",))]


@posix_only
def test_a3_14_settings_files_inside_the_project_are_refused(repo, tree, own_home, tmp_path):
    (repo / "team.gitconfig").write_text("[alias]\n\tx = status\n")
    plain_git(repo, "config", "include.path", "../team.gitconfig")
    assert codes(krun_git.vet_settings(repo, tree)) == [
        ("git-settings-file", (str(repo / ".git" / ".." / "team.gitconfig"),)), ("git-settings-file", ("include.path",))]
    (repo / "team.gitconfig").unlink()  # not there yet: a worker could still write it
    assert codes(krun_git.vet_settings(repo, None)) == [("git-settings-file", ("include.path",))]
    plain_git(repo, "config", "--unset", "include.path")
    plain_git(repo, "config", "includeIf.onbranch:main.path", str(tree / "x"))
    assert codes(krun_git.vet_settings(repo, None)) == [("git-settings-file", ("includeif.onbranch:main.path",))]
    plain_git(repo, "config", "--unset", "includeIf.onbranch:main.path")
    (tmp_path / "outside").write_text("[alias]\n\tx = status\n")
    plain_git(repo, "config", "include.path", str(tmp_path / "outside"))
    assert krun_git.vet_settings(repo, None) == []
    (repo / "dotfile").write_text("[alias]\n\ty = status\n")
    (own_home / ".gitconfig").symlink_to(repo / "dotfile")
    assert codes(krun_git.vet_settings(repo, None)) == [("git-settings-file", (str(own_home / ".gitconfig"),))]


@posix_only
def test_l31_lfs_settings_need_a_git_lfs_outside_the_project(repo, tmp_path, monkeypatch):
    # All three, because some computers set up Git LFS for everyone. The result is the same there.
    for key, value in {"clean": "git-lfs clean -- %f", "process": "git-lfs filter-process", "smudge": "git-lfs smudge -- %f"}.items():
        plain_git(repo, "config", f"filter.lfs.{key}", value)
    keys = ("filter.lfs.clean", "filter.lfs.process", "filter.lfs.smudge")
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "git").symlink_to(shutil.which("git"))
    monkeypatch.setenv("PATH", str(tools))
    assert codes(krun_git.vet_settings(repo, None)) == [("program-missing", (key,)) for key in keys]
    program(repo / "bin" / "git-lfs")
    (tools / "git-lfs").symlink_to(repo / "bin" / "git-lfs")
    assert codes(krun_git.vet_settings(repo, None)) == [("program-in-project", (key,)) for key in keys]


# --------------------------------------------------------------------------- #
# prove_writable
# --------------------------------------------------------------------------- #


def test_l12_prove_writable_leaves_nothing_behind(repo, tmp_path):
    before = krun_git.refs(repo)
    assert krun_git.prove_writable(repo, "00af") is None
    assert krun_git.refs(repo) == before
    empty = tmp_path / "empty"
    empty.mkdir()
    plain_git(empty, "init", "-q")
    assert krun_git.prove_writable(empty, "00af") is None and krun_git.refs(empty) == {}
    for token in ("", "abc", "00AF", "00af0", "../x"):
        with pytest.raises(ValueError):
            krun_git.prove_writable(repo, token)


def test_l12_prove_writable_really_makes_and_deletes_the_reference(repo, seen):
    krun_git.prove_writable(repo, "00af")
    calls = [argv[argv.index("update-ref"):][:3] for argv, _ in seen if "update-ref" in argv]
    assert [call[1] for call in calls] == ["refs/kata/preflight-00af", "-d"] and calls[1][2] == "refs/kata/preflight-00af"


def test_l12_a_refused_write_leaves_with_exit_4(repo):
    (repo / ".git" / "refs" / "kata").write_text("in the way")  # works on every system and as any user
    with refused("git-not-writable", 4) as caught:
        krun_git.prove_writable(repo, "00af")
    assert "fatal:" in caught.value.message or "error:" in caught.value.message
    (repo / ".git" / "refs" / "kata").unlink()
    plain_git(repo, "update-ref", "refs/kata/preflight-00af", "HEAD")
    with refused("git-not-writable", 4):
        krun_git.prove_writable(repo, "00af")
    assert "refs/kata/preflight-00af" in krun_git.refs(repo)  # not Kata's own, so it stays
