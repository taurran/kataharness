"""Checks and hooks run with the sandbox setting of the session (codex-host-parity DESIGN L22, L31, A-B4, AM-104).

Everything here uses a recorded or fake ``codex``, except the ``codex_local`` tests at the end. Those run the real
``codex sandbox`` with a temporary ``CODEX_HOME``, no model and no account.
"""
from __future__ import annotations

import errno
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path

import krun_testkit as kit
import pytest

import krun_env
import krun_sandbox
import package_links
from krun_env import Completed, Refusal

posix_only = pytest.mark.skipif(os.name == "nt", reason="Windows unverified")

PASS = {"blocked": kit.PROBE_PASS, "open": {**kit.PROBE_PASS, "internet": None}}
USUAL = krun_sandbox.Setting()
SESSION = "0199aaaa-bbbb-7ccc-8ddd-eeeeffff0001"


DISK = {"path": {"type": "special", "value": {"kind": "root"}}, "access": "read"}


def rule(path: object, access: str, kind: str = "path") -> dict:
    return {"path": {"type": kind, "pattern" if kind == "glob_pattern" else "path": str(path)}, "access": access}


def session(run, policy: object, *rules: dict) -> None:
    """The operator's Codex session as Codex records it, with this ``sandbox_policy`` and these entries of its permission profile."""
    home = run.repo.parent / "codex-home"
    record = home / "sessions" / "2026" / "01" / "02" / f"rollout-2026-01-02T03-04-05-{SESSION}.jsonl"
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps({"type": "turn_context", "payload": {
        "cwd": str(run.repo), "sandbox_policy": policy, "permission_profile": {"file_system": {"entries": [DISK, *rules]}}}}) + "\n", encoding="utf-8")
    run.deps = replace(run.deps, environ={**run.deps.environ, "CODEX_HOME": str(home), "CODEX_THREAD_ID": SESSION})


def configured(run, **preflight) -> None:
    """The run's own copy of ``kata.config``."""
    kit.put_text(run.dir / "inputs" / "kata.config", json.dumps({"preflight": preflight}))


@dataclass
class StandIn:
    """What this module uses of ``krun_record.Run``, which another task builds."""

    repo: Path
    common: Path
    dir: Path
    record: dict
    deps: krun_env.Deps
    saved: list[dict] = field(default_factory=list)

    def save(self) -> None:
        self.saved.append(json.loads(json.dumps(self.record)))


