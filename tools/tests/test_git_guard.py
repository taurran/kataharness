"""Tests for tools/git_guard.py and the Claude PreToolUse hook kata-git-guard.py (kata-gitops).

Pure-core tests pin each refusal rule; repo tests run against throwaway git repositories so branch
detection is exercised for real; hook tests run the hook as a subprocess.

Mutation proofs:
- dropping the ``branch in protected`` test in ``check_commit`` turns
  ``test_commit_on_feature_branch_allowed`` / ``test_commit_on_master_refused`` RED;
- dropping the ``force and not lease`` refusal turns ``test_plain_force_push_refused`` RED;
- treating ``--force-with-lease`` as plain force turns ``test_force_with_lease_on_feature_allowed`` RED.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]  # tools/
sys.path.insert(0, str(ROOT))

import git_guard  # noqa: E402

HOOK = ROOT.parent / "adapters" / "claude" / "hooks" / "kata-git-guard.py"
P = frozenset({"master", "main"})


# --------------------------------------------------------------------------- #
# Pure core
# --------------------------------------------------------------------------- #
def test_commit_on_master_refused() -> None:
    v = git_guard.check_commit("master", P)
    assert not v.allowed and "default branch 'master'" in v.reason


def test_commit_on_feature_branch_allowed() -> None:
    assert git_guard.check_commit("feat/x", P).allowed


def test_commit_detached_head_allowed() -> None:
    assert git_guard.check_commit(None, P).allowed


@pytest.mark.parametrize(
    "args",
    [
        ["origin", "master"],
        ["origin", "HEAD:master"],
        ["origin", "feat/x:refs/heads/main"],
        ["-u", "origin", "main"],
    ],
)
def test_push_to_default_refused(args: list[str]) -> None:
    assert not git_guard.check_push_args(args, "feat/x", P).allowed


def test_bare_push_on_master_refused() -> None:
    assert not git_guard.check_push_args(["origin"], "master", P).allowed
    assert not git_guard.check_push_args([], "master", P).allowed


def test_push_head_on_master_refused() -> None:
    assert not git_guard.check_push_args(["origin", "HEAD"], "master", P).allowed


def test_push_feature_allowed() -> None:
    assert git_guard.check_push_args(["-u", "origin", "feat/x"], "feat/x", P).allowed
    assert git_guard.check_push_args(["origin"], "feat/x", P).allowed


def test_plain_force_push_refused() -> None:
    for args in (["--force", "origin", "feat/x"], ["-f", "origin", "feat/x"], ["origin", "+feat/x"]):
        v = git_guard.check_push_args(args, "feat/x", P)
        assert not v.allowed and "force" in v.reason


def test_force_with_lease_on_feature_allowed() -> None:
    assert git_guard.check_push_args(["--force-with-lease", "origin", "feat/x"], "feat/x", P).allowed


def test_force_with_lease_on_default_refused() -> None:
    assert not git_guard.check_push_args(["--force-with-lease", "origin", "master"], "feat/x", P).allowed


def test_delete_default_refused() -> None:
    v = git_guard.check_push_args(["origin", "--delete", "master"], "feat/x", P)
    assert not v.allowed and "deleting" in v.reason
    assert not git_guard.check_push_args(["origin", ":main"], "feat/x", P).allowed


def test_delete_feature_allowed() -> None:
    assert git_guard.check_push_args(["origin", "--delete", "feat/old"], "feat/x", P).allowed


def test_mirror_refused() -> None:
    assert not git_guard.check_push_args(["--mirror", "origin"], "feat/x", P).allowed


def test_pre_push_lines() -> None:
    sha = "a" * 40
    zero = "0" * 40
    assert not git_guard.check_pre_push_lines([f"refs/heads/x {sha} refs/heads/master {zero}"], P).allowed
    assert not git_guard.check_pre_push_lines([f"(delete) {zero} refs/heads/main {sha}"], P).allowed
    assert git_guard.check_pre_push_lines([f"refs/heads/x {sha} refs/heads/x {zero}"], P).allowed


def test_git_invocation_parsing() -> None:
    assert git_guard._git_invocation(["git", "-C", "repo", "-c", "a=b", "push", "origin"]) == (
        "repo",
        ["origin"],
        "push",
    )
    assert git_guard._git_invocation(["ls"]) is None


# --------------------------------------------------------------------------- #
# Real repositories
# --------------------------------------------------------------------------- #
def _repo(tmp_path: Path, branch: str) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()

    def g(*a: str) -> None:
        subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True)

    g("init", "-q", "-b", "master")
    g("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "init")
    if branch != "master":
        g("switch", "-q", "-c", branch)
    return repo


def test_shell_commit_on_master_refused(tmp_path: Path) -> None:
    repo = _repo(tmp_path, "master")
    assert not git_guard.check_shell_command('git commit -m "x"', repo).allowed
    assert not git_guard.check_shell_command("git add a.txt && git commit -m x", repo).allowed
    assert not git_guard.check_shell_command("git merge feat/x", repo).allowed


def test_shell_commit_on_feature_allowed(tmp_path: Path) -> None:
    repo = _repo(tmp_path, "feat/x")
    assert git_guard.check_shell_command('git commit -m "x" && git push -u origin feat/x', repo).allowed


def test_shell_dash_c_and_cd_resolve_target_repo(tmp_path: Path) -> None:
    repo = _repo(tmp_path, "master")
    other = tmp_path / "elsewhere"
    other.mkdir()
    assert not git_guard.check_shell_command(f'git -C "{repo}" commit -m x', other).allowed
    assert not git_guard.check_shell_command(f'cd "{repo}" && git commit -m x', other).allowed


def test_shell_read_only_git_allowed(tmp_path: Path) -> None:
    repo = _repo(tmp_path, "master")
    for cmd in ("git status", "git log --oneline -3", "git pull --ff-only", "git switch -c feat/y", "echo git"):
        assert git_guard.check_shell_command(cmd, repo).allowed, cmd


@pytest.mark.parametrize(
    "cmd",
    [
        'bash -c "git commit -m x"',
        "sh -c 'git push origin master'",
        'pwsh -Command "git commit -m x"',
        "sudo git commit -m x",
        "env FOO=1 git commit -m x",
        "command git commit -m x",
        "echo x | xargs git commit -m",
        "& git commit -m x",
        "GIT commit -m x",
        "git status & git commit -m x",
        "if true; then git commit -m x; fi",
        "(git commit -m x)",
        "echo $(git commit -m x)",
        "git merge --no-ff feat/x",
        "git branch -f master HEAD~1",
        "git update-ref refs/heads/master HEAD",
        "git push --force --force-with-lease origin feat/x",
        "git push origin feat/x --force",
    ],
)
def test_shell_bypass_shapes_refused(tmp_path: Path, cmd: str) -> None:
    repo = _repo(tmp_path, "master")
    assert not git_guard.check_shell_command(cmd, repo).allowed, cmd


def test_switch_to_master_then_commit_refused(tmp_path: Path) -> None:
    repo = _repo(tmp_path, "feat/x")
    for cmd in (
        "git switch master && git commit -m x",
        "git checkout master; git commit -m x",
        "git checkout -B main && git commit -m x",
        'bash -c "git switch master && git commit -m x"',
    ):
        assert not git_guard.check_shell_command(cmd, repo).allowed, cmd


def test_switch_off_master_is_its_own_command(tmp_path: Path) -> None:
    """Conservative by design: on master, switch away in one command, commit in the next."""
    repo = _repo(tmp_path, "master")
    assert not git_guard.check_shell_command("git switch -c feat/y && git commit -m x", repo).allowed
    assert git_guard.check_shell_command("git switch -c feat/y", repo).allowed
    assert git_guard.check_shell_command("git checkout -- a.txt", repo).allowed


@pytest.mark.parametrize(
    ("branch", "cmd"),
    [
        ("master", "git push origin 2>&1"),
        ("master", "git push origin > /dev/null"),
        ("feat/x", "git push origin HEAD:heads/master"),
        ("master", "git push origin 'refs/heads/*:refs/heads/*'"),
        ("master", "git checkout src/a.txt && git commit -am x"),
        ("feat/x", "git checkout master 2>&1 && git commit -m x"),
        ("feat/x", "git checkout -q master > /dev/null; git commit -m x"),
        ("feat/x", "git checkout master -- && git commit -m x"),
        ("feat/x", "git checkout -t origin/master && git commit -m x"),
        ("master", "git switch nosuch; git commit -m x"),
        ("feat/x", "cd src && git switch master && cd .. && git commit -m x"),
        ("feat/x", "git switch master && git -C src commit -m x"),
        ("master", "git commit -m --continue"),
        ("master", "git merge -m --abort feat/y"),
        ("master", "git update-ref -m msg refs/heads/master HEAD~1"),
        ("master", "git update-ref HEAD HEAD~1"),
        ("feat/x", "echo x | git update-ref --stdin"),
        ("master", "bash -lc 'git commit -m x'"),
        ("master", "sh -ec 'git commit -m x'"),
        ("master", "git branch --move feat/y master"),
    ],
)
def test_recheck_bypasses_refused(tmp_path: Path, branch: str, cmd: str) -> None:
    repo = _repo(tmp_path, branch)
    (repo / "src").mkdir()
    assert not git_guard.check_shell_command(cmd, repo).allowed, cmd


@pytest.mark.parametrize(
    "cmd",
    [
        "git commit -m \"$(cat <<'EOF'\nRefuse git push origin master\n- git branch -f master is blocked\nEOF\n)\"",
        "git commit -F - <<'EOF'\nfeat: x\n\ngit push origin master is refused\nEOF",
        'git commit -m "fix; git push origin master"',
        'git log --format="%h (%d)"',
        "git push origin feat/x 2>&1",
        "git switch master && git pull --ff-only",
        "git checkout master -- file.txt && git commit -m x",
        "git commit -m x; if ($?) { git push -u origin feat/x }",
        "git push --force-with-lease origin feat/x",
    ],
)
def test_feature_branch_work_allowed(tmp_path: Path, cmd: str) -> None:
    repo = _repo(tmp_path, "feat/x")
    assert git_guard.check_shell_command(cmd, repo).allowed, cmd


@pytest.mark.parametrize(
    "cmd",
    [
        "git merge --abort",
        "git cherry-pick --continue",
        "git am --skip",
        "git log master",
        "git merge-base master HEAD",
        "git branch -d feat/old",
        "git branch feat/new",
        "git diff master...HEAD",
        "git status 2>&1",
    ],
)
def test_legitimate_on_master_allowed(tmp_path: Path, cmd: str) -> None:
    repo = _repo(tmp_path, "master")
    assert git_guard.check_shell_command(cmd, repo).allowed, cmd


def test_push_option_flag_not_taken_as_force() -> None:
    assert git_guard.check_push_args(["-o", "ci.skip", "origin", "feat/x"], "feat/x", P).allowed


def test_commit_outside_a_repo_allowed(tmp_path: Path) -> None:
    assert git_guard.check_shell_command("git commit -m x", tmp_path).allowed


def test_windows_and_powershell_cd(tmp_path: Path) -> None:
    repo = _repo(tmp_path, "master")
    other = tmp_path / "elsewhere"
    other.mkdir()
    win = str(repo)  # native separators (backslashes on Windows)
    for cmd in (
        f"cd {win}; git commit -m x",
        f'Set-Location "{win}"; git commit -m x',
        f"Push-Location -Path {win}; git commit -m x",
        f'& "git.exe" -C "{win}" commit -m x',
    ):
        assert not git_guard.check_shell_command(cmd, other).allowed, cmd


@pytest.mark.skipif(sys.platform != "win32", reason="Git-Bash drive paths are a Windows shape")
def test_git_bash_drive_path_mapping() -> None:
    assert git_guard._native_path("/c/Dev/repo") == "C:/Dev/repo"
    assert git_guard._native_path("/c") == "C:/"
    assert git_guard._native_path("relative/x") == "relative/x"


def test_cli_pre_commit(tmp_path: Path) -> None:
    repo = _repo(tmp_path, "master")
    proc = subprocess.run(
        [sys.executable, str(ROOT / "git_guard.py"), "pre-commit"], cwd=repo, capture_output=True, text=True
    )
    assert proc.returncode == 1 and "kata-gitops" in proc.stderr


# --------------------------------------------------------------------------- #
# Claude PreToolUse hook
# --------------------------------------------------------------------------- #
def _hook(event: dict) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(HOOK)], input=json.dumps(event), capture_output=True, text=True, timeout=30
    )


def test_hook_denies_commit_on_master(tmp_path: Path) -> None:
    repo = _repo(tmp_path, "master")
    proc = _hook({"tool_name": "Bash", "tool_input": {"command": "git commit -m x"}, "cwd": str(repo)})
    assert proc.returncode == 0
    out = json.loads(proc.stdout)["hookSpecificOutput"]
    assert out["permissionDecision"] == "deny" and "kata-gitops" in out["permissionDecisionReason"]


def test_hook_passes_feature_branch_and_other_tools(tmp_path: Path) -> None:
    repo = _repo(tmp_path, "feat/x")
    assert _hook({"tool_name": "Bash", "tool_input": {"command": "git commit -m x"}, "cwd": str(repo)}).stdout == ""
    assert _hook({"tool_name": "Read", "tool_input": {"file_path": "x"}, "cwd": str(repo)}).stdout == ""


def test_hook_fail_open_on_garbage() -> None:
    proc = subprocess.run([sys.executable, str(HOOK)], input="not json", capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0 and proc.stdout == "" and "internal error" in proc.stderr


def test_hook_decide_importable() -> None:
    spec = importlib.util.spec_from_file_location("kata_git_guard_hook", HOOK)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.decide({"tool_name": "Bash", "tool_input": {"command": "ls"}}) is None
