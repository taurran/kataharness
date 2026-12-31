"""Tests for krun_env: processes, environments, programs and paths (plan task T1)."""
from __future__ import annotations

import hashlib
import json
import os
import signal
import stat
import subprocess
import sys
import tempfile
import time
from datetime import UTC
from pathlib import Path

import pytest
from krun_testkit import PROBE_FAIL, PROBE_PASS, codex_calls, fake_codex, make_deps, make_repo, plain_git

import krun_env
from krun_env import Refusal

posix_only = pytest.mark.skipif(os.name == "nt", reason="Windows unverified")


def program(folder: Path, name: str, body: str = "exit 0") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def record_of(repo: Path, **more: object) -> dict:
    return {"main": {"path": str(repo)}, **more}


def refused(code: str):
    return pytest.raises(Refusal, check=lambda refusal: refusal.code == code)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return make_repo(tmp_path)


@pytest.fixture(params=["by-folder", "by-path"])
def access(request, monkeypatch):
    """Both ways of file access: POSIX (dir_fd) and the one Windows uses."""
    if request.param == "by-path":
        monkeypatch.setattr(krun_env, "_BY_FOLDER", False)
        monkeypatch.setattr(krun_env, "_NOFOLLOW", 0)
        monkeypatch.setattr(krun_env, "_FILE", krun_env._FILE & ~getattr(os, "O_NOFOLLOW", 0))
    elif not krun_env._BY_FOLDER:
        pytest.skip("Windows unverified")


# --------------------------------------------------------------------------- #
# Results, refusals and Deps
# --------------------------------------------------------------------------- #


def test_refusal_and_question_carry_their_exit_codes():
    refusal = Refusal("a-code", "why", ["x"])
    assert (refusal.code, refusal.message, refusal.items, refusal.exit) == ("a-code", "why", ("x",), 2)
    assert Refusal("c", "m", exit=4).exit == 4
    question = krun_env.Question("q", "text", ["stop"], ["t"])
    assert (question.code, question.text, question.options, question.items, question.exit) == ("q", "text", ("stop",), ("t",), 3)


def test_default_deps_are_real():
    deps = krun_env.DEFAULT_DEPS
    assert deps.run is krun_env.run and deps.environ is os.environ and deps.os_name == os.name
    assert deps.now().tzinfo is UTC
    assert [len(deps.token(n)) for n in (4, 5, 16)] == [4, 5, 16]
    assert int(deps.token(16), 16) != int(deps.token(16), 16)
    assert deps.fault("item-planned") is None


def test_r_n1_default_temp_dirs_hold_every_writable_temporary_folder(monkeypatch, tmp_path):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    folders = krun_env.Deps().temp_dirs
    for name in ("/tmp", str(tmp_path), tempfile.gettempdir()):
        assert Path(os.path.realpath(name)) in folders


def test_install_root_is_above_the_sets_folder(monkeypatch, tmp_path):
    monkeypatch.setattr(krun_env, "__file__", str(tmp_path / "root" / "sets" / "codex-abc" / "tools" / "krun_env.py"))
    assert krun_env.Deps().install_root == (tmp_path / "root").resolve()
    monkeypatch.setattr(krun_env, "__file__", str(tmp_path / "checkout" / "tools" / "krun_env.py"))
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    assert krun_env.Deps().install_root == tmp_path / "home" / ".kata-install"


def test_testkit_deps_are_fixed_and_separate():
    deps = make_deps()
    assert deps.now() == deps.now()
    assert [deps.token(4), deps.token(4), deps.token(16)] == ["0001", "0002", "0" * 15 + "3"]
    assert make_deps().token(4) == "0001"
    assert make_deps(os_name="nt").os_name == "nt"


# --------------------------------------------------------------------------- #
# run, group_kwargs, stop_group
# --------------------------------------------------------------------------- #


def here(argv, tmp_path, **more):
    return krun_env.run(argv, **{"cwd": tmp_path, "env": dict(os.environ), "timeout": 30, **more})


def test_run_returns_output_exit_and_argv(tmp_path):
    code = "import sys; sys.stdout.write(sys.stdin.read()); sys.stderr.write('e'); sys.exit(3)"
    done = here([sys.executable, "-c", code], tmp_path, stdin="in\u00e9")
    assert (done.exit, done.out, done.err, done.timed_out) == (3, "in\u00e9", "e", False)
    assert done.argv == (sys.executable, "-c", code)


def test_run_closes_standard_input_and_keeps_odd_bytes(tmp_path):
    done = here([sys.executable, "-c", "import sys; print(repr(sys.stdin.read())); sys.stdout.flush(); sys.stdout.buffer.write(b'\\xff')"], tmp_path)
    assert done.out.startswith("''")
    assert done.out.encode("utf-8", "surrogateescape").endswith(b"\xff")
    again = here([sys.executable, "-c", "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"], tmp_path, stdin="\udcff")
    assert again.out == "\udcff"


def test_run_uses_no_shell_and_only_the_given_environment(tmp_path):
    env = {"ONLY": "this", **({"SYSTEMROOT": os.environ["SYSTEMROOT"]} if os.name == "nt" else {})}
    done = here([sys.executable, "-c", "import os,sys; print(sys.argv[1], os.environ.get('ONLY'), os.environ.get('HOME'))", "$ONLY; x"], tmp_path, env=env)
    assert done.out.split("\n")[0].rstrip() == "$ONLY; x this None"


def test_run_names_a_program_that_cannot_start(tmp_path):
    with refused("cannot-start") as caught:
        here([str(tmp_path / "nothing")], tmp_path)
    assert caught.value.items == (str(tmp_path / "nothing"),)
    with refused("cannot-start"):
        here([sys.executable, "a\0b"], tmp_path)


def gone(pid: int) -> bool:
    for _ in range(200):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.02)
    return False


@posix_only
def test_timeout_stops_a_real_grandchild(tmp_path):
    script = f"sleep 60 & echo $! > '{tmp_path}/pid'; echo started; wait"
    began = time.monotonic()
    done = here(["/bin/sh", "-c", script], tmp_path, timeout=1)
    assert done.timed_out and done.exit != 0 and done.out == "started\n"
    assert time.monotonic() - began < 20
    assert gone(int((tmp_path / "pid").read_text()))