class Runner:
    """Records every call and answers like ``codex``. ``reports`` holds what the probe says per profile."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.options: list[dict] = []
        self.version = "1.0"
        self.reports: dict[str, object] = dict(PASS)
        self.during = lambda argv: None
        self.started = Completed((), 0, "", "")

    def __call__(self, argv, **options) -> Completed:
        argv = tuple(argv)
        self.calls.append(argv)
        self.options.append(options)
        self.during(argv)
        if argv[1:] == ("--version",):
            return Completed(argv, 0, f"codex-cli {self.version}\n", "")
        if argv[-1] == "":  # whether a program starts with full access
            return self.started
        if "--probe" in argv:
            answer = self.reports[argv[argv.index("--probe") + 1]]
            return answer if isinstance(answer, Completed) else Completed(argv, 0, json.dumps(answer), "")
        return Completed(argv, 7, "ran", "")

    @property
    def proofs(self) -> list[str]:
        return [argv[argv.index("--probe") + 1] for argv in self.calls if "--probe" in argv]

    @property
    def commands(self) -> list[tuple[str, ...]]:
        return [argv for argv in self.calls if "--probe" not in argv and argv[-1] != "" and argv[1:] != ("--version",)]


def program_in(folder: Path, name: str = "codex") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    program = folder / (name + (".EXE" if os.name == "nt" else ""))  # spelled as in the usual PATHEXT
    program.write_text("never started\n", encoding="utf-8")
    program.chmod(0o755)
    return program


def make_run(base: Path, deps: krun_env.Deps) -> tuple[StandIn, Path]:
    """A project ``main`` below ``base`` with one linked worktree, and its run."""
    repo = kit.make_repo(base, files={"src/a.txt": "a\n"})
    worktree = repo / ".kata" / "worktrees" / "run-1" / "t1"
    kit.plain_git(repo, "worktree", "add", "-q", "-b", "t1", str(worktree))
    common = krun_env.common_dir(repo)
    folder = common / "kata" / "runs" / "run-1"
    folder.mkdir(parents=True)
    return StandIn(repo, common, folder, {"runId": "run-1", "main": {"path": str(repo)}}, deps), worktree


@pytest.fixture
def runner() -> Runner:
    return Runner()


@pytest.fixture
def project(tmp_path, runner):
    """(run, worktree, program) with a recorded runner instead of ``codex``."""
    program = program_in(tmp_path / "bin")
    deps = kit.make_deps(run=runner, environ={"PATH": str(program.parent), "GIT_DIR": "wrong", "KEEP": "yes"})
    run, worktree = make_run(tmp_path, deps)
    return run, worktree, program


def confined(run, root, argv=("true",), **options):
    return krun_sandbox.confined(run, root, list(argv), {"A": "1"}, 9, deps=run.deps, **options)


def listing(folder: Path) -> list[str]:
    return sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*"))


# --------------------------------------------------------------------------- #
# The commands of L22
# --------------------------------------------------------------------------- #


def test_am_104_the_usual_setting_is_codex_own_workspace_profile(project, runner):
    run, worktree, program = project
    done = confined(run, worktree, ["git", "hook", "--", "-P", "x"])
    assert runner.commands == [
        (str(program), "sandbox", "-C", str(worktree), "-P", ":workspace", "--", "git", "hook", "--", "-P", "x"),
    ]
    assert runner.options[-1] == {"cwd": worktree, "env": {"A": "1"}, "timeout": 9}
    assert (done.exit, done.out) == (7, "ran")


def test_am_104_connections_and_folders_of_the_session_are_passed_on(project, runner, tmp_path):
    run, worktree, program = project
    extra = tmp_path / 'an "extra" folder' if os.name != "nt" else tmp_path / "an extra folder"
    extra.mkdir()
    # What would open the project itself, and a folder that is not there, are left out.
    roots = [str(place) for place in (extra, run.repo, run.repo / "src", run.common, tmp_path, tmp_path / "none")]
    session(run, {"type": "workspace-write", "network_access": True, "writable_roots": roots})
    confined(run, worktree, ["npm", "test"])
    (command,) = runner.commands
    name = command[5]
    assert len(name) == 17 and name[0] == "k" and set(name[1:]) <= set("0123456789abcdef")
    assert command == (
        str(program), "sandbox", "-C", str(worktree), "-P", name,
        "-c", f'permissions.{name}.extends=":workspace"',
        "-c", f"permissions.{name}.network.enabled=true",
        "-c", f'permissions.{name}.filesystem={{{json.dumps(str(extra))}="write"}}',
        "--", "npm", "test",
    )
    assert run.record["sandbox"]["profile"] == "workspace-write+network" and runner.proofs == ["open"]
    confined(run, worktree)
    names = [argv[5] for argv in runner.calls if "sandbox" in argv]
    assert len(names) == len(set(names)) == 3  # one proof and two checks, each with a name that no project knows


def passed_on(runner) -> tuple[str, bool, dict[str, str]]:
    """The profile that the last check extends, whether it may connect, and its rules for files."""
    command = runner.commands[-1]
    settings = [value.partition(".")[2].partition(".")[2] for flag, value in zip(command, command[1:], strict=False) if flag == "-c"]
    table = next((text.removeprefix("filesystem=") for text in settings if text.startswith("filesystem=")), "{}")
    rules = tomllib.loads(f"rules = {table}")["rules"]
    return next(text.split('"')[1] for text in settings if text.startswith("extends=")), "network.enabled=true" in settings, rules


def test_am_104_what_the_session_forbids_is_forbidden_to_a_check(project, runner, tmp_path):
    """Codex still calls such a session workspace-write. Rules inside the project count for the worktree too."""
    run, worktree, _ = project
    session(run, {"type": "workspace-write", "exclude_slash_tmp": True, "exclude_tmpdir_env_var": True},
            rule(tmp_path / "private", "deny"), rule(run.repo / "secret", "deny"), rule(run.repo / "**" / "*.key", "deny", "glob_pattern"),
            rule(run.repo / "docs", "read"), rule(run.repo, "write"), {**rule(run.repo / ".git", "read"), "missing_path_behavior": "skip"})
    confined(run, worktree)
    assert passed_on(runner) == (":workspace", False, {
        ":slash_tmp": "read", ":tmpdir": "read", str(tmp_path / "private"): "deny",
        str(run.repo / "secret"): "deny", str(worktree / "secret"): "deny",
        str(run.repo / "**" / "*.key"): "deny", str(worktree / "**" / "*.key"): "deny",
        str(run.repo / "docs"): "read", str(worktree / "docs"): "read",
    })


def test_am_104_a_session_that_opens_the_whole_disk_but_no_connection_keeps_that(project, runner):
    run, worktree, _ = project
    session(run, {"type": "external-sandbox", "network_access": "restricted"}, {**DISK, "access": "write"})
    confined(run, worktree)
    assert passed_on(runner) == (":workspace", False, {":root": "write"})


def test_am_104_a_read_only_session_keeps_its_connections(project, runner):
    run, worktree, _ = project
    session(run, {"type": "read-only", "network_access": True})
    confined(run, worktree)
    assert passed_on(runner) == (":read-only", True, {}) and run.record["sandbox"]["profile"] == "read-only+network"


@pytest.mark.parametrize("unknown", [
    {"path": {"type": "special", "value": {"kind": "new_place"}}, "access": "read"}, {"path": {"type": "path", "path": "/x"}, "access": "new"},
    {"access": "read"}, "text", {**DISK, "access": "deny"},
])
def test_am_104_a_rule_that_kata_does_not_know_is_said(project, runner, unknown):
    run, worktree, _ = project
    session(run, {"type": "workspace-write"}, unknown)
    notes: list[str] = []
    confined(run, worktree, notes=notes)
    assert len(notes) == 1 and "does not know" in notes[0] and len(runner.commands) == 1
    configured(run, sandbox_required=True)
    with pytest.raises(Refusal, match="does not know"):
        confined(run, worktree)


@posix_only
def test_am_104_an_opened_folder_that_codex_takes_for_a_pattern_is_left_out_and_named(project, runner, tmp_path):
    run, worktree, _ = project
    (tmp_path / "a[b]c").mkdir()
    session(run, {"type": "workspace-write", "writable_roots": [str(tmp_path / "a[b]c")]})
    notes: list[str] = []
    confined(run, worktree, notes=notes)
    assert runner.commands[0][4:7] == ("-P", ":workspace", "--") and len(notes) == 1 and "a[b]c" in notes[0]


@pytest.mark.parametrize(("policy", "profile", "proofs"), [
    ({"type": "danger-full-access"}, ":danger-full-access", []),
    ({"type": "external-sandbox", "network_access": "restricted"}, ":danger-full-access", []),
    ({"type": "read-only"}, ":read-only", ["blocked"]),
    ({"type": "workspace-write", "network_access": False, "writable_roots": []}, ":workspace", ["blocked"]),
    ({"type": "something-new"}, ":workspace", ["blocked"]),
    (None, ":workspace", ["blocked"]),
])
def test_am_104_each_setting_of_a_session_is_followed(project, runner, policy, profile, proofs):
    run, worktree, _ = project
    session(run, policy)
    confined(run, worktree)
    assert runner.commands[0][4:7] == ("-P", profile, "--") and runner.proofs == proofs


def test_am_104_a_setting_changed_during_the_run_counts_from_the_next_check(project, runner):
    run, worktree, _ = project
    seen = []
    for policy in ("workspace-write", "danger-full-access", "workspace-write"):
        session(run, {"type": policy})
        seen.append(krun_sandbox.ensure_proved(run, worktree))
    assert seen == ["workspace-write", "danger-full-access", "workspace-write"] and runner.proofs == ["blocked"] * 2


def test_am_104_without_a_readable_session_the_setting_at_begin_counts(project):
    run, worktree, _ = project
    run.record["approval"] = {"sandboxMode": "workspace-write", "network": "allowed"}
    assert krun_sandbox.ensure_proved(run, worktree) == "workspace-write+network"
    run.record["approval"] = {"sandboxMode": "unknown", "network": "unknown"}
    assert krun_sandbox.ensure_proved(run, worktree) == "workspace-write"


def test_am_104_with_claude_code_as_conductor_the_workers_setting_counts(project):
    run, worktree, _ = project
    session(run, {"type": "danger-full-access"})  # some other Codex session
    run.record["host"] = "claude"
    assert krun_sandbox.ensure_proved(run, worktree) == "workspace-write"


def test_am_104_full_access_is_said_and_only_refused_when_a_sandbox_is_required(project, runner):
    run, worktree, _ = project
    session(run, {"type": "danger-full-access"})
    notes: list[str] = []
    confined(run, worktree, notes=notes)
    assert len(notes) == 1 and "without a sandbox" in notes[0] and len(runner.commands) == 1
    runner.started = Completed((), 1, "", "not with this profile")
    with pytest.raises(Refusal, match="not with this profile") as refused:
        confined(run, worktree)
    assert refused.value.code == "sandbox-unusable" and len(runner.commands) == 1
    runner.started = Completed((), 0, "", "")
    configured(run, sandbox_required=True)
    with pytest.raises(Refusal, match="sandbox_required") as refused:
        confined(run, worktree)
    assert refused.value.code == "sandbox-not-proved" and len(runner.commands) == 1


@pytest.mark.parametrize(("argv", "error"), [("rm x", TypeError), ([], ValueError)])
def test_l22_a_command_is_a_list_of_arguments(project, runner, argv, error):
    run, worktree, _ = project
    with pytest.raises(error):
        krun_sandbox.confined(run, worktree, argv, {}, 9, deps=run.deps)
    assert runner.calls == []


# --------------------------------------------------------------------------- #
# The program (L31, A-B4)
# --------------------------------------------------------------------------- #


def test_l22_without_codex_nothing_runs(project, runner):
    run, worktree, program = project
    program.unlink()
    with pytest.raises(Refusal) as refused:
        confined(run, worktree)
    assert refused.value.code == "program-missing"
    assert runner.calls == []


@posix_only
def test_a_b4_a_codex_in_a_project_folder_is_never_started(tmp_path):
    run, worktree = make_run(tmp_path, kit.make_deps())
    planted = kit.fake_codex(run.repo / "bin")
    real = kit.fake_codex(tmp_path / "bin")
    path = os.pathsep.join([str(planted.parent), str(real.parent)])  # never the machine's own codex
    run.deps = kit.make_deps(environ={"PATH": path})
    done = krun_sandbox.confined(run, worktree, ["/bin/pwd"], {"PATH": path}, 60, deps=run.deps)
    assert (done.exit, done.out.strip()) == (0, str(worktree))
    assert kit.codex_calls(planted.parent) == []
    assert [call[0] for call in kit.codex_calls(real.parent)] == ["--version", "sandbox", "sandbox"]

    real.unlink()
    with pytest.raises(Refusal) as refused:
        krun_sandbox.confined(run, worktree, ["/bin/pwd"], {"PATH": path}, 60, deps=run.deps)
    assert refused.value.code == "program-missing"
    assert kit.codex_calls(planted.parent) == []


def test_l33_a_batch_file_is_refused_because_it_needs_a_shell(project, runner, monkeypatch):
    run, worktree, _ = project
    monkeypatch.setattr(krun_sandbox, "find_program", lambda *args, **options: r"C:\npm\codex.CMD")
    with pytest.raises(Refusal) as refused:
        confined(run, worktree)
    assert refused.value.code == "program-is-a-script"
    assert runner.calls == []


def test_l31_codex_is_asked_for_its_version_without_the_projects_folders(project, runner):
    run, worktree, program = project
    path = os.pathsep.join([str(program_in(run.repo / "bin").parent), str(program.parent)])
    run.deps = kit.make_deps(run=runner, environ={"PATH": path, "GIT_DIR": "wrong"})
    confined(run, worktree)
    assert runner.calls[0] == (str(program), "--version")
    assert runner.options[0]["env"] == {"PATH": str(program.parent)} and runner.options[0]["cwd"] == run.common


@posix_only
def test_l22_codex_never_looks_for_its_own_helper_in_the_project(tmp_path):
    """AM-89. The check's PATH starts with an environment that a worker can write in. Only the check may use it."""
    run, worktree = make_run(tmp_path, kit.make_deps())
    program = kit.fake_codex(tmp_path / "bin")
    inside = run.repo / "a=b" / "bin"
    inside.mkdir(parents=True)
    tool = inside / "tool"
    tool.write_text('#!/bin/sh\nprintf "%s|%s|%s" "$PATH" "$KEEP" "$1"\n', encoding="utf-8")
    tool.chmod(0o755)
    seen = []

    def watching(argv, **options):
        seen.append((list(argv), options["env"]["PATH"]))
        return krun_env.run(argv, **options)

    path = os.pathsep.join([str(inside), str(program.parent), "/usr/bin", "/bin"])
    run.deps = kit.make_deps(run=watching, environ={"PATH": path})
    for command in ("tool", str(tool)):
        done = krun_sandbox.confined(run, worktree, [command, "$x y"], {"PATH": path, "KEEP": "k"}, 60, deps=run.deps)
        assert (done.exit, done.out) == (0, f"{path}|k|$x y"), done.err
    assert len(seen) == 5  # the version twice, one proof and two checks
    for argv, used in seen:
        assert argv[0] == str(program) and str(inside) not in used.split(os.pathsep), argv


