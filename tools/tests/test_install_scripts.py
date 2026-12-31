"""The one install command: always the newest version, for every host that is here (codex-host-parity DESIGN AM-116).

These run the real ``install.sh``, and on Windows the real ``install.ps1``, with real Git. GitHub is a folder, and the
engine and ``uv`` are small stand-ins that write down how they were called.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from krun_testkit import make_repo, plain_git

REPO_ROOT = Path(__file__).resolve().parents[2]
WINDOWS = os.name == "nt"
SCRIPT = REPO_ROOT / ("install.ps1" if WINDOWS else "install.sh")
URL = "https://github.com/taurran/kataharness.git"
ENGINE = """\
import json, os, sys
from pathlib import Path
# _hosts_here
if "--set-source" in sys.argv:  # the exported files of the commit
    source = Path(sys.argv[sys.argv.index("--set-source") + 1])
    assert (source / "tools" / "kata_install.py").is_file() and not list(source.glob(".kata.*"))
with open(os.environ["LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps([Path("VERSION").read_text(encoding="utf-8").strip(), *sys.argv[1:]]) + "\\n")
"""
UV = """\
import json, os, subprocess, sys
args = sys.argv[1:]
if args[0] == "sync":
    with open(os.environ["LOG"], "a", encoding="utf-8") as log:
        log.write(json.dumps(["uv", os.environ["UV_PYTHON"], *args]) + "\\n")
    sys.exit(int(os.environ.get("SYNC_EXIT", "0")))
sys.exit(subprocess.run([sys.executable, *args[2:]]).returncode)
"""


@pytest.fixture
def world(tmp_path) -> SimpleNamespace:
    """A user without Kata, GitHub with version 1, and ``run(*args)`` for the install command."""
    top = Path(os.path.realpath(tmp_path))
    user, programs, log = top / "a user", top / "programs", top / "log"
    user.mkdir()
    programs.mkdir()
    (programs / "uv.py").write_text(UV, encoding="utf-8")
    if WINDOWS:
        (programs / "uv.cmd").write_text(f'@"{sys.executable}" -I "{programs / "uv.py"}" %*\r\n', encoding="utf-8")
    else:
        (programs / "uv").write_text(f'#!/bin/sh\nexec "{sys.executable}" -I "{programs}/uv.py" "$@"\n', encoding="utf-8")
        (programs / "uv").chmod(0o755)
    github = make_repo(top, "github", files={"tools/kata_install.py": ENGINE, "tools/uv.lock": "", "VERSION": "1\n", ".gitignore": ".kata-*\n"})
    branch = plain_git(github, "branch", "--show-current")
    if branch != "master":
        plain_git(github, "branch", "-m", branch, "master")
    plain_git(github, "config", "uploadpack.allowAnySHA1InWant", "true")
    home = user / ".kata-home"
    env = {name: value for name, value in os.environ.items() if not name.startswith(("KATA_", "GIT_", "UV_"))}
    env |= {
        "HOME": str(user), "USERPROFILE": str(user), "LOG": str(log), "PATH": f"{programs}{os.pathsep}{os.environ['PATH']}",
        "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": f"url.{github.as_uri()}.insteadOf", "GIT_CONFIG_VALUE_0": URL,
    }

    def run(*args: str, piped: bool = False, script: str = "install", **more: str) -> subprocess.CompletedProcess:
        path = SCRIPT.with_stem(script)
        given = {"env": {**env, **more}, "cwd": top, "capture_output": True, "text": True, "encoding": "utf-8", "errors": "replace", "check": False}
        if WINDOWS:
            start = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass"]
            if piped:
                return subprocess.run([*start, "-Command", f"[IO.File]::ReadAllText('{SCRIPT}') | iex"], **given)
            return subprocess.run([*start, "-File", str(path), *args], **given)
        if piped:
            return subprocess.run(["/bin/sh", "-s", "--", *args], input=SCRIPT.read_text(encoding="utf-8"), **given)
        return subprocess.run(["/bin/sh", str(path), *args], **given)

    def publish(version: str) -> str:
        """A new version on master that came with a merge, as pull requests do."""
        plain_git(github, "switch", "-q", "-c", f"work-{version}")
        (github / "VERSION").write_text(f"{version}\n", encoding="utf-8")
        plain_git(github, "commit", "-qam", f"version {version}")
        plain_git(github, "switch", "-q", "master")
        plain_git(github, "merge", "-q", "--no-ff", "-m", f"merge {version}", f"work-{version}")
        return plain_git(github, "rev-parse", "HEAD")

    def calls() -> list[list[str]]:
        """What the engine was called with since the last look: the version and the arguments."""
        lines = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
        log.unlink(missing_ok=True)
        world.synced = [line for line in lines if line[0] == "uv"]
        return [line for line in lines if line[0] != "uv"]

    world = SimpleNamespace(top=top, user=user, home=home, github=github, run=run, publish=publish, calls=calls, synced=[],
                            head=lambda: plain_git(home, "rev-parse", "HEAD"))
    return world


def installed(world: SimpleNamespace, *args: str, **more: object) -> list[str]:
    """Install, and give what the engine was called with, without the commit and the exported files."""
    done = world.run(*args, **more)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "could not export" not in done.stdout + done.stderr
    (call,) = world.calls()
    for option in ("--set-source", "--git-sha"):
        if option in call:
            place = call.index(option)
            del call[place : place + 2]
    return call


def refused(world: SimpleNamespace, *says: str) -> None:
    """The install stops with these words, and nothing changed."""
    before = world.head() if (world.home / ".git").exists() else None
    done = world.run()
    told = re.sub(r"\s+", " ", done.stdout + done.stderr)  # PowerShell breaks long lines
    assert done.returncode != 0 and "Nothing was installed" in told and "KATA_SRC" in told, told
    for text in says:
        assert text in told
    assert world.calls() == [] and before == (world.head() if (world.home / ".git").exists() else None)


# --- the newest version ------------------------------------------------------


@pytest.mark.parametrize("piped", [False, True])
def test_one_command_installs_and_the_same_command_brings_the_newest_version(world, piped):
    assert installed(world, piped=piped) == ["1", "--platform", "all"]
    assert (world.home / ".git" / "shallow").exists()
    for version in ("2", "3"):
        newest = world.publish(version)
        assert installed(world, piped=piped) == [version, "--platform", "all"]
        assert world.head() == newest and plain_git(world.home, "branch", "--show-current") == "master"
        assert plain_git(world.home, "status", "--porcelain") == ""
    assert world.synced == [["uv", ">=3.12,<3.15", "sync", "--frozen", "--no-dev", "--inexact", "--quiet", "--project", world.synced[0][-1]]]
    assert Path(world.synced[0][-1]) == world.home / "tools"


def test_a_home_that_is_up_to_date_is_installed_again_even_with_changed_files(world):
    installed(world)
    (world.home / "VERSION").write_text("mine\n", encoding="utf-8")
    assert installed(world) == ["mine", "--platform", "all"]


def test_a_version_can_be_pinned_and_left_again(world):
    first = plain_git(world.github, "rev-parse", "HEAD")
    plain_git(world.github, "tag", "-a", "v1", "-m", "one")
    world.publish("2")
    assert installed(world, KATA_REF="v1")[0] == "1" and world.head() == first
    assert installed(world)[0] == "2"
    assert installed(world, KATA_REF="v1")[0] == "1" and world.head() == first
    assert installed(world, KATA_REF=first)[0] == "1"
    newest = world.publish("3")
    assert installed(world)[0] == "3" and world.head() == newest


def test_changed_files_are_neither_dropped_nor_installed_over(world):
    installed(world)
    world.publish("2")
    (world.home / "VERSION").write_text("mine\n", encoding="utf-8")
    refused(world, "changed by hand", "VERSION", f"{world.home}")
    assert (world.home / "VERSION").read_text(encoding="utf-8") == "mine\n"
    plain_git(world.home, "-c", "user.name=T", "-c", "user.email=t@example.invalid", "stash")  # as the message says
    assert installed(world)[0] == "2" and "+mine" in plain_git(world.home, "stash", "show", "-p")


@pytest.mark.parametrize("start", ["branch", "tag", "pinned and back"])
def test_an_own_commit_stops_the_install_and_stays(world, start):
    if start != "branch":
        plain_git(world.github, "tag", "v1")
        installed(world, KATA_REF="v1")
    if start != "tag":
        installed(world)
    (world.home / "own.txt").write_text("mine\n", encoding="utf-8")
    plain_git(world.home, "add", "-A")
    plain_git(world.home, "-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit", "-qm", "mine")
    own, newest = world.head(), world.publish("2")
    refused(world, "holds commits that master does not have", "switch -c my-kata")
    plain_git(world.home, "switch", "-q", "-c", "my-kata")  # as the message says
    assert installed(world)[0] == "2" and world.head() == newest and plain_git(world.home, "rev-parse", "my-kata") == own


def test_a_file_of_the_user_in_the_way_stays(world):
    installed(world)
    (world.github / "new.txt").write_text("Kata\n", encoding="utf-8")
    (world.github / ".kata-settings.json").write_text("Kata\n", encoding="utf-8")
    plain_git(world.github, "add", "-f", "new.txt", ".kata-settings.json")
    world.publish("2")
    for name in ("new.txt", ".kata-settings.json"):  # not known to Git, and ignored
        (world.home / name).write_text("mine\n", encoding="utf-8")
        refused(world, "could not be moved")
        assert (world.home / name).read_text(encoding="utf-8") == "mine\n"
        (world.home / name).unlink()
    assert installed(world)[0] == "2"


def test_the_updater_works_after_a_home_that_was_cloned_from_a_tag(world):
    plain_git(world.github, "tag", "v1")
    installed(world, KATA_REF="v1")
    installed(world)
    newest = world.publish("2")
    done = world.run(script="update")
    assert done.returncode == 0, done.stdout + done.stderr
    (call,) = world.calls()
    assert world.head() == newest and call[0] == "2" and call[call.index("--platform") + 1] == "all" and "--set-source" in call


def test_another_branch_of_the_home_keeps_its_commits(world):
    installed(world)
    plain_git(world.home, "switch", "-q", "-c", "own")
    newest = world.publish("2")
    before = plain_git(world.home, "rev-parse", "own")
    assert installed(world)[0] == "2" and world.head() == newest
    assert plain_git(world.home, "rev-parse", "own") == before


def test_a_folder_that_is_no_clone_is_not_installed_as_the_newest(world):
    installed(world)
    shutil.copytree(world.home, world.top / "copy", ignore=shutil.ignore_patterns(".git"))
    world.home.rename(world.top / "aside")
    (world.top / "copy").rename(world.home)
    refused(world, "is not a git clone with an origin", "Rename that folder")


def test_without_the_origin_nothing_is_installed(world):
    installed(world)
    world.github.rename(world.top / "gone")
    refused(world, "could not be fetched")


# --- what stays as it was ------------------------------------------------------


@pytest.mark.parametrize("args", [["--uninstall"], ["--dry-run"], ["--confirm", "--platform", "codex"], ["--install-hooks"]], ids=lambda args: args[0])
def test_a_call_that_installs_nothing_fetches_nothing(world, args):
    installed(world)
    world.publish("2")
    before = world.head()
    assert installed(world, *args) == ["1", *([] if "--platform" in args else ["--platform", "claude"]), *args]
    assert world.head() == before and world.synced == []


@pytest.mark.parametrize("name", ["KATA_HOME", "KATA_SRC"])
def test_a_folder_that_the_user_names_is_used_as_it_is(world, name):
    installed(world)
    world.publish("2")
    before = world.head()
    done = world.run(**{name: str(world.home)})
    assert done.returncode == 0 and world.calls()[0][0] == "1" and world.head() == before
    assert ("KATA_HOME is set" in done.stdout + done.stderr) == (name == "KATA_HOME")
    assert name != "KATA_SRC" or world.synced == []


@pytest.mark.parametrize("args", [["--json"], ["--host-dir", "x"], ["--target-dir", "x"]], ids=lambda args: args[0])
def test_options_for_one_host_mean_claude_code_as_before(world, args):
    assert installed(world, *args) == ["1", "--platform", "claude", *args]


@pytest.mark.parametrize("args", [["--platform", "codex"], ["--platform=codex"]], ids=lambda args: args[0])
def test_a_platform_that_is_given_is_kept(world, args):
    assert installed(world, *args) == ["1", *args]


def test_an_older_engine_gets_only_what_it_knows(world):
    installed(world)
    engine = world.github / "tools" / "kata_install.py"
    engine.write_text(ENGINE.replace("_hosts_here", "").replace("--set-source", "--other"), encoding="utf-8")
    plain_git(world.github, "commit", "-qam", "older")
    done = world.run()
    assert done.returncode == 0 and world.calls() == [["1", "--platform", "claude"]]


def test_with_json_only_the_engine_writes_to_stdout(world):
    for _ in ("new", "again"):
        done = world.run("--json")
        assert done.returncode == 0 and done.stdout == "" and "kata-install" in done.stderr and "could not export" not in done.stderr


def test_a_failed_uv_sync_is_said_and_the_engine_decides(world):
    done = world.run(SYNC_EXIT="3")
    assert done.returncode == 0 and "uv sync failed" in done.stdout + done.stderr and len(world.calls()) == 1


def test_the_python_that_is_asked_for_has_builds_of_every_locked_package():
    lock = (REPO_ROOT / "tools" / "uv.lock").read_text(encoding="utf-8")
    versions = {int(found) for found in re.findall(r"/tree_sitter-[^/]*-cp3(\d+)-cp3", lock)}
    assert versions == {12, 13, 14}, "change the range of UV_PYTHON in install.sh and install.ps1 too"
    for name in ("install.sh", "install.ps1"):
        assert ">=3.12,<3.15" in (REPO_ROOT / name).read_text(encoding="utf-8")


def test_the_shell_and_the_powershell_script_leave_the_same_calls_alone():
    for script in ("install", "update"):
        sh, ps1 = ((REPO_ROOT / f"{script}{end}").read_text(encoding="utf-8") for end in (".sh", ".ps1"))
        lists = re.findall(r"(--dry-run\|.*?)\) return 1", sh)
        assert len(lists) == 2 and lists[0] == lists[1]
        listed = re.findall(r"@\(('--dry-run'.*?)\) -contains", ps1)
        assert [re.findall(r"'([^']+)'", one) for one in listed] == [lists[0].split("|")] * 2