@posix_only
def test_a_program_left_behind_does_not_turn_a_finished_command_into_a_timeout(tmp_path, monkeypatch):
    """It holds the output open. The command itself has ended, so its own exit code counts, and what it left is stopped."""
    monkeypatch.setattr(krun_env, "STOP_WAIT", 0.5)
    began = time.monotonic()
    done = here(["/bin/sh", "-c", f"sleep 60 & echo $! > '{tmp_path}/pid'; echo done; exit 3"], tmp_path, timeout=30)
    assert (done.exit, done.out, done.timed_out) == (3, "done\n", False)
    assert time.monotonic() - began < 15 and gone(int((tmp_path / "pid").read_text()))


@posix_only
def test_timeout_is_never_a_success_and_a_deaf_program_is_killed(tmp_path, monkeypatch):
    monkeypatch.setattr(krun_env, "STOP_WAIT", 0.5)
    done = here(["/bin/sh", "-c", "trap 'exit 0' TERM; while :; do sleep 0.05; done"], tmp_path, timeout=0.5)
    assert done.timed_out and done.exit == krun_env.TIMEOUT_EXIT
    deaf = here(["/bin/sh", "-c", f"trap '' TERM; echo $$ > '{tmp_path}/pid'; while :; do sleep 0.05; done"], tmp_path, timeout=0.5)
    assert deaf.timed_out and deaf.exit == -signal.SIGKILL
    assert gone(int((tmp_path / "pid").read_text()))


@posix_only
def test_timeout_returns_although_a_program_that_left_the_group_holds_the_pipes(tmp_path, monkeypatch):
    monkeypatch.setattr(krun_env, "STOP_WAIT", 0.5)
    code = (
        "import subprocess,sys,time;"
        f"p=subprocess.Popen(['sleep','20'],start_new_session=True);open(r'{tmp_path}/pid','w').write(str(p.pid));"
        "print('first',flush=True);time.sleep(20)"
    )
    done = here([sys.executable, "-c", code], tmp_path, timeout=2)
    os.kill(int((tmp_path / "pid").read_text()), signal.SIGKILL)
    assert done.timed_out and done.out == "first\n"


@posix_only
def test_an_interrupted_wait_stops_the_group(tmp_path, monkeypatch):
    seen = []

    def interrupted(self, *args, **kwargs):
        seen.append(self)
        raise KeyboardInterrupt

    monkeypatch.setattr(subprocess.Popen, "communicate", interrupted)
    with pytest.raises(KeyboardInterrupt):
        here(["sleep", "60"], tmp_path)
    assert seen[0].poll() is not None


@posix_only
def test_stop_group_works_after_the_first_process_ended(tmp_path):
    proc = subprocess.Popen(["/bin/sh", "-c", f"sleep 60 & echo $! > '{tmp_path}/pid'"], **krun_env.group_kwargs("posix"))
    proc.wait()
    krun_env.stop_group(proc, "posix")
    assert gone(int((tmp_path / "pid").read_text()))
    krun_env.stop_group(proc, "posix")  # an empty group is not an error


def test_a3_18_group_arguments_and_windows_stop_command(monkeypatch):
    assert krun_env.group_kwargs("posix") == {"start_new_session": True}
    assert krun_env.group_kwargs("nt") == {"creationflags": 0x200}
    calls = []

    class Proc:
        pid = 77
        killed = False

        def kill(self):
            self.killed = True

    monkeypatch.setattr(krun_env.subprocess, "run", lambda argv, **more: calls.append((argv, more)))
    proc = Proc()
    krun_env.stop_group(proc, "nt")
    (argv, more), = calls
    assert argv[0].lower().endswith(r"\system32\taskkill.exe") and argv[0][1:3] == ":\\"
    assert argv[1:] == ["/T", "/F", "/PID", "77"]
    assert more["timeout"] > 0 and "shell" not in more and not proc.killed

    def fails(argv, **more):
        raise OSError("no taskkill")

    monkeypatch.setattr(krun_env.subprocess, "run", fails)
    krun_env.stop_group(proc, "nt")
    assert proc.killed


# --------------------------------------------------------------------------- #
# contained
# --------------------------------------------------------------------------- #


def test_contained_accepts_plain_names_also_of_missing_files(tmp_path):
    assert krun_env.contained(tmp_path, "a/b.txt") == tmp_path / "a" / "b.txt"
    assert krun_env.contained(tmp_path, ".") == tmp_path
    (tmp_path / "file").write_text("x")
    assert krun_env.contained(tmp_path, "file/below") == tmp_path / "file" / "below"


@pytest.mark.parametrize("rel", ["", "/etc/passwd", "..", "a/../../b", "a/..", "a\0b"])
def test_contained_refuses_absolute_and_upward_names(tmp_path, rel):
    with refused("bad-path"):
        krun_env.contained(tmp_path, rel)


@pytest.mark.parametrize("rel", ["C:\\x", "C:x", "\\x", "a\\..\\b", "\\\\host\\share\\x", "a:stream", "a.", "b /c"])
def test_windows_names_are_refused(rel):
    with refused("bad-path"):
        krun_env._parts(rel, "nt")
    assert krun_env._parts("a\\b/c.txt", "nt") == ("a", "b", "c.txt")


@posix_only
def test_contained_refuses_a_link_that_leaves_the_root(tmp_path):
    root, outside = tmp_path / "root", tmp_path / "outside"
    (root / "real").mkdir(parents=True)
    outside.mkdir()
    (outside / "back").symlink_to(root / "real")
    (root / "inner").symlink_to("real")
    (root / "out").symlink_to(outside)
    (root / "dangling").symlink_to(tmp_path / "nothing")
    (root / "real" / "deep").symlink_to(outside / "x")
    (root / "neighbour").symlink_to(tmp_path / "root-2")
    assert krun_env.contained(root, "inner/new") == root / "inner" / "new"
    for rel in ("out", "out/x", "out/back/x", "dangling", "inner/deep", "real/deep", "neighbour/x"):
        with refused("link-leads-out"):
            krun_env.contained(root, rel)