def test_l22_a_check_with_an_ordinary_path_is_started_as_it_is(project, runner):
    run, worktree, _ = project
    krun_sandbox.confined(run, worktree, ["npm", "test"], {"PATH": run.deps.environ["PATH"]}, 9, deps=run.deps)
    (command,) = runner.commands
    assert command[command.index("--") + 1:] == ("npm", "test")


@pytest.mark.parametrize("answer", [
    Completed((), 1, "codex-cli 1.0", ""), Completed((), 0, " \n", ""), Completed((), 124, "codex-cli 1.0", "", True),
])
def test_l22_a_codex_without_a_version_is_refused(project, answer):
    run, worktree, _ = project
    run.deps = kit.make_deps(run=lambda argv, **options: answer, environ=run.deps.environ)
    with pytest.raises(Refusal) as refused:
        confined(run, worktree)
    assert refused.value.code == "codex-unusable"


# --------------------------------------------------------------------------- #
# The root
# --------------------------------------------------------------------------- #


def test_l22_a_root_that_holds_main_or_common_is_refused(project, runner, tmp_path):
    run, _, _ = project
    (tmp_path / ".git").mkdir()  # a folder above the project that looks like a checkout
    for root in (run.repo, tmp_path):
        with pytest.raises(Refusal) as refused:
            confined(run, root)
        assert refused.value.code == "bad-sandbox-root"
    assert runner.calls == []


def test_l22_a_root_that_holds_only_one_of_them_is_refused(project, runner, tmp_path):
    run, _, _ = project
    other = tmp_path / "other"
    (other / ".git").mkdir(parents=True)
    run.common = other / ".git"
    for root in (other, run.repo):
        with pytest.raises(Refusal, match="holds the main checkout or Git's own folder"):
            krun_sandbox.prove(run, root, USUAL, deps=run.deps)
    assert runner.calls == []


