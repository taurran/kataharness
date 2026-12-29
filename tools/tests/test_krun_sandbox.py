"""The sandbox profiles and their proof (codex-host-parity DESIGN L22, L31, A-B4).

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
from dataclasses import dataclass, field, replace
from pathlib import Path

import krun_testkit as kit
import pytest

import krun_env
import krun_sandbox
import package_links
from krun_env import Completed, Refusal

posix_only = pytest.mark.skipif(os.name == "nt", reason="Windows unverified")

PASS = {
    "strict": {**kit.PROBE_PASS, "local": None, "proxy": None},
    "local-only": kit.PROBE_PASS,
}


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

    def __call__(self, argv, **options) -> Completed:
        argv = tuple(argv)
        self.calls.append(argv)
        self.options.append(options)
        self.during(argv)
        if argv[1:] == ("--version",):
            return Completed(argv, 0, f"codex-cli {self.version}\n", "")
        if "--probe" in argv:
            answer = self.reports[argv[argv.index("--probe") + 1]]
            return answer if isinstance(answer, Completed) else Completed(argv, 0, json.dumps(answer), "")
        return Completed(argv, 7, "ran", "")

    @property
    def proofs(self) -> list[str]:
        return [argv[argv.index("--probe") + 1] for argv in self.calls if "--probe" in argv]

    @property
    def commands(self) -> list[tuple[str, ...]]:
        return [argv for argv in self.calls if "--probe" not in argv and argv[1:] != ("--version",)]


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


def confined(run, kind, root, argv=("true",), **options):
    return krun_sandbox.confined(run, kind, root, list(argv), {"A": "1"}, 9, deps=run.deps, **options)


def listing(folder: Path) -> list[str]:
    return sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*"))


# --------------------------------------------------------------------------- #
# The commands of L22
# --------------------------------------------------------------------------- #


def test_l22_hooks_command_is_exact(project, runner):
    run, worktree, program = project
    done = confined(run, "hooks", worktree, ["git", "hook", "--", "-P", "x"])
    assert runner.commands == [
        (str(program), "sandbox", "-C", str(worktree), "-P", ":workspace", "--", "git", "hook", "--", "-P", "x"),
    ]
    assert runner.options[-1] == {"cwd": worktree, "env": {"A": "1"}, "timeout": 9}
    assert (done.exit, done.out) == (7, "ran")


def test_l22_checks_command_passes_every_setting(project, runner):
    run, worktree, program = project
    confined(run, "checks", worktree, ["npm", "test"])
    (command,) = runner.commands
    name = command[5]
    assert len(name) == 17 and name[0] == "k" and set(name[1:]) <= set("0123456789abcdef")
    assert command == (
        str(program), "sandbox", "-C", str(worktree), "-P", name, "--enable", "network_proxy",
        "-c", f'permissions.{name}.extends=":workspace"',
        "-c", f"permissions.{name}.network.enabled=true",
        "-c", f"permissions.{name}.network.allow_local_binding=true",
        "-c", f'permissions.{name}.network.domains={{"localhost"="allow"}}',
        "--", "npm", "test",
    )


def test_l22_every_checks_call_has_a_new_profile_name(project, runner):
    run, worktree, _ = project
    confined(run, "checks", worktree)
    confined(run, "checks", worktree)
    names = [argv[5] for argv in runner.calls if "network_proxy" in argv]
    assert len(names) == 3 and len(set(names)) == 3  # one proof and two checks


def test_l22_checks_can_ask_for_strict(project, runner):
    run, worktree, _ = project
    confined(run, "checks", worktree, profile="strict")
    assert runner.commands[0][4:7] == ("-P", ":workspace", "--")


def test_l22_an_unproved_local_only_is_never_used(project, runner):
    run, worktree, _ = project
    runner.reports["local-only"] = kit.PROBE_FAIL
    with pytest.raises(Refusal) as refused:
        confined(run, "checks", worktree, profile="local-only")
    assert refused.value.code == "sandbox-not-proved" and refused.value.exit == 2
    assert runner.commands == []


@pytest.mark.parametrize(("kind", "profile"), [("hooks", "local-only"), ("checks", "open"), ("tests", None)])
def test_l22_unknown_kinds_and_profiles_start_nothing(project, runner, kind, profile):
    run, worktree, _ = project
    with pytest.raises(ValueError):
        confined(run, kind, worktree, profile=profile)
    assert runner.calls == []


def test_l22_an_unknown_profile_has_no_command():
    with pytest.raises(ValueError):
        krun_sandbox.sandbox_command("codex", Path("x"), "open", ["true"], lambda length: "0" * length)


@pytest.mark.parametrize(("argv", "error"), [("rm x", TypeError), ([], ValueError)])
def test_l22_a_command_is_a_list_of_arguments(project, runner, argv, error):
    run, worktree, _ = project
    with pytest.raises(error):
        krun_sandbox.confined(run, "checks", worktree, argv, {}, 9, deps=run.deps)
    assert runner.calls == []


# --------------------------------------------------------------------------- #
# The program (L31, A-B4)
# --------------------------------------------------------------------------- #


def test_l22_without_codex_nothing_runs(project, runner):
    run, worktree, program = project
    program.unlink()
    for kind in ("hooks", "checks"):
        with pytest.raises(Refusal) as refused:
            confined(run, kind, worktree)
        assert refused.value.code == "program-missing"
    assert runner.calls == []


@posix_only
def test_a_b4_a_codex_in_a_project_folder_is_never_started(tmp_path):
    run, worktree = make_run(tmp_path, kit.make_deps())
    planted = kit.fake_codex(run.repo / "bin")
    real = kit.fake_codex(tmp_path / "bin")
    path = os.pathsep.join([str(planted.parent), str(real.parent)])  # never the machine's own codex
    run.deps = kit.make_deps(environ={"PATH": path})
    done = krun_sandbox.confined(run, "checks", worktree, ["/bin/pwd"], {"PATH": path}, 60, deps=run.deps)
    assert (done.exit, done.out.strip()) == (0, str(worktree))
    assert kit.codex_calls(planted.parent) == []
    assert [call[0] for call in kit.codex_calls(real.parent)] == ["--version", "sandbox", "sandbox", "sandbox"]

    real.unlink()
    with pytest.raises(Refusal) as refused:
        krun_sandbox.confined(run, "checks", worktree, ["/bin/pwd"], {"PATH": path}, 60, deps=run.deps)
    assert refused.value.code == "program-missing"
    assert kit.codex_calls(planted.parent) == []


def test_l33_a_batch_file_is_refused_because_it_needs_a_shell(project, runner, monkeypatch):
    run, worktree, _ = project
    monkeypatch.setattr(krun_sandbox, "find_program", lambda *args, **options: r"C:\npm\codex.CMD")
    with pytest.raises(Refusal) as refused:
        confined(run, "checks", worktree)
    assert refused.value.code == "program-is-a-script"
    assert runner.calls == []


def test_l31_codex_is_asked_for_its_version_without_the_projects_folders(project, runner):
    run, worktree, program = project
    path = os.pathsep.join([str(program_in(run.repo / "bin").parent), str(program.parent)])
    run.deps = kit.make_deps(run=runner, environ={"PATH": path, "GIT_DIR": "wrong"})
    confined(run, "hooks", worktree)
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
        done = krun_sandbox.confined(run, "checks", worktree, [command, "$x y"], {"PATH": path, "KEEP": "k"}, 60, deps=run.deps)
        assert (done.exit, done.out) == (0, f"{path}|k|$x y"), done.err
    assert len(seen) == 6  # the version twice, two proofs and two checks
    for argv, used in seen:
        assert argv[0] == str(program) and str(inside) not in used.split(os.pathsep), argv


def test_l22_a_check_with_an_ordinary_path_is_started_as_it_is(project, runner):
    run, worktree, _ = project
    krun_sandbox.confined(run, "checks", worktree, ["npm", "test"], {"PATH": run.deps.environ["PATH"]}, 9, deps=run.deps)
    (command,) = runner.commands
    assert command[command.index("--") + 1:] == ("npm", "test")


@pytest.mark.parametrize("answer", [
    Completed((), 1, "codex-cli 1.0", ""), Completed((), 0, " \n", ""), Completed((), 124, "codex-cli 1.0", "", True),
])
def test_l22_a_codex_without_a_version_is_refused(project, answer):
    run, worktree, _ = project
    run.deps = kit.make_deps(run=lambda argv, **options: answer, environ=run.deps.environ)
    with pytest.raises(Refusal) as refused:
        confined(run, "checks", worktree)
    assert refused.value.code == "codex-unusable"


# --------------------------------------------------------------------------- #
# The root
# --------------------------------------------------------------------------- #


def test_l22_a_root_that_holds_main_or_common_is_refused(project, runner, tmp_path):
    run, _, _ = project
    (tmp_path / ".git").mkdir()  # a folder above the project that looks like a checkout
    for root in (run.repo, tmp_path):
        with pytest.raises(Refusal) as refused:
            confined(run, "hooks", root)
        assert refused.value.code == "bad-sandbox-root"
    assert runner.calls == []


def test_l22_a_root_that_holds_only_one_of_them_is_refused(project, runner, tmp_path):
    run, _, _ = project
    other = tmp_path / "other"
    (other / ".git").mkdir(parents=True)
    run.common = other / ".git"
    for root in (other, run.repo):
        with pytest.raises(Refusal, match="holds the main checkout or Git's own folder"):
            krun_sandbox.prove(run, root, "strict", deps=run.deps)
    assert runner.calls == []


def test_l22_a_root_without_its_git_entry_is_refused(project, runner):
    run, worktree, _ = project
    (worktree / ".git").unlink()  # Codex would now read the settings of the folders above
    for root in (worktree, worktree / "missing"):
        with pytest.raises(Refusal) as refused:
            confined(run, "checks", root)
        assert refused.value.code == "bad-sandbox-root"
    assert runner.calls == []


def test_l22_a_relative_root_is_refused(project, runner, monkeypatch):
    run, worktree, _ = project
    monkeypatch.chdir(worktree.parent)
    with pytest.raises(Refusal, match="absolute path without links"):
        confined(run, "checks", "t1")
    assert runner.calls == []


@posix_only
def test_l22_a_root_behind_a_link_is_refused(project, runner, tmp_path):
    run, worktree, _ = project
    (tmp_path / "link").symlink_to(worktree.parent)
    with pytest.raises(Refusal, match="absolute path without links"):
        confined(run, "checks", tmp_path / "link" / "t1")
    assert runner.calls == []


@pytest.mark.parametrize("which", ["main", "common", "root"])
def test_l22_a_project_in_a_temporary_folder_fails_and_says_why(project, runner, tmp_path, which):
    run, worktree, _ = project
    confined(run, "checks", worktree)  # an earlier proof does not help
    runner.calls.clear()
    if which == "main":
        temporary = run.repo
        run.common = tmp_path  # a Git folder elsewhere
        worktree = tmp_path / "beside"
        (worktree / ".git").mkdir(parents=True)
    elif which == "common":
        temporary = run.common
    else:
        temporary = worktree
    deps = kit.make_deps(run=runner, environ=run.deps.environ, temp_dirs=(temporary,))
    proof = krun_sandbox.prove(run, worktree, "strict", deps=deps)
    assert not proof.ok and "lies in a temporary folder" in proof.reasons[0]
    with pytest.raises(Refusal, match="lies in a temporary folder") as refused:
        krun_sandbox.confined(run, "checks", worktree, ["true"], {}, 9, deps=deps)
    assert refused.value.code == "sandbox-not-proved"
    assert runner.calls == []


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
    krun_sandbox.confined(run, "checks", worktree, ["python", "-m", "pytest"], env, 5, deps=run.deps)
    argv = runner.commands[-1]
    assert os.path.samefile(argv[argv.index("--") + 1], python) and argv[-2:] == ("-m", "pytest")
    krun_sandbox.confined(run, "checks", worktree, ["nowhere", "x"], env, 5, deps=run.deps)
    assert runner.commands[-1][-2:] == ("nowhere", "x")


def test_am_99_on_windows_pytest_gets_a_temporary_folder_of_its_own(windows, runner, tmp_path):
    """The usual one can belong to the operator alone, and the sandbox runs as another user."""
    run, worktree = windows
    krun_sandbox.confined(run, "checks", worktree, ["x"], {"PATH": "", "TEMP": str(tmp_path)}, 5, deps=run.deps)
    given = runner.options[-1]["env"]["PYTEST_DEBUG_TEMPROOT"]
    assert os.path.isdir(given) and Path(given).parent == tmp_path


def test_am_101_on_windows_codex_is_not_told_that_it_runs_inside_the_app(windows, runner, tmp_path):
    run, worktree = windows
    env = {"PATH": "", "TEMP": str(tmp_path), "CODEX_WINDOWS_REGISTERED_CORE": "1"}
    krun_sandbox.confined(run, "checks", worktree, ["x"], env, 5, deps=run.deps)
    started = [options["env"] for argv, options in zip(runner.calls, runner.options, strict=True) if "sandbox" in argv]
    assert len(started) == 3 and not any("CODEX_WINDOWS_REGISTERED_CORE" in one for one in started)


def test_am_102_on_windows_a_proof_that_could_not_start_is_repeated(windows, runner):
    run, worktree = windows
    failed, answers = Completed((), 1, "", "access denied"), []
    runner.reports["strict"] = failed
    assert not krun_sandbox.prove(run, worktree, "strict", deps=run.deps).ok and len(runner.proofs) == 1 + len(krun_sandbox.PROOF_WAITS)
    runner.during = lambda argv: answers.append(1) or runner.reports.update(strict=PASS["strict"] if len(answers) > 1 else failed)
    assert krun_sandbox.prove(run, worktree, "strict", deps=run.deps).ok


def test_am_102_a_sandbox_that_lets_a_connection_out_is_never_tried_again(windows, runner):
    run, worktree = windows
    runner.reports["strict"] = {**PASS["strict"], "internet": "allowed"}
    proof = krun_sandbox.prove(run, worktree, "strict", deps=run.deps)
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
    assert krun_sandbox.prove(run, worktree, "strict", deps=run.deps) == krun_sandbox.Proof(True)
    assert seen == {"sibling": True, "beside": True, "places": (str(run.repo), str(run.common))}
    assert [listing(run.repo), listing(run.common)] == before

    (command,) = runner.calls
    script = os.path.realpath(krun_sandbox.__file__)
    assert command[command.index("--") + 1:][:6] == (sys.executable, "-I", "-B", script, "--probe", "strict")
    assert runner.options[0]["cwd"] == worktree
    assert runner.options[0]["env"] == {"PATH": run.deps.environ["PATH"], "KEEP": "yes"}


def test_l22_an_error_while_proving_leaves_nothing_behind(project, runner):
    run, worktree, _ = project

    def during(argv):
        raise Refusal("cannot-start", "no")

    runner.during = during
    before = listing(run.repo)
    with pytest.raises(Refusal, match="no"):
        krun_sandbox.prove(run, worktree, "strict", deps=run.deps)
    assert listing(run.repo) == before


def test_l22_an_unknown_profile_is_not_proved(project, runner):
    run, worktree, _ = project
    with pytest.raises(ValueError):
        krun_sandbox.prove(run, worktree, "open", deps=run.deps)
    assert runner.calls == []


@pytest.mark.parametrize("closed", ["main", "common"])
def test_l22_a_place_kata_cannot_write_in_proves_nothing(project, runner, monkeypatch, closed):
    run, worktree, _ = project
    place = run.repo if closed == "main" else run.common
    monkeypatch.setattr(os, "access", lambda path, mode, real=os.access: Path(path) != place and real(path, mode))
    proof = krun_sandbox.prove(run, worktree, "strict", deps=run.deps)
    assert not proof.ok and "proves nothing" in proof.reasons[0] and str(place) in proof.reasons[0]
    assert runner.calls == []


def test_l22_without_a_sibling_folder_nothing_is_proved(project, runner, monkeypatch):
    run, worktree, _ = project

    def denied(*args):
        raise PermissionError(errno.EACCES, "denied")

    monkeypatch.setattr(krun_sandbox, "write_in", denied)
    proof = krun_sandbox.prove(run, worktree, "strict", deps=run.deps)
    assert not proof.ok and "no folder could be made beside" in proof.reasons[0]
    assert runner.calls == []


# --------------------------------------------------------------------------- #
# Reading the result: only the exact report is a proof
# --------------------------------------------------------------------------- #


def finished(report: object, exit: int = 0, err: str = "", timed_out: bool = False) -> Completed:
    return Completed(("codex",), exit, report if isinstance(report, str) else json.dumps(report), err, timed_out)


@pytest.mark.parametrize("profile", ["strict", "local-only"])
def test_l22_the_expected_report_is_a_proof(profile):
    assert krun_sandbox.read_probe(profile, finished(PASS[profile])) == krun_sandbox.Proof(True)


@pytest.mark.parametrize("profile", ["strict", "local-only"])
@pytest.mark.parametrize("key", sorted(kit.PROBE_PASS))
@pytest.mark.parametrize("value", ["allowed", "refused", "nothing proved (ETIMEDOUT)", None, True, ""])
def test_l22_any_other_value_is_not_a_proof(profile, key, value):
    if value == PASS[profile][key]:
        return
    proof = krun_sandbox.read_probe(profile, finished({**PASS[profile], key: value}))
    assert not proof.ok and len(proof.reasons) == 1 and str(value) in proof.reasons[0]


@pytest.mark.parametrize("report", [
    "", "{}", "null", "[]", "Refused", json.dumps(PASS["strict"]) + "\nmore",
    {key: value for key, value in PASS["strict"].items() if key != "proxy"}, {**PASS["strict"], "extra": None},
])
def test_l22_an_unreadable_report_is_not_a_proof(report):
    proof = krun_sandbox.read_probe("strict", finished(report))
    assert proof == krun_sandbox.Proof(False, ("the proof printed no readable result",))


def test_l22_a_probe_that_ran_out_of_time_is_not_a_proof():
    proof = krun_sandbox.read_probe("strict", finished(PASS["strict"], timed_out=True))
    assert not proof.ok and "out of time" in proof.reasons[0]


def test_l22_a_sandbox_that_ended_with_an_error_is_not_a_proof():
    proof = krun_sandbox.read_probe("strict", finished(PASS["strict"], exit=71, err="Error: bad\nsecret = 1\n"))
    assert not proof.ok and "exit code 71: Error: bad" in proof.reasons[0] and "secret" not in proof.reasons[0]
    assert "no message" in krun_sandbox.read_probe("strict", finished("", exit=1)).reasons[0]


# --------------------------------------------------------------------------- #
# When the proof is due
# --------------------------------------------------------------------------- #


def test_l22_one_round_proves_both_profiles_and_is_recorded(project, runner):
    run, worktree, _ = project
    notes: list[str] = []
    assert krun_sandbox.ensure_proved(run, worktree, "hooks", notes=notes) == "strict"
    assert runner.proofs == ["strict", "local-only"]
    stored = run.record["sandbox"]
    assert set(stored) == {"profile", "codexVersion", "codexFilesDigest"}
    assert (stored["profile"], stored["codexVersion"]) == ("local-only", "1.0")
    assert [saved["sandbox"] for saved in run.saved] == [stored]
    assert krun_sandbox.ensure_proved(run, worktree, "checks", notes=notes) == "local-only"
    assert runner.proofs == ["strict", "local-only"] and notes == []


def test_l22_a_new_codex_version_is_proved_again(project, runner):
    run, worktree, _ = project
    krun_sandbox.ensure_proved(run, worktree, "checks")
    runner.version = "1.1"
    runner.reports["strict"] = kit.PROBE_FAIL
    with pytest.raises(Refusal):
        confined(run, "hooks", worktree)
    assert runner.commands == [] and run.record["sandbox"]["codexVersion"] == "1.0"
    runner.reports["strict"] = PASS["strict"]
    confined(run, "hooks", worktree)
    assert run.record["sandbox"]["codexVersion"] == "1.1"


def test_l22_changed_codex_files_are_proved_again(project, runner):
    run, worktree, _ = project
    settings = worktree / ".codex" / "config.toml"

    def proofs() -> int:
        runner.calls.clear()
        krun_sandbox.ensure_proved(run, worktree, "checks")
        return len(runner.proofs)

    assert [proofs(), proofs()] == [2, 0]
    settings.parent.mkdir()
    assert [proofs(), proofs()] == [2, 0]
    settings.write_text("a = 1\n", encoding="utf-8")
    assert [proofs(), proofs()] == [2, 0]
    settings.write_text("a = 2\n", encoding="utf-8")
    assert [proofs(), proofs()] == [2, 0]
    settings.rename(settings.with_name("other.toml"))
    assert [proofs(), proofs()] == [2, 0]
    (settings.parent / "empty").mkdir()
    assert proofs() == 2
    (settings.parent / "empty").rename(settings.parent / "hollow")
    assert [proofs(), proofs()] == [2, 0]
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
    krun_sandbox.ensure_proved(run, worktree, "checks")
    krun_sandbox.ensure_proved(run, worktree, "checks")
    assert len(runner.proofs) == 4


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


def test_l22_a_record_with_an_unknown_profile_is_proved_again(project, runner):
    run, worktree, _ = project
    krun_sandbox.ensure_proved(run, worktree, "checks")
    run.record["sandbox"]["profile"] = "open"
    assert krun_sandbox.ensure_proved(run, worktree, "checks") == "local-only"
    assert len(runner.proofs) == 4


def test_l22_local_only_falls_back_to_strict_and_says_so(project, runner):
    run, worktree, _ = project
    runner.reports["local-only"] = {**PASS["local-only"], "internet": "allowed"}
    notes: list[str] = []
    confined(run, "checks", worktree, notes=notes)
    assert runner.commands[0][4:7] == ("-P", ":workspace", "--")
    assert run.record["sandbox"]["profile"] == "strict"
    assert len(notes) == 1 and "strict sandbox profile" in notes[0] and "internet connection was not refused: allowed" in notes[0]
    confined(run, "checks", worktree, notes=notes)  # said again, without a new proof
    assert len(notes) == 2 and "strict sandbox profile" in notes[1] and len(runner.proofs) == 2
    confined(run, "hooks", worktree, notes=notes)
    assert len(notes) == 2


def test_l22_when_strict_fails_nothing_runs(project, runner):
    run, worktree, _ = project
    runner.reports["strict"] = kit.PROBE_FAIL
    for kind in ("hooks", "checks"):
        with pytest.raises(Refusal) as refused:
            confined(run, kind, worktree)
        assert refused.value.code == "sandbox-not-proved" and refused.value.exit == 2
        assert "main checkout" in refused.value.message and refused.value.items
        assert "outside the sandbox" not in refused.value.message
    assert runner.commands == [] and "sandbox" not in run.record and run.saved == []


@posix_only
@pytest.mark.parametrize(("fails", "profile"), [((), "local-only"), (("local-only",), "strict")])
def test_l22_the_fake_program_of_the_testkit_fits(tmp_path, fails, profile):
    program = kit.fake_codex(tmp_path / "bin", probe_fails=fails)
    run, worktree = make_run(tmp_path, kit.make_deps(environ={"PATH": str(program.parent)}))
    assert krun_sandbox.ensure_proved(run, worktree, "checks") == profile
    kit.fake_codex(tmp_path / "bin", probe_fails=("strict",), version="2")
    with pytest.raises(Refusal, match="main checkout"):
        krun_sandbox.ensure_proved(run, worktree, "checks")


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
    report = {**PASS["strict"], "internet": says}
    assert krun_sandbox.read_probe("strict", finished(report)).ok == (says == "refused")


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


class FakeProxy:
    """A connection that answers with ``chunks``."""

    def __init__(self, *chunks: bytes) -> None:
        self.chunks, self.sent, self.address = list(chunks), b"", None

    def __call__(self, address, timeout):
        self.address = (address, timeout)
        return self

    def __enter__(self):
        return self

    def __exit__(self, *error):
        return None

    def sendall(self, data):
        self.sent += data

    def recv(self, size):
        return self.chunks.pop(0) if self.chunks else b""


REFUSED_BY_PROXY = b"HTTP/1.1 403 Forbidden\r\ncontent-length: 24\r\nX-Proxy-Error: blocked-by-allowlist\r\n\r\n"
HERE = {"HTTPS_PROXY": "http://127.0.0.1:4711"}


@pytest.mark.parametrize(("answer", "says"), [
    ([REFUSED_BY_PROXY], "refused"),
    ([REFUSED_BY_PROXY[:40], REFUSED_BY_PROXY[40:]], "refused"),
    ([b"HTTP/1.1 200 Connection established\r\n\r\n"], "allowed"),
    ([b"HTTP/1.1 403 Forbidden\r\n\r\n"], "nothing proved"),
    ([b"HTTP/1.1 403 Forbidden\r\n\r\nx-proxy-error: blocked-by-allowlist"], "nothing proved"),
    ([b"HTTP/1.1 502 Bad Gateway\r\nx-proxy-error: blocked-x\r\n\r\n"], "nothing proved"),
    ([b""], "nothing proved"),
])
def test_l22_only_the_proxys_own_refusal_counts(answer, says):
    proxy = FakeProxy(*answer)
    assert krun_sandbox._try_proxy(proxy, HERE).startswith(says)
    assert proxy.address == (("127.0.0.1", 4711), 3.0)
    assert proxy.sent.startswith(b"CONNECT example.com:443 HTTP/1.1\r\n") and proxy.sent.endswith(b"\r\n\r\n")


@pytest.mark.parametrize("address", ["", "http://proxy.example:80", "http://127.0.0.1", "http://127.0.0.1:x", "nonsense"])
def test_l22_a_proxy_that_is_not_the_sandboxs_proves_nothing(address):
    proxy = FakeProxy(REFUSED_BY_PROXY)
    assert krun_sandbox._try_proxy(proxy, {"HTTPS_PROXY": address}).startswith("nothing proved")
    assert krun_sandbox._try_proxy(proxy, {}).startswith("nothing proved")
    assert proxy.address is None


def test_l22_a_refused_connection_to_the_proxy_is_not_its_refusal():
    def connect(address, timeout):
        raise PermissionError(errno.EPERM, "x")

    assert krun_sandbox._try_proxy(connect, HERE) == "nothing proved (refused)"


class FakeServer:
    def __enter__(self):
        return self

    def __exit__(self, *error):
        return None

    def bind(self, address):
        self.address = address

    def listen(self, waiting):
        return None

    def getsockname(self):
        return ("127.0.0.1", 4712)


def test_l22_the_whole_probe_reports_the_agreed_shape(tmp_path, monkeypatch):
    monkeypatch.setattr(socket, "socket", FakeServer)
    places = [str(tmp_path / name) for name in ("main", "sibling", "common")]
    for place in places:
        os.mkdir(place)

    def connect(address, timeout):
        if address == krun_sandbox.INTERNET:
            raise PermissionError(errno.EPERM, "x")
        return FakeProxy(REFUSED_BY_PROXY) if address[1] == 4711 else FakeServer4712()

    class FakeServer4712:
        def close(self):
            return None

    report = krun_sandbox.probe("local-only", "x", *places, connect=connect, environ=HERE)
    assert report == {**kit.PROBE_PASS, "main": "allowed", "sibling": "allowed", "common": "allowed"}
    for place, key in zip(places, ("main", "sibling", "common"), strict=True):
        os.rmdir(place)
        report = krun_sandbox.probe("strict", "x", *places, connect=connect, environ=HERE)
        assert report == {"main": "allowed", "sibling": "allowed", "common": "allowed", "internet": "refused",
                          "local": None, "proxy": None, key: "nothing proved (ENOENT)"}
        os.mkdir(place)


def test_l22_a_refused_local_connection_is_reported(monkeypatch):
    monkeypatch.setattr(socket, "socket", FakeServer)

    def connect(address, timeout):
        raise PermissionError(errno.EPERM, "x")

    assert krun_sandbox._try_local(connect) == "refused"


def test_l22_the_probe_starts_isolated_and_takes_only_its_own_arguments(tmp_path):
    (tmp_path / "krun_env.py").write_text("raise SystemExit('project code')\n", encoding="utf-8")
    script = os.path.realpath(krun_sandbox.__file__)
    for args in ([], ["--probe"], ["--probe", "open", "n", "a", "b", "c"], ["--other", "strict", "n", "a", "b", "c"]):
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


def in_sandbox(run, root, text: str, kind: str = "checks", *args: str) -> Completed:
    argv = ["/bin/sh", "-c", text, "sh", *args]
    return krun_sandbox.confined(run, kind, root, argv, run.deps.environ, 60, deps=run.deps)


@pytest.mark.codex_local
@posix_only
def test_l22_real_profiles_are_proved_and_hold(real):
    run, worktree, _ = real
    before = listing(run.repo)
    assert krun_sandbox.prove(run, worktree, "strict", deps=run.deps) == krun_sandbox.Proof(True)
    assert krun_sandbox.prove(run, worktree, "local-only", deps=run.deps) == krun_sandbox.Proof(True)
    assert listing(run.repo) == before
    assert krun_sandbox.ensure_proved(run, worktree, "checks") == "local-only"
    sibling = worktree.parent / "t2"
    sibling.mkdir()
    for kind in ("hooks", "checks"):
        for place in (run.repo, sibling, run.common, run.common / "worktrees" / "t1"):
            done = in_sandbox(run, worktree, 'echo x > "$1"', kind, str(place / "written"))
            assert done.exit != 0 and not (place / "written").exists()
        done = in_sandbox(run, worktree, 'echo x > "$1"; exit 5', kind, f"{kind}.txt")
        assert done.exit == 5 and (worktree / f"{kind}.txt").read_text(encoding="utf-8") == "x\n"


@pytest.mark.codex_local
@posix_only
def test_l22_a_real_check_uses_the_path_that_it_was_given(real):
    run, worktree, _ = real
    inside = run.repo / "bin"
    inside.mkdir()
    (inside / "tool").write_text('#!/bin/sh\necho "$PATH"\n', encoding="utf-8")
    (inside / "tool").chmod(0o755)
    path = os.pathsep.join([str(inside), run.deps.environ["PATH"]])
    done = krun_sandbox.confined(run, "checks", worktree, ["tool"], {**run.deps.environ, "PATH": path}, 60, deps=run.deps)
    assert (done.exit, done.out) == (0, f"{path}\n"), done.err


@pytest.mark.codex_local
@posix_only
def test_l22_real_probe_values(real):
    run, worktree, _ = real
    for profile in ("strict", "local-only"):
        seen: list[Completed] = []

        def recording(argv, seen=seen, **options):
            seen.append(krun_env.run(argv, **options))
            return seen[-1]

        deps = krun_env.Deps(environ=run.deps.environ, run=recording)
        assert krun_sandbox.prove(run, worktree, profile, deps=deps).ok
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
    # The control: without a named profile these settings do open the sandbox.
    program = krun_env.find_program("codex", run.record, environ=run.deps.environ)
    unnamed = subprocess.run(
        [program, "sandbox", "--", "/usr/bin/touch", str(outside)], cwd=worktree, env=run.deps.environ,
        capture_output=True, text=True, timeout=60, check=False,
    )
    assert unnamed.returncode == 0 and outside.exists(), unnamed.stderr
    outside.unlink()
    assert krun_sandbox.ensure_proved(run, worktree, "checks") == "local-only"
    for kind in ("hooks", "checks"):
        assert in_sandbox(run, worktree, 'touch "$1"', kind, str(outside)).exit != 0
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
        assert in_sandbox(run, root, 'echo x > "$1"', "checks", str(place)).exit != 0
        assert not place.exists()
    assert in_sandbox(run, root, "echo x > node_modules/tool/written").exit != 0


@pytest.mark.codex_local
@posix_only
def test_l22_real_project_in_a_temporary_folder_is_refused(real, tmp_path):
    run, worktree = make_run(tmp_path / "project", real[0].deps)
    with pytest.raises(Refusal, match="lies in a temporary folder"):
        krun_sandbox.ensure_proved(run, worktree, "checks")
    # Also when Kata does not know the folder as a temporary one, the probe finds out.
    deps = krun_env.Deps(environ=run.deps.environ, temp_dirs=())
    before = listing(run.repo)
    for profile in ("strict", "local-only"):
        proof = krun_sandbox.prove(run, worktree, profile, deps=deps)
        assert not proof.ok and "a write to the main checkout was not refused: allowed" in proof.reasons
    assert listing(run.repo) == before