@posix_only
def test_contained_accepts_a_recorded_package_link_only_to_its_recorded_target(tmp_path):
    root, package = tmp_path / "root", tmp_path / "store" / "left-pad"
    (root / "node_modules").mkdir(parents=True)
    package.mkdir(parents=True)
    link = root / "node_modules" / "left-pad"
    link.symlink_to(package)
    links = {"node_modules/left-pad": str(package)}
    assert krun_env.contained(root, "node_modules/left-pad/index.js", links) == link / "index.js"
    assert krun_env.contained(root, "node_modules/left-pad", links.items()) == link
    with refused("link-leads-out"):
        krun_env.contained(root, "node_modules/left-pad/index.js")
    (package / "away").symlink_to(tmp_path)
    with refused("link-leads-out"):
        krun_env.contained(root, "node_modules/left-pad/away/x", links)
    link.unlink()
    link.symlink_to(tmp_path)
    with refused("link-changed"):
        krun_env.contained(root, "node_modules/left-pad/index.js", links)


def test_lies_in_compares_whole_names_and_identity(tmp_path):
    project = tmp_path / "Project"
    (project / "bin").mkdir(parents=True)
    (tmp_path / "Project-2").mkdir()
    assert krun_env.lies_in(project, [project]) and krun_env.lies_in(project / "bin" / "new", [project])
    assert not krun_env.lies_in(tmp_path / "Project-2", [project])
    assert not krun_env.lies_in(tmp_path, [project])
    assert krun_env.lies_in(tmp_path / "later" / "x", [tmp_path / "later"])
    other_spelling = tmp_path / "PROJECT"
    if other_spelling.exists():
        assert krun_env.lies_in(other_spelling / "bin", [project])


# --------------------------------------------------------------------------- #
# read_in, write_in, remove_in
# --------------------------------------------------------------------------- #


@pytest.fixture
def root(tmp_path: Path) -> Path:
    root = Path(os.path.realpath(tmp_path)) / "root"
    root.mkdir()
    return root


def test_file_access_reads_writes_and_removes(access, root):
    krun_env.write_in(root, ".kata/deep/note.txt", b"one\r\n")
    assert krun_env.read_in(root, ".kata/deep/note.txt") == b"one\r\n"
    krun_env.write_in(root, ".kata/deep/note.txt", b"two")
    assert krun_env.read_in(root, ".kata/deep/note.txt") == b"two"
    assert os.listdir(root / ".kata" / "deep") == ["note.txt"]
    with refused("folder-not-empty"):
        krun_env.remove_in(root, ".kata/deep")
    krun_env.remove_in(root, ".kata/deep/note.txt")
    krun_env.remove_in(root, ".kata/deep")
    assert os.listdir(root / ".kata") == []


def test_file_access_says_when_a_file_is_missing(access, root):
    for call in (krun_env.read_in, krun_env.remove_in):
        for rel in ("none", "none/below"):
            with pytest.raises(FileNotFoundError):
                call(root, rel)
    assert os.listdir(root) == []
    with pytest.raises(FileNotFoundError):
        krun_env.write_in(root / "no-root", "x", b"")


def test_file_access_refuses_bad_names_and_kinds(access, root):
    (root / "folder").mkdir()
    (root / "file").write_bytes(b"x")
    for rel in (".", "..", "../x", "/x", ""):
        for call in (krun_env.read_in, krun_env.remove_in, lambda where, name: krun_env.write_in(where, name, b"")):
            with refused("bad-path"):
                call(root, rel)
    with refused("not-a-file"):
        krun_env.read_in(root, "folder")
    with refused("not-a-file"):
        krun_env.write_in(root, "folder", b"")
    with refused("not-a-folder"):
        krun_env.write_in(root, "file/below", b"")


def test_new_file_never_replaces_anything(access, root):
    krun_env.write_in(root, "message", b"mine", new=True)
    with refused("file-exists"):
        krun_env.write_in(root, "message", b"other", new=True)
    assert (root / "message").read_bytes() == b"mine"