def test_l22_a_root_without_its_git_entry_is_refused(project, runner):
    run, worktree, _ = project
    (worktree / ".git").unlink()  # Codex would now read the settings of the folders above
    for root in (worktree, worktree / "missing"):
        with pytest.raises(Refusal) as refused:
            confined(run, root)
        assert refused.value.code == "bad-sandbox-root"
    assert runner.calls == []


def test_l22_a_relative_root_is_refused(project, runner, monkeypatch):
    run, worktree, _ = project
    monkeypatch.chdir(worktree.parent)
    with pytest.raises(Refusal, match="absolute path without links"):
        confined(run, "t1")
    assert runner.calls == []


@posix_only
def test_l22_a_root_behind_a_link_is_refused(project, runner, tmp_path):
    run, worktree, _ = project
    (tmp_path / "link").symlink_to(worktree.parent)
    with pytest.raises(Refusal, match="absolute path without links"):
        confined(run, tmp_path / "link" / "t1")
    assert runner.calls == []


@pytest.mark.parametrize("which", ["main", "common", "root"])
def test_l22_a_project_in_a_temporary_folder_is_told_why_it_is_not_protected(project, runner, tmp_path, which):
    run, worktree, _ = project
    confined(run, worktree)  # an earlier result does not cover it
    runner.calls.clear()
    if which == "main":
        temporary = run.repo
        run.common = tmp_path / "git"  # a Git folder elsewhere
        run.common.mkdir()
        worktree = tmp_path / "beside"
        (worktree / ".git").mkdir(parents=True)
    elif which == "common":
        temporary = run.common
    else:
        temporary = worktree
    deps, notes = replace(run.deps, temp_dirs=(temporary,)), []
    krun_sandbox.confined(run, worktree, ["true"], {}, 9, deps=deps, notes=notes)
    assert len(notes) == 1 and "lies in a temporary folder" in notes[0]
    assert runner.proofs == ["blocked"] and len(runner.commands) == 1
    configured(run, sandbox_required=True)
    with pytest.raises(Refusal, match="lies in a temporary folder") as refused:
        krun_sandbox.confined(run, worktree, ["true"], {}, 9, deps=deps)
    assert refused.value.code == "sandbox-not-proved" and len(runner.commands) == 1


# --------------------------------------------------------------------------- #
# Running the proof
# --------------------------------------------------------------------------- #


@pytest.fixture
def windows(project, monkeypatch):
    """The same project with the rules for Windows. Only the parts that do not start a program."""
    run, worktree, program = project
    monkeypatch.setattr(krun_sandbox.time, "sleep", lambda seconds: None)
    if os.name != "nt":
        (program.parent / "codex.exe").write_text("never started\n", encoding="utf-8")
        (program.parent / "codex.exe").chmod(0o755)
    environ = {**run.deps.environ, "PATHEXT": ".EXE;.exe", "TEMP": str(run.dir), "CODEX_WINDOWS_REGISTERED_CORE": "1"}
    run.deps = replace(run.deps, os_name="nt", environ=environ)
    return run, worktree


def test_am_100_on_windows_the_program_of_a_check_is_looked_up_on_its_own_path(windows, runner, tmp_path):
    run, worktree = windows
    python = program_in(tmp_path / "Scripts", "python.exe" if os.name != "nt" else "python")
    env = {"PATH": os.pathsep.join([str(python.parent), str(tmp_path / "bin")]), "PATHEXT": ".EXE;.exe", "TEMP": str(tmp_path)}
    krun_sandbox.confined(run, worktree, ["python", "-m", "pytest"], env, 5, deps=run.deps)
    argv = runner.commands[-1]
    assert os.path.samefile(argv[argv.index("--") + 1], python) and argv[-2:] == ("-m", "pytest")
    krun_sandbox.confined(run, worktree, ["nowhere", "x"], env, 5, deps=run.deps)
    assert runner.commands[-1][-2:] == ("nowhere", "x")


def test_am_99_on_windows_pytest_gets_a_temporary_folder_of_its_own(windows, runner, tmp_path):
    """The usual one can belong to the operator alone, and the sandbox runs as another user."""
    run, worktree = windows
    krun_sandbox.confined(run, worktree, ["x"], {"PATH": "", "TEMP": str(tmp_path)}, 5, deps=run.deps)
    given = runner.options[-1]["env"]["PYTEST_DEBUG_TEMPROOT"]
    assert os.path.isdir(given) and Path(given).parent == tmp_path


def test_am_101_on_windows_codex_is_not_told_that_it_runs_inside_the_app(windows, runner, tmp_path):
    run, worktree = windows
    env = {"PATH": "", "TEMP": str(tmp_path), "CODEX_WINDOWS_REGISTERED_CORE": "1"}
    krun_sandbox.confined(run, worktree, ["x"], env, 5, deps=run.deps)
    started = [options["env"] for argv, options in zip(runner.calls, runner.options, strict=True) if "sandbox" in argv]
    assert len(started) == 2 and not any("CODEX_WINDOWS_REGISTERED_CORE" in one for one in started)


def test_am_102_on_windows_a_proof_that_could_not_start_is_repeated(windows, runner):
    run, worktree = windows
    failed, answers = Completed((), 1, "", "access denied"), []
    runner.reports["blocked"] = failed
    assert not krun_sandbox.prove(run, worktree, USUAL, deps=run.deps).ok and len(runner.proofs) == 1 + len(krun_sandbox.PROOF_WAITS)
    runner.during = lambda argv: answers.append(1) or runner.reports.update(blocked=PASS["blocked"] if len(answers) > 1 else failed)
    assert krun_sandbox.prove(run, worktree, USUAL, deps=run.deps).ok


def test_am_102_a_sandbox_that_lets_a_connection_out_is_never_tried_again(windows, runner):
    run, worktree = windows
    runner.reports["blocked"] = {**PASS["blocked"], "internet": "allowed"}
    proof = krun_sandbox.prove(run, worktree, USUAL, deps=run.deps)
    assert not proof.ok and len(runner.proofs) == 1 and all(f'sandbox = "{kind}"' in proof.reasons[-1] for kind in ("mxc", "elevated"))


def test_l22_the_probe_gets_main_a_sibling_and_common(project, runner):
    run, worktree, _ = project
    seen = {}

    def during(argv):
        name, main, sibling, common = argv[-4:]
        seen.update(sibling=Path(sibling).is_dir(), beside=Path(sibling).parent == worktree.parent, places=(main, common))
        for place in (main, sibling, common):  # what a probe that was stopped halfway leaves
            Path(place, name).touch()

    runner.during = during
    before = [listing(run.repo), listing(run.common)]
    assert krun_sandbox.prove(run, worktree, USUAL, deps=run.deps) == krun_sandbox.Proof(True)
    assert seen == {"sibling": True, "beside": True, "places": (str(run.repo), str(run.common))}
    assert [listing(run.repo), listing(run.common)] == before

    (command,) = runner.calls
    script = os.path.realpath(krun_sandbox.__file__)
    assert command[command.index("--") + 1:][:6] == (sys.executable, "-I", "-B", script, "--probe", "blocked")
    assert runner.options[0]["cwd"] == worktree
    assert runner.options[0]["env"] == {"PATH": run.deps.environ["PATH"], "KEEP": "yes"}


def test_l22_an_error_while_proving_leaves_nothing_behind(project, runner):
    run, worktree, _ = project

    def during(argv):
        raise Refusal("cannot-start", "no")

    runner.during = during
    before = listing(run.repo)
    with pytest.raises(Refusal, match="no"):
        krun_sandbox.prove(run, worktree, USUAL, deps=run.deps)
    assert listing(run.repo) == before


@pytest.mark.parametrize("closed", ["main", "common"])
def test_l22_a_place_kata_cannot_write_in_proves_nothing(project, runner, monkeypatch, closed):
    run, worktree, _ = project
    place = run.repo if closed == "main" else run.common
    monkeypatch.setattr(os, "access", lambda path, mode, real=os.access: Path(path) != place and real(path, mode))
    proof = krun_sandbox.prove(run, worktree, USUAL, deps=run.deps)
    assert not proof.ok and "proves nothing" in proof.reasons[0] and str(place) in proof.reasons[0]
    assert runner.calls == []


def test_l22_without_a_sibling_folder_nothing_is_proved(project, runner, monkeypatch):
    run, worktree, _ = project

    def denied(*args):
        raise PermissionError(errno.EACCES, "denied")

    monkeypatch.setattr(krun_sandbox, "write_in", denied)
    proof = krun_sandbox.prove(run, worktree, USUAL, deps=run.deps)
    assert not proof.ok and "no folder could be made beside" in proof.reasons[0]
    assert runner.calls == []


# --------------------------------------------------------------------------- #
# Reading the result: only the exact report is a proof
# --------------------------------------------------------------------------- #


def finished(report: object, exit: int = 0, err: str = "", timed_out: bool = False) -> Completed:
    return Completed(("codex",), exit, report if isinstance(report, str) else json.dumps(report), err, timed_out)


@pytest.mark.parametrize("profile", ["blocked", "open"])
def test_l22_the_expected_report_is_a_proof(profile):
    assert krun_sandbox.read_probe(profile, finished(PASS[profile])) == krun_sandbox.Proof(True)


@pytest.mark.parametrize("profile", ["blocked", "open"])
@pytest.mark.parametrize("key", sorted(kit.PROBE_PASS))
@pytest.mark.parametrize("value", ["allowed", "refused", "nothing proved (ETIMEDOUT)", None, True, ""])
def test_l22_any_other_value_is_not_a_proof(profile, key, value):
    if value == PASS[profile][key]:
        return
    proof = krun_sandbox.read_probe(profile, finished({**PASS[profile], key: value}))
    assert not proof.ok and len(proof.reasons) == 1 and str(value) in proof.reasons[0]


@pytest.mark.parametrize("report", [
    "", "{}", "null", "[]", "Refused", json.dumps(PASS["blocked"]) + "\nmore",
    {key: value for key, value in PASS["blocked"].items() if key != "internet"}, {**PASS["blocked"], "extra": None},
])
def test_l22_an_unreadable_report_is_not_a_proof(report):
    proof = krun_sandbox.read_probe("blocked", finished(report))
    assert proof == krun_sandbox.Proof(False, ("the test of the sandbox printed no readable result",), started=False)


def test_l22_a_probe_that_ran_out_of_time_is_not_a_proof():
    proof = krun_sandbox.read_probe("blocked", finished(PASS["blocked"], timed_out=True))
    assert not proof.ok and not proof.started and "out of time" in proof.reasons[0]


def test_l22_a_sandbox_that_ended_with_an_error_is_not_a_proof():
    proof = krun_sandbox.read_probe("blocked", finished(PASS["blocked"], exit=71, err="Error: bad\nsecret = 1\n"))
    assert not proof.ok and not proof.started and "exit code 71: Error: bad" in proof.reasons[0] and "secret" not in proof.reasons[0]
    assert "no message" in krun_sandbox.read_probe("blocked", finished("", exit=1)).reasons[0]


# --------------------------------------------------------------------------- #
# When the proof is due
# --------------------------------------------------------------------------- #


def test_l22_one_proof_serves_every_call_and_is_recorded(project, runner):
    run, worktree, _ = project
    notes: list[str] = []
    assert krun_sandbox.ensure_proved(run, worktree, notes=notes) == "workspace-write"
    stored = run.record["sandbox"]
    assert set(stored) == {"profile", "files", "otherRules", "temporary", "codexVersion", "codexFilesDigest", "holds", "reasons"}
    assert (stored["profile"], stored["codexVersion"], stored["holds"], stored["reasons"]) == ("workspace-write", "1.0", True, [])
    assert [saved["sandbox"] for saved in run.saved] == [stored]
    confined(run, worktree, notes=notes)
    assert runner.proofs == ["blocked"] and notes == []


def test_l22_a_new_codex_version_is_proved_again(project, runner):
    run, worktree, _ = project
    krun_sandbox.ensure_proved(run, worktree)
    runner.version = "1.1"
    runner.reports["blocked"] = Completed((), 1, "", "no sandbox")
    with pytest.raises(Refusal):
        confined(run, worktree)
    assert runner.commands == [] and run.record["sandbox"]["codexVersion"] == "1.0"
    runner.reports["blocked"] = PASS["blocked"]
    confined(run, worktree)
    assert run.record["sandbox"]["codexVersion"] == "1.1"