@posix_only
def test_b_b8_a_linked_folder_is_refused_and_its_target_untouched(access, root, tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    (target / "note").write_bytes(b"keep")
    (root / ".kata").symlink_to(target)
    for call in (
        lambda: krun_env.read_in(root, ".kata/note"),
        lambda: krun_env.write_in(root, ".kata/note", b"x"),
        lambda: krun_env.write_in(root, ".kata/new", b"x", new=True),
        lambda: krun_env.write_in(root, ".kata/sub/new", b"x"),
        lambda: krun_env.remove_in(root, ".kata/note"),
    ):
        with refused("link-in-path"):
            call()
    assert os.listdir(target) == ["note"] and (target / "note").read_bytes() == b"keep"


@posix_only
def test_b_b8_a_link_above_the_worktree_is_refused_too(access, root, tmp_path):
    target = tmp_path / "target"
    (target / "worktrees" / "T1").mkdir(parents=True)
    (root / ".kata").symlink_to(target)
    with refused("link-in-path"):
        krun_env.write_in(root / ".kata" / "worktrees" / "T1", "RESULT.json", b"x")
    assert os.listdir(target / "worktrees" / "T1") == []


@posix_only
def test_b_b8_a_linked_file_is_refused_and_removal_takes_only_the_link(access, root, tmp_path):
    target = tmp_path / "target"
    target.write_bytes(b"keep")
    (root / "file").symlink_to(target)
    (root / "dangling").symlink_to(tmp_path / "nothing")
    for name in ("file", "dangling"):
        with refused("link-in-path"):
            krun_env.read_in(root, name)
        with refused("link-in-path"):
            krun_env.write_in(root, name, b"x")
        with refused("file-exists"):
            krun_env.write_in(root, name, b"x", new=True)
        krun_env.remove_in(root, name)
    assert os.listdir(root) == [] and target.read_bytes() == b"keep" and not (tmp_path / "nothing").exists()


@posix_only
def test_b_b8_a_link_swapped_in_after_the_look_is_not_followed(root, tmp_path, monkeypatch):
    target = tmp_path / "target"
    target.mkdir()
    (target / "note").write_bytes(b"secret")
    (root / "folder").mkdir()
    (root / "file").write_bytes(b"x")
    real = krun_env._refuse_level

    def swap(info, shown):
        real(info, shown)
        if shown.endswith("/folder"):
            (root / "folder").rename(root / "old")
            (root / "folder").symlink_to(target)

    monkeypatch.setattr(krun_env, "_refuse_level", swap)
    with refused("link-in-path"):
        krun_env.read_in(root, "folder/note")

    def swap_file(place, at, shown):
        (root / "file").unlink()
        (root / "file").symlink_to(target / "note")
        return True

    monkeypatch.setattr(krun_env, "_look", swap_file)
    with refused("link-in-path"):
        krun_env.read_in(root, "file")


@posix_only
def test_writing_leaves_another_name_of_the_same_file_alone(access, root, tmp_path):
    outside = tmp_path / "outside"
    outside.write_bytes(b"keep")
    outside.chmod(0o750)
    os.link(outside, root / "file")
    krun_env.write_in(root, "file", b"new")
    assert outside.read_bytes() == b"keep" and (root / "file").read_bytes() == b"new"
    assert stat.S_IMODE((root / "file").stat().st_mode) == 0o750


@posix_only
def test_reading_a_pipe_is_refused_and_does_not_wait(access, root):
    os.mkfifo(root / "pipe")
    with refused("not-a-file"):
        krun_env.read_in(root, "pipe")


def test_a_failed_write_leaves_the_old_file_and_nothing_else(access, root):
    (root / "file").write_bytes(b"old")
    for new, name in ((False, "file"), (True, "other")):
        with pytest.raises(TypeError):
            krun_env.write_in(root, name, "text", new=new)
    assert os.listdir(root) == ["file"] and (root / "file").read_bytes() == b"old"


def test_a_reparse_point_counts_as_a_link():
    class Info:
        st_mode = stat.S_IFDIR | 0o755
        st_file_attributes = 0x400

    assert krun_env._is_link(Info())
    Info.st_file_attributes = 0x10
    assert not krun_env._is_link(Info())


# --------------------------------------------------------------------------- #
# is_rebuildable (L20)
# --------------------------------------------------------------------------- #


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    for name in ("node_modules/a", "web/node_modules", "src/__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache",
                 "env/lib", "dist/js", "web/build", "coverage", ".next", ".turbo", "src/plain"):
        (tmp_path / name).mkdir(parents=True)
    (tmp_path / "env" / "pyvenv.cfg").write_text("")
    for name in (".env", "src/a.log", "web/dist", "dist/js/x.js"):
        (tmp_path / name).write_text("")
    return tmp_path


def test_l20_listed_folders_are_rebuildable_at_any_depth(tree):
    for rel in ("node_modules", "node_modules/a/index.js", "web/node_modules/", "src/__pycache__/x.pyc",
                ".pytest_cache/v", ".ruff_cache", ".mypy_cache", "env", "env/lib/x.py"):
        assert krun_env.is_rebuildable(rel, tree, ignored=()), rel
    for rel in (".env", "src/a.log", "src/plain", ".turbo", "node_modules_2", "missing"):
        assert not krun_env.is_rebuildable(rel, tree, ignored=[rel]), rel
    assert krun_env.REBUILDABLE_DIRS == ("node_modules", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache")


def test_l20_output_folders_need_git_and_in_an_owned_set_the_plan(tree):
    for rel, folder in (("dist/js/x.js", "dist/"), ("web/build", "web/build"), ("coverage", "coverage/"), (".next", ".next")):
        assert krun_env.is_rebuildable(rel, tree, ignored=[folder])
        assert not krun_env.is_rebuildable(rel, tree, ignored=[])
        assert not krun_env.is_rebuildable(rel, tree, ignored=[folder], declared=[])
        assert krun_env.is_rebuildable(rel, tree, ignored=[folder], declared=[folder])
    assert not krun_env.is_rebuildable("dist/js/x.js", tree, ignored=["dist/js/x.js"])  # the folder is not ignored
    assert krun_env.is_rebuildable("web/build", tree, ignored=["web/"], declared=["web/"])
    assert not krun_env.is_rebuildable("web/dist", tree, ignored=["web/dist"])  # a file, not a folder


def test_l20_extra_names_come_from_the_caller(tree):
    assert krun_env.is_rebuildable(".turbo/x", tree, ignored=[], extra=[".turbo"])
    for wrong in ({"ignored": "dist"}, {"ignored": (), "extra": "dist"}, {"ignored": (), "declared": "dist"}):
        with pytest.raises(TypeError):
            krun_env.is_rebuildable("dist", tree, **wrong)


@posix_only
def test_l20_a_link_is_not_a_rebuildable_folder(tree):
    (tree / "src" / "node_modules").symlink_to(tree / "src" / "plain")
    assert not krun_env.is_rebuildable("src/node_modules", tree, ignored=["src/node_modules"])
    assert not krun_env.is_rebuildable("src/node_modules/x", tree, ignored=["src/node_modules"])


# --------------------------------------------------------------------------- #
# The project's folders and the outside folder (L28)
# --------------------------------------------------------------------------- #


def test_common_dir_of_main_worktree_and_wrong_folders(repo, tmp_path):
    plain_git(repo, "worktree", "add", "-q", "-b", "t1", str(repo.parent / "wt"))
    assert krun_env.common_dir(repo) == repo / ".git"
    assert krun_env.common_dir(repo.parent / "wt") == repo / ".git"
    (repo / "sub").mkdir()
    (tmp_path / "bad").mkdir()
    (tmp_path / "bad" / ".git").write_text("nonsense")
    for wrong in (repo / "sub", tmp_path / "bad", tmp_path / "missing"):
        with refused("not-a-repository"):
            krun_env.common_dir(wrong)
    (tmp_path / "bad" / ".git").write_text(f"gitdir: {repo}")
    with refused("not-a-repository"):
        krun_env.common_dir(tmp_path / "bad")


def test_project_folders_come_from_git_and_the_record(repo):
    worktree = repo.parent / "wt"
    plain_git(repo, "worktree", "add", "-q", "-b", "t1", str(worktree))
    record = record_of(repo, integration={"path": "/r/integration"}, tasks={"T1": {"attempts": [{"path": "/r/T1"}]}, "T2": {}})
    folders = krun_env.project_folders(repo, record)
    assert set(folders) == {repo, repo / ".git", worktree, Path("/r/integration"), Path("/r/T1")}
    assert repo in krun_env.project_folders(worktree)


def test_outside_folder_has_the_agreed_place(repo, tmp_path):
    deps = make_deps(install_root=tmp_path / "install")
    key = hashlib.sha256(str(repo / ".git").encode()).hexdigest()[:16]
    for kind in ("packages", "checks"):
        folder = krun_env.outside_folder(repo, "20260102-x-0001", kind, deps)
        assert folder == Path(os.path.realpath(tmp_path)) / "install" / kind / key / "20260102-x-0001"
        assert not folder.exists()
    with pytest.raises(ValueError):
        krun_env.outside_folder(repo, "20260102-x-0001", "other", deps)
    for run_id in ("../../x", "ab", "A-b-c", "a/b", ""):
        with refused("bad-run-id"):
            krun_env.outside_folder(repo, run_id, "checks", deps)


def test_r_n1_outside_folder_refuses_places_where_a_worker_can_write(repo, tmp_path):
    worktree = repo.parent / "wt"
    plain_git(repo, "worktree", "add", "-q", "-b", "t1", str(worktree))
    for place in (repo, repo / "install", repo / ".git" / "x", worktree / "install"):
        with refused("install-root-exposed") as caught:
            krun_env.outside_folder(repo, "run-1", "checks", make_deps(install_root=place))
        assert "--install-root" in caught.value.message
    with refused("install-root-exposed"):
        krun_env.outside_folder(repo, "run-1", "checks", make_deps(install_root=tmp_path / "install", temp_dirs=(tmp_path,)))


@posix_only
def test_r_n1_outside_folder_resolves_links(repo, tmp_path):
    (tmp_path / "install").mkdir()
    (tmp_path / "install" / "checks").symlink_to(repo)
    deps = make_deps(install_root=tmp_path / "install")
    with refused("install-root-exposed"):
        krun_env.outside_folder(repo, "run-1", "checks", deps)
    assert krun_env.outside_folder(repo, "run-1", "packages", deps)
    (tmp_path / "short").symlink_to(tmp_path / "install")  # a harmless link: the answer names the real place
    folder = krun_env.outside_folder(repo, "run-1", "packages", make_deps(install_root=tmp_path / "short"))
    assert folder == krun_env.outside_folder(repo, "run-1", "packages", deps) == Path(os.path.realpath(folder))


def test_r_n1_outside_folder_accepts_a_home_that_is_itself_a_repository(tmp_path):
    home = make_repo(tmp_path, "home")
    project = make_repo(home / "Dev", "project")
    folder = krun_env.outside_folder(project, "run-1", "packages", make_deps(install_root=home / ".kata-install"))
    assert folder.is_relative_to(home / ".kata-install")


# --------------------------------------------------------------------------- #
# Finding programs (L31)
# --------------------------------------------------------------------------- #


@posix_only
def test_l31_program_path_drops_relative_and_project_entries(repo, tmp_path):
    outside, extra, worktree = tmp_path / "outside", tmp_path / "extra", repo.parent / "wt"
    plain_git(repo, "worktree", "add", "-q", "-b", "t1", str(worktree))
    for folder in (outside, extra, repo / "bin", repo / ".kata" / "bin", worktree / "bin"):
        folder.mkdir(parents=True)
    (tmp_path / "link").symlink_to(repo / "bin")
    inherited = ["", ".", "bin", "~/bin", str(repo / "bin"), str(repo / ".kata" / "bin"), str(worktree / "bin"),
                 str(tmp_path / "link"), str(outside), f"{outside}/../main/bin", str(outside)]
    record = record_of(repo, programDirs=[str(extra), str(repo / "bin"), "rel"])
    path = krun_env.program_path(record, environ={"PATH": ":".join(inherited)})
    assert path == f"{extra}:{outside}"
    with refused("no-program-path"):
        krun_env.program_path(record_of(repo), environ={"PATH": f".:{repo}/bin"})
    with refused("no-program-path"):
        krun_env.program_path(record_of(repo), environ={})


@posix_only
def test_l31_find_program_never_returns_a_project_program(repo, tmp_path):
    fake, real = program(repo / "bin", "git"), program(tmp_path / "real", "git")
    environ = {"PATH": f"{fake.parent}:{real.parent}"}
    assert krun_env.find_program("git", record_of(repo), environ=environ) == str(real)
    with refused("program-missing") as caught:
        krun_env.find_program("git", record_of(repo), environ={"PATH": f"{fake.parent}:{tmp_path}"})
    assert caught.value.items == ("git",)
    real.unlink()
    real.symlink_to(fake)  # an outside folder whose program leads into the project
    with refused("program-in-project"):
        krun_env.find_program("git", record_of(repo), environ=environ)


def test_am_91_a_folder_that_the_operator_named_comes_before_path(repo, tmp_path):
    name = "codex.exe" if os.name == "nt" else "codex"
    old, named = program(tmp_path / "old", name), program(tmp_path / "named", name)
    environ = {"PATH": str(old.parent), "PATHEXT": ".EXE"}
    assert os.path.samefile(krun_env.find_program("codex", record_of(repo), environ=environ), old)
    record = record_of(repo, programDirs=[str(named.parent)])
    assert os.path.samefile(krun_env.find_program("codex", record, environ=environ), named)


@posix_only
def test_l31_find_program_wants_a_runnable_file_and_a_plain_name(repo, tmp_path):
    (tmp_path / "a" / "tool").mkdir(parents=True)
    program(tmp_path / "b", "tool").chmod(0o644)
    third = program(tmp_path / "c", "tool")
    environ = {"PATH": ":".join(str(tmp_path / name) for name in "abc")}
    assert krun_env.find_program("tool", record_of(repo), environ=environ) == str(third)
    for name in ("", ".", "..", "a/tool", "a\\tool", "c:tool"):
        with pytest.raises(ValueError):
            krun_env.find_program(name, record_of(repo), environ=environ)


@posix_only
def test_l31_find_program_uses_the_windows_endings(repo, tmp_path):
    found = program(tmp_path / "a", "npm.CMD")
    environ = {"PATH": str(tmp_path / "a"), "PATHEXT": ".EXE;.CMD"}
    assert krun_env.find_program("npm", record_of(repo), environ=environ, os_name="nt") == str(found)
    assert krun_env.find_program("npm.CMD", record_of(repo), environ=environ, os_name="nt") == str(found)
    with refused("program-missing"):
        krun_env.find_program("npm", record_of(repo), environ=environ, os_name="posix")


# --------------------------------------------------------------------------- #
# Environments (L12, L23)
# --------------------------------------------------------------------------- #


@posix_only
def test_b_b1_a_planted_hook_does_not_run_inside_own_environment(repo, tmp_path):
    import kata_trail

    marker = tmp_path / "ran"
    program(repo / ".git" / "hooks", "reference-transaction", f"echo x >> '{marker}'")
    (repo / ".kata").mkdir()
    (repo / ".kata" / "board.md").write_text("board one")
    before = dict(os.environ)
    with krun_env.own_environment(repo):
        assert "committed" in kata_trail.snapshot_board(str(repo))
    assert not marker.exists()
    assert dict(os.environ) == before
    (repo / ".kata" / "board.md").write_text("board two")
    assert "committed" in kata_trail.snapshot_board(str(repo))
    assert marker.exists()  # outside, the same call does run it, so the check above means something


@posix_only
def test_own_environment_sets_path_and_options_and_restores_everything(repo, tmp_path):
    (tmp_path / "bin").mkdir()
    environ = {"PATH": f"{repo}:{tmp_path}/bin", "GIT_DIR": "/elsewhere", "GIT_CONFIG_COUNT": "9", "HOME": "/h"}
    before = dict(environ)
    record = {"main": {"path": "/ignored", "branch": "main"}, "programDirs": [str(tmp_path)]}
    with pytest.raises(RuntimeError), krun_env.own_environment(repo, record, environ=environ):
        assert environ["PATH"] == f"{tmp_path}:{tmp_path}/bin" and environ["HOME"] == "/h" and "GIT_DIR" not in environ
        numbers = range(int(environ["GIT_CONFIG_COUNT"]))
        options = {environ[f"GIT_CONFIG_KEY_{n}"]: environ[f"GIT_CONFIG_VALUE_{n}"] for n in numbers}
        assert options == {
            "core.hooksPath": str(repo / ".git" / "kata" / "empty-hooks"), "core.quotepath": "off", "color.ui": "false",
            "log.follow": "false", "log.showSignature": "false", "status.showUntrackedFiles": "all", "core.fsmonitor": "false",
            "core.longpaths": "true",
        }
        environ["ADDED"] = "x"
        del environ["HOME"]
        raise RuntimeError
    assert environ == before
    assert krun_env._changed == []


def test_own_environment_leaves_out_temporary_folders(repo, tmp_path):
    """AM-43: a worker in the sandbox can write there, and could plant a ``git``. A link to one counts too."""
    for name in ("bin", "temporary/bin"):
        (tmp_path / name).mkdir(parents=True)
    (tmp_path / "linked").symlink_to(tmp_path / "temporary" / "bin")
    environ = {"PATH": os.pathsep.join([f"{tmp_path}/temporary/bin", f"{tmp_path}/linked", f"{tmp_path}/bin"])}
    with krun_env.own_environment(repo, environ=environ, temp_dirs=(tmp_path / "temporary",)):
        assert environ["PATH"] == f"{tmp_path}/bin"
    environ = {"PATH": f"{tmp_path}/linked"}
    with refused("no-program-path"), krun_env.own_environment(repo, environ=environ, temp_dirs=(tmp_path / "temporary",)):
        pass
    assert environ == {"PATH": f"{tmp_path}/linked"}


def test_a_hook_folder_that_is_not_empty_is_refused(repo):
    hooks = repo / ".git" / "kata" / "empty-hooks"
    hooks.mkdir(parents=True)
    assert krun_env.safe_git_options(repo / ".git")
    (hooks / "pre-commit").write_text("")
    with refused("hooks-not-empty"), krun_env.own_environment(repo):
        pass


def test_r_n1_operator_environ_and_check_env_see_the_operators_environment(repo, monkeypatch):
    monkeypatch.setenv("PATH", os.pathsep.join([str(repo / "bin"), os.environ["PATH"]]))
    monkeypatch.setenv("GIT_DIR", "/elsewhere")
    monkeypatch.setenv("KEEP", "x")
    path = os.environ["PATH"]
    with krun_env.own_environment(repo):
        assert os.environ["PATH"] != path
        with krun_env.own_environment(repo):  # a hook enters it again
            for env in (krun_env.operator_environ(), krun_env.check_env(record_of(repo), repo, None),
                        krun_env.operator_environ(krun_env.DEFAULT_DEPS.environ)):
                assert env["PATH"] == path and env["KEEP"] == "x"
                assert not [name for name in env if name.startswith("GIT_")]
        assert os.environ["GIT_CONFIG_COUNT"]
    assert os.environ["GIT_DIR"] == "/elsewhere"
    assert krun_env.operator_environ({"GIT_X": "1", "PATH": "p"}) == {"PATH": "p"}


def environment_python(folder: Path) -> str:
    return str(folder / "Scripts" / "python.exe") if os.name == "nt" else str(folder / "bin" / "python")


def test_l23_check_env_sets_the_table_and_removes_the_rest(tmp_path):
    repo = make_repo(tmp_path, files={"tools/pyproject.toml": "", "tools/src/pkg/__init__.py": ""})
    (repo / "tools" / ".venv").mkdir()
    root = tmp_path / "wt"
    (root / "tools" / "src" / "pkg").mkdir(parents=True)
    (root / "tools" / "src" / "pkg" / "__init__.py").write_text("")
    (root / "tools" / "pyproject.toml").write_text("")
    dirty = {name: "bad" for name in (
        "GIT_DIR", "PYTEST_ADDOPTS", "UV_INDEX", "UV_CACHE_DIR", "VIRTUAL_ENV", "PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP")}
    env = krun_env.check_env(record_of(repo), root, {"kind": "pytest", "cwd": "tools"}, environ={"PATH": "/p", "LANG": "C", **dirty})
    plugin = Path(krun_env.__file__).resolve().parent / "pytest_plugin"
    assert env == {
        "PATH": "/p", "LANG": "C",
        "UV_CACHE_DIR": str(root / ".kata" / "uv-cache"), "UV_NO_SYNC": "1", "UV_OFFLINE": "1",
        "UV_PROJECT_ENVIRONMENT": str(repo / "tools" / ".venv"),
        "PYTHONPATH": os.pathsep.join([str(root / "tools" / "src"), str(root / "tools"), str(plugin)]),
        "PYTHONDONTWRITEBYTECODE": "1",
        "KATA_CHECK_PYTHON": environment_python(repo / "tools" / ".venv"),
        "KATA_COPY_ROOT": str(root / ".kata" / "copies"),
        "KATA_PACKAGE_SOURCE": str(repo),
    }
    other = krun_env.check_env(record_of(repo), root, {"kind": "other", "cwd": "tools"}, environ={})
    assert str(plugin) not in other["PYTHONPATH"]


def test_a_b10_check_env_uses_the_approved_environment(tmp_path):
    repo = make_repo(tmp_path, files={"pyproject.toml": ""})
    record = record_of(repo, packages={"python": str(tmp_path / "approved"), "set": str(tmp_path / "set")})
    env = krun_env.check_env(record, repo, None, environ={})
    assert env["UV_PROJECT_ENVIRONMENT"] == str(tmp_path / "approved")
    assert env["KATA_CHECK_PYTHON"] == environment_python(tmp_path / "approved")
    assert env["KATA_PACKAGE_SOURCE"] == str(tmp_path / "set")
    env = krun_env.check_env(record_of(repo, packages={"python": None, "set": None}), repo, None, environ={})
    assert env["UV_PROJECT_ENVIRONMENT"] == str(repo / ".venv")


def test_check_env_finds_the_environment_that_the_runner_folder_uses(tmp_path):
    repo = make_repo(tmp_path, files={"pyproject.toml": "", "member/pyproject.toml": "", "member/tests/x": ""})
    name = "UV_PROJECT_ENVIRONMENT"
    runner = {"kind": "pytest", "cwd": "member/tests"}
    assert krun_env.check_env(record_of(repo), repo, runner, environ={})[name] == str(repo / "member" / ".venv")
    (repo / ".venv").mkdir()  # a workspace keeps one environment, beside the root's file
    assert krun_env.check_env(record_of(repo), repo, runner, environ={})[name] == str(repo / ".venv")
    (repo / "member" / ".venv").mkdir()
    assert krun_env.check_env(record_of(repo), repo, runner, environ={})[name] == str(repo / "member" / ".venv")


def test_l23_the_programs_of_the_environment_come_first_on_the_path(tmp_path):
    """``python -m pytest`` must work in a session that has not activated the environment, such as one in the Codex app."""
    repo = make_repo(tmp_path / "main", files={"pyproject.toml": "[project]\n"})
    folder = ("Scripts" if os.name == "nt" else "bin")

    def path(**packages) -> str:
        return krun_env.check_env(record_of(repo, packages=packages or None), repo, {"kind": "pytest", "cwd": "."}, environ={"PATH": "/p"})["PATH"]

    assert path() == "/p"  # no environment yet
    (repo / ".venv" / folder).mkdir(parents=True)
    assert path() == "/p"  # one without a Python is none
    Path(environment_python(repo / ".venv")).touch()
    assert path() == os.pathsep.join([str(repo / ".venv" / folder), "/p"])
    approved = tmp_path / "set" / "env"
    (approved / folder).mkdir(parents=True)
    Path(environment_python(approved)).touch()
    assert path(python=str(approved), set=str(tmp_path / "set")) == os.pathsep.join([str(approved / folder), "/p"])


def test_check_env_without_python_names_no_environment(repo):
    env = krun_env.check_env(record_of(repo), repo, {"kind": "vitest", "cwd": "."}, environ={"PYTHONPATH": "x"})
    assert not {"UV_PROJECT_ENVIRONMENT", "KATA_CHECK_PYTHON", "PYTHONPATH"} & set(env)
    with refused("bad-path"):
        krun_env.check_env(record_of(repo), repo, {"cwd": "../x"}, environ={})


def test_l29_source_folders_skip_kata_caches_and_environments(tmp_path):
    for name in ("src/pkg/__init__.py", "backend/src/app/main.py", "pyproject.toml", "tools/pyproject.toml",
                 ".kata/copies/src/x/__init__.py", ".kata/uv-cache/a/pyproject.toml", "node_modules/m/pyproject.toml",
                 "env/pyvenv.cfg", "env/lib/pkg/__init__.py", "env/pyproject.toml", ".git/pyproject.toml"):
        place = tmp_path / name
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_text("")
    expected = [tmp_path / "backend" / "src", tmp_path / "src", tmp_path, tmp_path / "tools"]
    assert krun_env.source_folders(tmp_path) == [str(folder) for folder in expected]


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs a folder that this user cannot read")
def test_l20_a_folder_that_cannot_be_read_is_not_rebuildable_and_stops_nothing(tmp_path):
    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "src" / "pkg" / "__init__.py").touch()
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0)
    try:
        assert not krun_env.is_rebuildable("locked", tmp_path, ignored=())
        assert krun_env.source_folders(tmp_path) == [str(tmp_path / "src")]
    finally:
        locked.chmod(0o700)