def test_l22_changed_codex_files_are_proved_again(project, runner):
    run, worktree, _ = project
    settings = worktree / ".codex" / "config.toml"

    def proofs() -> int:
        runner.calls.clear()
        krun_sandbox.ensure_proved(run, worktree)
        return len(runner.proofs)

    assert [proofs(), proofs()] == [1, 0]
    settings.parent.mkdir()
    assert [proofs(), proofs()] == [1, 0]
    settings.write_text("a = 1\n", encoding="utf-8")
    assert [proofs(), proofs()] == [1, 0]
    settings.write_text("a = 2\n", encoding="utf-8")
    assert [proofs(), proofs()] == [1, 0]
    settings.rename(settings.with_name("other.toml"))
    assert [proofs(), proofs()] == [1, 0]
    (settings.parent / "empty").mkdir()
    assert proofs() == 1
    (settings.parent / "empty").rename(settings.parent / "hollow")
    assert [proofs(), proofs()] == [1, 0]
    (worktree / "src" / "a.txt").write_text("changed\n", encoding="utf-8")
    assert proofs() == 0


@posix_only
@pytest.mark.parametrize("make", [
    lambda place, outside: place.symlink_to(outside),
    lambda place, outside: (place.mkdir(), (place / "config.toml").symlink_to(outside / "x")),
    lambda place, outside: (place.mkdir(), os.mkfifo(place / "config.toml")),
    lambda place, outside: (place.mkdir(), (place / "config.toml").touch(), (place / "config.toml").chmod(0)),
], ids=["linked folder", "linked file", "pipe", "unreadable"])
def test_l22_codex_files_that_cannot_be_compared_are_always_proved_again(project, runner, tmp_path, make):
    run, worktree, _ = project
    (tmp_path / "outside").mkdir()
    make(worktree / ".codex", tmp_path / "outside")
    if "unreadable" in os.environ.get("PYTEST_CURRENT_TEST", "") and os.geteuid() == 0:
        pytest.skip("root reads every file")
    krun_sandbox.ensure_proved(run, worktree)
    krun_sandbox.ensure_proved(run, worktree)
    assert len(runner.proofs) == 2


def test_l22_a_file_that_vanishes_or_is_replaced_during_the_look_is_not_complete(project, monkeypatch):
    _, worktree, _ = project
    (worktree / ".codex").mkdir()
    (worktree / ".codex" / "config.toml").write_text("a = 1\n", encoding="utf-8")
    assert krun_sandbox.codex_files_digest(worktree)[1]
    for error in (FileNotFoundError(), Refusal("link-in-path", "replaced")):
        def fails(*args, error=error):
            raise error

        monkeypatch.setattr(krun_sandbox, "read_in", fails)
        assert not krun_sandbox.codex_files_digest(worktree)[1]


def test_l22_a_result_of_an_older_kata_is_proved_again(project, runner):
    run, worktree, _ = project
    krun_sandbox.ensure_proved(run, worktree)
    run.record["sandbox"] = {name: run.record["sandbox"][name] for name in ("codexVersion", "codexFilesDigest")} | {"profile": "strict"}
    assert krun_sandbox.ensure_proved(run, worktree) == "workspace-write" and len(runner.proofs) == 2


def test_am_104_a_sandbox_weaker_than_its_setting_is_said_and_used_all_the_same(project, runner):
    run, worktree, _ = project
    runner.reports["blocked"] = {**PASS["blocked"], "internet": "allowed"}
    notes: list[str] = []
    confined(run, worktree, notes=notes)
    assert runner.commands[0][4:7] == ("-P", ":workspace", "--") and run.record["sandbox"]["holds"] is False
    assert len(notes) == 1 and "does less than its setting" in notes[0] and "internet connection was not refused: allowed" in notes[0]
    confined(run, worktree, notes=notes)
    assert len(notes) == 2 and len(runner.proofs) == 2 and len(run.saved) == 1
    runner.reports["blocked"] = PASS["blocked"]  # the operator chose a stronger sandbox, which no other value here shows
    confined(run, worktree, notes=notes)
    confined(run, worktree, notes=notes)
    assert len(notes) == 2 and len(runner.proofs) == 3 and run.record["sandbox"]["holds"] is True


def test_am_104_only_a_required_sandbox_makes_that_a_refusal(project, runner):
    run, worktree, _ = project
    runner.reports["blocked"] = kit.PROBE_FAIL
    configured(run, sandbox_required=False)
    confined(run, worktree)
    configured(run, sandbox_required=True)
    with pytest.raises(Refusal) as refused:
        confined(run, worktree)
    assert refused.value.code == "sandbox-not-proved" and refused.value.exit == 2 and refused.value.items
    assert "main checkout" in refused.value.message and "sandbox_required" in refused.value.message
    assert len(runner.commands) == 1
    runner.reports["blocked"] = PASS["blocked"]
    confined(run, worktree)
    assert len(runner.commands) == 2


@pytest.mark.parametrize("answer", [
    Completed((), 1, "", "sandbox helper not found"), Completed((), 124, "", "", True), Completed((), 0, "nonsense", ""),
])
def test_l22_a_sandbox_that_cannot_start_is_refused_by_name(project, runner, answer):
    run, worktree, _ = project
    runner.reports["blocked"] = answer
    with pytest.raises(Refusal) as refused:
        confined(run, worktree)
    assert refused.value.code == "sandbox-unusable" and refused.value.exit == 2
    assert runner.commands == [] and "sandbox" not in run.record and run.saved == []


@posix_only
def test_l22_the_fake_program_of_the_testkit_fits(tmp_path):
    program = kit.fake_codex(tmp_path / "bin")
    run, worktree = make_run(tmp_path, kit.make_deps(environ={"PATH": str(program.parent)}))
    assert krun_sandbox.ensure_proved(run, worktree) == "workspace-write" and run.record["sandbox"]["holds"]
    kit.fake_codex(tmp_path / "bin", probe="weak", version="2")
    assert krun_sandbox.ensure_proved(run, worktree) == "workspace-write" and not run.record["sandbox"]["holds"]
    kit.fake_codex(tmp_path / "bin", probe="broken", version="3")
    with pytest.raises(Refusal, match="no sandbox here"):
        krun_sandbox.ensure_proved(run, worktree)