def test_l29_a_namespace_inside_a_src_folder_is_no_source_folder(tmp_path):
    """``src/acme`` on the path would let ``acme.logging`` replace Python's own ``logging``."""
    for name in ("src/acme/logging/__init__.py", "src/acme/deep/json/__init__.py", "flat/app/__init__.py",
                 "src/plugin/pyproject.toml", "src/plugin/lib/one/__init__.py"):
        place = tmp_path / name
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_text("")
    expected = [tmp_path / "flat", tmp_path / "src", tmp_path / "src" / "plugin" / "lib", tmp_path / "src" / "plugin"]
    assert krun_env.source_folders(tmp_path) == [str(folder) for folder in expected]


# --------------------------------------------------------------------------- #
# wrap (L22) and the stand-in for Codex
# --------------------------------------------------------------------------- #


def test_l22_wrap_builds_the_exact_forms():
    assert krun_env.wrap(["npx", "x"], os_name="posix") == ["npx", "x"]
    assert krun_env.wrap("a && b", os_name="posix") == ["/bin/sh", "-c", "a && b"]
    assert krun_env.wrap("a && b", ".", os_name="posix") == ["/bin/sh", "-c", "a && b"]
    text = krun_env.wrap('"a b" && c', os_name="nt")
    assert text[0] == sys.executable and text[-1] == '"a b" && c'  # an argument of its own, which cmd.exe then gets unchanged
    assert krun_env.wrap(["x", "y z"], "web", os_name="posix") == ["/bin/sh", "-c", 'cd "$1" && shift && exec "$@"', "sh", "./web", "x", "y z"]
    windows = krun_env.wrap(["x", "a & b"], "web & del", os_name="nt")
    assert windows[0] == sys.executable and windows[-3:] == ["web & del", "x", "a & b"]


def test_am_93_the_windows_wrapper_runs_text_with_quotes_in_a_shell(tmp_path):
    (tmp_path / "web").mkdir()
    command = f'"{sys.executable}" -c "import os; print(os.path.basename(os.getcwd()))" && exit 3'
    done = here(krun_env.wrap(command, "web", os_name="nt"), tmp_path)
    assert (done.exit, done.out.split()) == (3, ["web"])


def test_am_100_the_windows_wrapper_finds_a_program_on_the_path_of_the_check(tmp_path):
    """Windows itself would look on the path of the program that starts it."""
    (tmp_path / "web").mkdir()
    name = "tool.cmd" if os.name == "nt" else "tool"
    program(tmp_path / "bin", name).write_text("@exit 4\n" if os.name == "nt" else "#!/bin/sh\nexit 4\n", encoding="utf-8")
    env = {**krun_env.operator_environ(), "PATH": str(tmp_path / "bin")}
    assert here(krun_env.wrap(["tool"], "web", os_name="nt"), tmp_path, env=env).exit == 4


def test_am_93_arguments_are_written_for_the_shell_of_the_system():
    assert krun_env.as_text(["tests/a b.py", "test_x[1]"], "nt") == '"tests/a b.py" test_x[1]'
    assert krun_env.as_text(["tests/a b.py", "test_x[1]"], "posix") == "'tests/a b.py' 'test_x[1]'"