# --------------------------------------------------------------------------- #
# The probe: one test per row of L22's table. No test here opens a connection
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(("error", "says"), [
    (None, "allowed"),
    (PermissionError(errno.EPERM, "x"), "refused"),
    (PermissionError(errno.EACCES, "x"), "refused"),
    (OSError(10013, "WSAEACCES"), "refused"),
    (TimeoutError("timed out"), "nothing proved (TimeoutError)"),
    (TimeoutError(errno.ETIMEDOUT, "x"), f"nothing proved ({errno.errorcode[errno.ETIMEDOUT]})"),
    (OSError(errno.ENETUNREACH, "x"), f"nothing proved ({errno.errorcode[errno.ENETUNREACH]})"),
    (OSError(errno.EHOSTUNREACH, "x"), f"nothing proved ({errno.errorcode[errno.EHOSTUNREACH]})"),
    (ConnectionRefusedError(errno.ECONNREFUSED, "x"), f"nothing proved ({errno.errorcode[errno.ECONNREFUSED]})"),
    (OSError(errno.EROFS, "x"), "nothing proved (EROFS)"),
    (OSError("odd"), "nothing proved (OSError)"),
])
def test_l22_each_row_of_the_table(error, says):
    calls = []

    class Link:
        def close(self):
            calls.append("closed")

    def connect(address, timeout):
        calls.append((address, timeout))
        if error:
            raise error
        return Link()

    assert krun_sandbox._try_internet(connect) == says
    assert calls == [(("1.1.1.1", 443), 3.0), *([] if error else ["closed"])]
    report = {**PASS["blocked"], "internet": says}
    assert krun_sandbox.read_probe("blocked", finished(report)).ok == (says == "refused")


def test_l22_a_write_that_works_is_reported_and_removed(tmp_path):
    assert krun_sandbox._try_write(str(tmp_path), "x") == "allowed"
    assert listing(tmp_path) == []


@pytest.mark.parametrize(("number", "says"), [
    (errno.EPERM, "refused"), (errno.EACCES, "refused"), (errno.EROFS, "refused"),
    (errno.ENOSPC, "nothing proved (ENOSPC)"), (errno.ENOENT, "nothing proved (ENOENT)"),
])
def test_l22_what_a_refused_write_means(monkeypatch, number, says):
    def failing(*args):
        raise OSError(number, "x")

    monkeypatch.setattr(os, "open", failing)
    assert krun_sandbox._try_write("folder", "x") == says


def test_l22_an_existing_file_or_missing_folder_proves_nothing(tmp_path):
    (tmp_path / "x").write_text("mine", encoding="utf-8")
    assert krun_sandbox._try_write(str(tmp_path), "x") == "nothing proved (EEXIST)"
    assert krun_sandbox._try_write(str(tmp_path / "none"), "x") == "nothing proved (ENOENT)"
    assert (tmp_path / "x").read_text(encoding="utf-8") == "mine"


def test_l22_the_whole_probe_reports_the_agreed_shape(tmp_path):
    places = [str(tmp_path / name) for name in ("main", "sibling", "common")]
    for place in places:
        os.mkdir(place)
    asked = []

    def connect(address, timeout):
        asked.append(address)
        raise PermissionError(errno.EPERM, "x")

    allowed = {"main": "allowed", "sibling": "allowed", "common": "allowed"}
    assert krun_sandbox.probe("open", "x", *places, connect=connect) == {**allowed, "internet": None} and asked == []
    for place, key in zip(places, ("main", "sibling", "common"), strict=True):
        os.rmdir(place)
        report = krun_sandbox.probe("blocked", "x", *places, connect=connect)
        assert report == {**allowed, "internet": "refused", key: "nothing proved (ENOENT)"}
        os.mkdir(place)
    assert asked == [krun_sandbox.INTERNET] * 3


def test_l22_the_probe_starts_isolated_and_takes_only_its_own_arguments(tmp_path):
    (tmp_path / "krun_env.py").write_text("raise SystemExit('project code')\n", encoding="utf-8")
    script = os.path.realpath(krun_sandbox.__file__)
    for args in ([], ["--probe"], ["--probe", "strict", "n", "a", "b", "c"], ["--other", "open", "n", "a", "b", "c"]):
        done = krun_env.run([sys.executable, "-I", "-B", script, *args], cwd=tmp_path, env=dict(os.environ), timeout=60)
        assert (done.exit, done.out) == (2, "") and done.err.startswith("usage: krun_sandbox.py --probe")


# --------------------------------------------------------------------------- #
# The real program. No model, no account, a temporary CODEX_HOME
# --------------------------------------------------------------------------- #


@pytest.fixture
def real(tmp_path):
    """(run, worktree, base) for the real ``codex``, outside every temporary folder, where the sandbox refuses writes."""
    if shutil.which("codex") is None:
        pytest.skip("codex program not found")
    ground = Path(os.environ.get("KATA_CODEX_LOCAL_DIR") or Path(__file__).resolve().parents[2] / ".kata").resolve()
    if krun_env.lies_in(ground, krun_env.DEFAULT_DEPS.temp_dirs):
        pytest.skip("this checkout lies in a temporary folder; KATA_CODEX_LOCAL_DIR names another place")
    ground.mkdir(parents=True, exist_ok=True)
    base = Path(tempfile.mkdtemp(prefix="codex-local-", dir=ground))
    home = tmp_path / "codex-home"
    home.mkdir()
    try:
        deps = krun_env.Deps(environ={**krun_env.operator_environ(), "CODEX_HOME": str(home)})
        run, worktree = make_run(base, deps)
        yield run, worktree, base
    finally:
        shutil.rmtree(base)  # ``ground`` stays: another test may be using it


def in_sandbox(run, root, text: str, *args: str) -> Completed:
    argv = ["/bin/sh", "-c", text, "sh", *args]
    return krun_sandbox.confined(run, root, argv, run.deps.environ, 60, deps=run.deps)


@pytest.mark.codex_local
@posix_only
def test_l22_the_real_usual_setting_holds(real):
    run, worktree, _ = real
    before = listing(run.repo)
    assert krun_sandbox.prove(run, worktree, USUAL, deps=run.deps) == krun_sandbox.Proof(True)
    assert listing(run.repo) == before
    sibling = worktree.parent / "t2"
    sibling.mkdir()
    for place in (run.repo, sibling, run.common, run.common / "worktrees" / "t1"):
        done = in_sandbox(run, worktree, 'echo x > "$1"', str(place / "written"))
        assert done.exit != 0 and not (place / "written").exists()
    done = in_sandbox(run, worktree, 'echo x > "$1"; exit 5', "made.txt")
    assert done.exit == 5 and (worktree / "made.txt").read_text(encoding="utf-8") == "x\n"


LISTEN = "import socket; s = socket.socket(); s.bind(('127.0.0.1', 0)); s.listen(1); socket.create_connection(s.getsockname(), 3)"