def test_am_97_the_pipes_of_a_program_left_behind_are_not_closed_on_windows(monkeypatch):
    """There a thread is reading them, and closing would wait for it without end."""
    class Pipe:
        closed = 0

        def close(self):
            Pipe.closed += 1

    class Proc:
        stdin, stdout, stderr = None, Pipe(), Pipe()

        def communicate(self, timeout):
            raise subprocess.TimeoutExpired("x", timeout, b"out", None)

    assert krun_env._last_output(Proc(), "nt") == (b"out", b"") and Pipe.closed == 0
    assert krun_env._last_output(Proc(), "posix") == (b"out", b"") and Pipe.closed == 2


def test_l22_the_windows_wrapper_passes_data_and_exit_code(tmp_path):
    (tmp_path / "web").mkdir()
    code = "import os,sys; print(os.path.basename(os.getcwd()), sys.argv[1]); sys.exit(5)"
    done = here(krun_env.wrap([sys.executable, "-c", code, "a & b"], "web", os_name="nt"), tmp_path)
    assert (done.exit, done.out.strip()) == (5, "web a & b")


@posix_only
@pytest.mark.parametrize("folder", ["web", "a b", "$(touch bad)", "-P", "it's"])
def test_l22_the_folder_and_arguments_are_data(tmp_path, folder):
    (tmp_path / folder).mkdir()
    (tmp_path / "cdpath" / folder).mkdir(parents=True)
    env = {**os.environ, "CDPATH": str(tmp_path / "cdpath")}
    done = here(krun_env.wrap(["/bin/sh", "-c", 'pwd -P; echo "$1"', "sh", "$(touch bad); x"], folder), tmp_path, env=env)
    assert done.out == f"{os.path.realpath(tmp_path)}/{folder}\n$(touch bad); x\n"
    assert not list(tmp_path.rglob("bad"))
    assert here(krun_env.wrap(["true"], "missing"), tmp_path).exit != 0


@posix_only
def test_fake_codex_runs_the_command_and_answers_the_probe(tmp_path):
    folder = tmp_path / "with space"
    codex = str(fake_codex(folder, version="1.2"))
    (tmp_path / "wt").mkdir()
    done = here([codex, "sandbox", "-C", str(tmp_path / "wt"), "-P", ":workspace", "--", "/bin/sh", "-c", 'pwd -P; echo "$V"; exit 7'],
                tmp_path, env={**os.environ, "V": "v"})
    assert (done.exit, done.out) == (7, f"{os.path.realpath(tmp_path)}/wt\nv\n")
    strict = here([codex, "sandbox", "-P", ":workspace", "--", "/nothing", "--probe", "open"], tmp_path)
    assert strict.exit == 0 and json.loads(strict.out) == {**PROBE_PASS, "internet": None}
    fake_codex(folder, probe="weak", version="1.2")
    local = here([codex, "sandbox", "-P", "k1", "--", "/nothing", "--probe", "blocked"], tmp_path)
    assert json.loads(local.out) == PROBE_FAIL
    assert here([codex, "--version"], tmp_path).out == "codex-cli 1.2\n"
    assert here([codex, "exec", "hi"], tmp_path).exit != 0
    assert [call[:1] for call in codex_calls(folder)] == [["sandbox"]] * 3 + [["--version"], ["exec"]]