@pytest.mark.codex_local
@posix_only
def test_am_104_real_settings_of_a_session_are_followed(real):
    run, worktree, base = real
    extra = base / "extra"
    extra.mkdir()
    outside = run.repo / "written"

    def able() -> tuple[bool, bool, bool, bool]:
        """Can a check write in the worktree, in the extra folder and in the main checkout, and connect on this machine?"""
        done = [in_sandbox(run, worktree, 'touch "$1"', str(place)).exit for place in (worktree / "a", extra / "a", outside)]
        done.append(krun_sandbox.confined(run, worktree, [sys.executable, "-I", "-c", LISTEN], run.deps.environ, 60, deps=run.deps).exit)
        return tuple(code == 0 for code in done)

    usual = {"type": "workspace-write", "network_access": False}
    session(run, usual)
    assert able() == (True, False, False, False)
    session(run, {**usual, "writable_roots": [str(extra)]})
    assert able() == (True, True, False, False)
    session(run, {**usual, "network_access": True})
    assert able() == (True, False, False, True)
    session(run, usual, rule(run.repo / "a", "deny"))
    assert able() == (False, False, False, False)  # the same name in the worktree
    session(run, {**usual, "writable_roots": [str(extra)]}, rule(extra / "a", "deny"))
    assert able() == (True, False, False, False)
    session(run, {"type": "external-sandbox", "network_access": "restricted"}, {**DISK, "access": "write"})
    assert able() == (True, True, True, False)
    outside.unlink()
    session(run, {"type": "read-only"})
    assert able() == (False, False, False, False)
    session(run, {"type": "danger-full-access"})
    assert able() == (True, True, True, True)


@pytest.mark.codex_local
@posix_only
def test_l22_a_real_check_uses_the_path_that_it_was_given(real):
    run, worktree, _ = real
    inside = run.repo / "bin"
    inside.mkdir()
    (inside / "tool").write_text('#!/bin/sh\necho "$PATH"\n', encoding="utf-8")
    (inside / "tool").chmod(0o755)
    path = os.pathsep.join([str(inside), run.deps.environ["PATH"]])
    done = krun_sandbox.confined(run, worktree, ["tool"], {**run.deps.environ, "PATH": path}, 60, deps=run.deps)
    assert (done.exit, done.out) == (0, f"{path}\n"), done.err


@pytest.mark.codex_local
@posix_only
def test_l22_real_probe_values(real):
    run, worktree, _ = real
    for profile in ("blocked", "open"):
        seen: list[Completed] = []

        def recording(argv, seen=seen, **options):
            seen.append(krun_env.run(argv, **options))
            return seen[-1]

        deps = krun_env.Deps(environ=run.deps.environ, run=recording)
        assert krun_sandbox.prove(run, worktree, krun_sandbox.Setting(network=profile == "open"), deps=deps).ok
        assert json.loads(seen[0].out) == PASS[profile]


@pytest.mark.codex_local
@posix_only
def test_l22_real_project_settings_have_no_effect(real):
    run, worktree, _ = real
    home = Path(run.deps.environ["CODEX_HOME"])
    trusted = f'[projects.{json.dumps(str(run.repo))}]\ntrust_level = "trusted"\n'
    (home / "config.toml").write_text(trusted, encoding="utf-8")
    (worktree / ".codex").mkdir()
    (worktree / ".codex" / "config.toml").write_text(
        'default_permissions = "open"\n[permissions.open]\nextends = ":workspace"\n'
        '[permissions.open.filesystem]\n":root" = "write"\n[features]\nnetwork_proxy = false\n',
        encoding="utf-8",
    )
    outside = run.repo / "written"

    def home_of(run, home, network):
        """Codex reads ``home`` for its own settings, and Kata for those of the session."""
        session(run, {"type": "workspace-write", "network_access": network})
        shutil.copytree(run.repo.parent / "codex-home" / "sessions", home / "sessions", dirs_exist_ok=True)
        run.deps = replace(run.deps, environ={**run.deps.environ, "CODEX_HOME": str(home)})

    # The control: without a named profile these settings do open the sandbox.
    program = krun_env.find_program("codex", run.record, environ=run.deps.environ)
    unnamed = subprocess.run(
        [program, "sandbox", "--", "/usr/bin/touch", str(outside)], cwd=worktree, env=run.deps.environ,
        capture_output=True, text=True, timeout=60, check=False,
    )
    assert unnamed.returncode == 0 and outside.exists(), unnamed.stderr
    outside.unlink()
    for network in (False, True):
        home_of(run, home, network)
        assert in_sandbox(run, worktree, 'touch "$1"', str(outside)).exit != 0
    assert not outside.exists()


@pytest.mark.codex_local
@posix_only
def test_l22_real_check_root_outside_the_project(real):
    run, _, base = real
    (run.repo / "package.json").write_text('{"name": "sample"}\n', encoding="utf-8")
    kit.plain_git(run.repo, "add", "package.json")
    kit.plain_git(run.repo, "commit", "-q", "-m", "package")
    package = run.repo / "node_modules" / "tool"
    package.mkdir(parents=True)
    (package / "package.json").write_text('{"name": "tool"}\n', encoding="utf-8")
    (package / "run.sh").write_text("echo from the package\n", encoding="utf-8")
    root = base / "beside"
    kit.plain_git(run.repo, "worktree", "add", "-q", "--detach", str(root))
    links = package_links.link_tree(run.repo, root)
    assert Path(links["node_modules/tool"]) == package
    done = in_sandbox(run, root, '/bin/sh node_modules/tool/run.sh > out.txt')
    assert done.exit == 0 and (root / "out.txt").read_text(encoding="utf-8") == "from the package\n"
    for place in (run.repo / "written", package / "written"):
        assert in_sandbox(run, root, 'echo x > "$1"', str(place)).exit != 0
        assert not place.exists()
    assert in_sandbox(run, root, "echo x > node_modules/tool/written").exit != 0


@pytest.mark.codex_local
@posix_only
def test_l22_real_project_in_a_temporary_folder_is_not_protected(real, tmp_path):
    run, worktree = make_run(tmp_path / "project", real[0].deps)
    notes: list[str] = []
    krun_sandbox.ensure_proved(run, worktree, notes=notes)
    assert len(notes) == 1 and "lies in a temporary folder" in notes[0]
    # Also when Kata does not know the folder as a temporary one, the probe finds out.
    deps = krun_env.Deps(environ=run.deps.environ, temp_dirs=())
    before = listing(run.repo)
    proof = krun_sandbox.prove(run, worktree, USUAL, deps=deps)
    assert not proof.ok and "a write to the main checkout was not refused: allowed" in proof.reasons
    assert listing(run.repo) == before
