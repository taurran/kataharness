"""Tests for the Codex adapter: both hooks, their snippet and the bindings file (DESIGN L3, L4, L12, L30, L36, L47).

The hooks run from a real installed copy, with the command that ``--install-hooks`` writes.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import krun_testkit
import pytest

import install_set
import kata_host_settings

_ADAPTER = Path(__file__).resolve().parents[2] / "adapters" / "codex"
_BINDINGS = (_ADAPTER / "BINDINGS.md").read_text(encoding="utf-8")
SESSION = "0199a213-81c0-7800-8aa1-bbab2a035a53"
TRAIL = "refs/kata/trail"

needs_posix = pytest.mark.skipif(os.name == "nt", reason="Windows unverified")


class Installed:
    """A real set and the hook commands as they are written to Codex's ``hooks.json``."""

    def __init__(self, root: Path) -> None:
        deps = krun_testkit.make_deps(environ={**os.environ, "UV_OFFLINE": "1"})
        repo = _ADAPTER.parents[1]
        self.set = install_set.build(repo, "c" * 40, "codex", sys.executable, root / "install", deps=deps)
        kata_host_settings.apply_hooks_change(self.set, host_dir=root / "codex-home", platform="codex")
        hooks = json.loads((root / "codex-home" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
        assert sorted(hooks) == ["PreCompact", "SessionStart"]
        self.commands = {event: entries[0]["hooks"][0]["command"] for event, entries in hooks.items()}

    def raw(self, event: str, data: bytes, cwd: Path, environ: dict | None = None) -> subprocess.CompletedProcess:
        # Without PYTHONDONTWRITEBYTECODE, so that only -B and the scripts themselves keep the set clean.
        env = {name: value for name, value in os.environ.items() if name != "PYTHONDONTWRITEBYTECODE"}
        return subprocess.run(
            shlex.split(self.commands[event]), input=data, cwd=cwd, env={**env, **(environ or {})}, capture_output=True, check=False)

    def hook(self, event: str, cwd: Path, *, environ: dict | None = None, **more) -> str:
        """Run a hook as Codex does. Returns what it printed; it must succeed without a word on standard error."""
        payload = {"session_id": SESSION, "transcript_path": None, "cwd": str(cwd), "hook_event_name": event,
                   "model": "m", "permission_mode": "default", **more}
        done = self.raw(event, json.dumps(payload).encode(), cwd, environ)
        assert (done.returncode, done.stderr) == (0, b"")
        return done.stdout.decode()


@pytest.fixture(scope="module")
def installed(tmp_path_factory) -> Installed:
    if shutil.which("uv") is None:
        pytest.skip("uv not found")
    return Installed(tmp_path_factory.mktemp("installed"))


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A project with a board, as during a run."""
    repo = krun_testkit.make_repo(tmp_path)
    (repo / ".kata").mkdir()
    (repo / ".kata" / "board.md").write_text("# board\n", encoding="utf-8")
    return repo


def _seen(repo: Path) -> dict:
    return json.loads((repo / ".kata" / "hooks-seen" / f"{SESSION}.json").read_text(encoding="utf-8"))


def _context(printed: str) -> str:
    value = json.loads(printed)
    assert list(value) == ["hookSpecificOutput"]
    output = value["hookSpecificOutput"]
    assert sorted(output) == ["additionalContext", "hookEventName"] and output["hookEventName"] == "SessionStart"
    return output["additionalContext"]


# --------------------------------------------------------------------------- #
# The hooks
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("source", ["compact", "resume"])
def test_l4_session_start_prints_the_fixed_shape_and_the_next_steps(installed, repo, source) -> None:
    context = _context(installed.hook("SessionStart", repo, source=source))
    bindings = installed.set / "adapters" / "codex" / "BINDINGS.md"
    assert str(bindings) in context and bindings.is_file()
    assert context.index("krun status") < context.index("krun resume")
    assert "no `.planning/HANDOFF.md`" in context
    section = re.search(r'section "([^"]+)"', context)[1]
    assert re.search(rf"^## \d+\. {re.escape(section)}$", _BINDINGS, re.MULTILINE)


@pytest.mark.parametrize("source", ["startup", "clear", None])
def test_l4_session_start_says_nothing_for_other_sources_but_is_seen(installed, repo, source) -> None:
    assert installed.hook("SessionStart", repo, source=source) == ""
    assert _seen(repo)["event"] == "SessionStart"


def test_l4_session_start_names_the_handoff(installed, repo) -> None:
    handoff = repo / ".planning" / "HANDOFF.md"
    handoff.parent.mkdir()
    handoff.write_text("next\n", encoding="utf-8")
    below = repo / "src"
    below.mkdir()
    assert f"`{handoff}`" in _context(installed.hook("SessionStart", below, source="resume"))


def test_l4_session_start_finds_the_handoff_through_the_run_record(installed, repo) -> None:
    krun_testkit.plain_git(repo, "branch", "kata/r1/integration")
    run = repo / ".git" / "kata" / "runs" / "r1"
    run.mkdir(parents=True)
    record = {"sessions": [{"id": "x", "from": "2026-01-01T00:00:00+00:00"}],
              "integration": {"branch": "kata/r1/integration", "path": str(repo / "gone")}}
    (run / "record.json").write_text(json.dumps(record), encoding="utf-8")
    context = _context(installed.hook("SessionStart", repo, source="compact"))
    assert "`git show kata/r1/integration:.planning/HANDOFF.md`" in context


def test_l4_compaction_saves_the_board_and_prints_nothing(installed, repo) -> None:
    assert installed.hook("PreCompact", repo, trigger="auto") == ""
    assert krun_testkit.plain_git(repo, "show", f"{TRAIL}:board.md") == "# board"
    assert _seen(repo)["event"] == "PreCompact"


@pytest.mark.parametrize("event", ["SessionStart", "PreCompact"])
def test_l4_a_linked_worktree_leads_to_the_main_checkout(installed, repo, event) -> None:
    worktree = repo / ".kata" / "worktrees" / "t1"
    krun_testkit.plain_git(repo, "worktree", "add", "-q", "-b", "t1", str(worktree))
    installed.hook(event, worktree)
    seen = _seen(repo)
    assert seen["session"] == SESSION and seen["event"] == event and seen["at"].endswith("+00:00")
    assert not (worktree / ".kata").exists()


@needs_posix
def test_b_b1_compaction_starts_no_hook_of_the_project(installed, repo, tmp_path) -> None:
    marker = tmp_path / "ran"
    hook = repo / ".git" / "hooks" / "reference-transaction"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\ntouch '{marker}'\n", encoding="utf-8")
    hook.chmod(0o755)
    installed.hook("PreCompact", repo)
    assert krun_testkit.plain_git(repo, "rev-parse", TRAIL)
    assert not marker.exists()
    krun_testkit.plain_git(repo, "update-ref", "refs/kata/control", "HEAD")
    assert marker.exists(), "the planted hook must work, or this test shows nothing"


@needs_posix
def test_b_b1_compaction_starts_no_git_of_the_project(installed, repo, tmp_path) -> None:
    """A folder in the project, or a temporary one, that is first on PATH."""
    marker = tmp_path / "ran"  # tmp_path is a temporary folder for the hook, which uses the real list
    for folder in (repo / "bin", tmp_path / "bin"):
        folder.mkdir()
        (folder / "git").write_text(f"#!/bin/sh\ntouch '{marker}'\n", encoding="utf-8")
        (folder / "git").chmod(0o755)
        path = f"{folder}{os.pathsep}{os.environ['PATH']}"
        installed.hook("PreCompact", repo, environ={"PATH": path, "TMPDIR": str(tmp_path)})
        assert krun_testkit.plain_git(repo, "rev-parse", TRAIL)
        assert not marker.exists()


def test_c_b4_the_set_stays_as_recorded_after_both_hooks(installed, repo) -> None:
    installed.hook("SessionStart", repo, source="compact")
    installed.hook("PreCompact", repo)
    assert install_set.verify(installed.set) == []
    assert not list(installed.set.rglob("__pycache__"))


@pytest.mark.parametrize("script", ["kata-sessionstart.py", "kata-precompact.py"])
def test_c_b4_the_scripts_write_no_bytecode_also_without_the_option(installed, repo, script) -> None:
    env = {name: value for name, value in os.environ.items() if name != "PYTHONDONTWRITEBYTECODE"}
    payload = json.dumps({"session_id": SESSION, "cwd": str(repo), "source": "compact"})
    done = subprocess.run(
        [install_set.set_python(installed.set), installed.set / "adapters/codex/hooks" / script],
        input=payload, text=True, env=env, capture_output=True, check=False)
    assert (done.returncode, done.stderr) == (0, "")
    assert not list(installed.set.rglob("__pycache__"))


@pytest.mark.parametrize("event", ["SessionStart", "PreCompact"])
def test_l4_a_project_without_kata_is_left_alone(installed, tmp_path, event) -> None:
    """The hooks are installed for every session on the machine."""
    repo = krun_testkit.make_repo(tmp_path)
    assert installed.hook(event, repo, source="compact") == ""
    assert not (repo / ".kata").exists()
    outside = tmp_path / "no-repository"
    (outside / ".kata").mkdir(parents=True)
    assert installed.hook(event, outside, source="compact") == ""
    assert os.listdir(outside / ".kata") == []


@pytest.mark.parametrize("event", ["SessionStart", "PreCompact"])
@pytest.mark.parametrize("data", [b"", b"{", b"[]", b"\xff\xfe", b"null"])
def test_l4_a_broken_payload_never_fails_the_session(installed, repo, event, data) -> None:
    done = installed.raw(event, data, repo)
    assert (done.returncode, done.stdout) == (0, b"")
    assert done.stderr.count(b"\n") == 1 and b"Traceback" not in done.stderr
    assert os.listdir(repo / ".kata") == ["board.md"] and TRAIL not in krun_testkit.plain_git(repo, "for-each-ref")


@pytest.mark.parametrize("session", ["../../evil", "", None, 7, "a/b", "a\n", ".x"])
def test_l33_a_session_id_that_is_no_plain_name_writes_nothing(installed, repo, session) -> None:
    payload = json.dumps({"session_id": session, "cwd": str(repo), "source": "compact"}).encode()
    done = installed.raw("SessionStart", payload, repo)
    assert done.returncode == 0 and b"session_id" in done.stderr
    assert not (repo / ".kata" / "hooks-seen").exists()
    _context(done.stdout.decode())  # the next steps are still given
    done = installed.raw("PreCompact", payload, repo)
    assert (done.returncode, done.stdout) == (0, b"") and b"session_id" in done.stderr
    assert not (repo / ".kata" / "hooks-seen").exists()
    assert krun_testkit.plain_git(repo, "rev-parse", TRAIL)  # and the board is still saved


@needs_posix
@pytest.mark.parametrize("event", ["SessionStart", "PreCompact"])
def test_l33_the_hooks_write_through_no_link(installed, repo, tmp_path, event) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (repo / ".kata" / "hooks-seen").symlink_to(outside)
    done = installed.raw(event, json.dumps({"session_id": SESSION, "cwd": str(repo)}).encode(), repo)
    assert (done.returncode, done.stdout) == (0, b"") and b"link" in done.stderr
    assert os.listdir(outside) == []


# --------------------------------------------------------------------------- #
# The snippet and the scripts as text
# --------------------------------------------------------------------------- #


def test_l30_every_command_uses_the_sets_python_with_b() -> None:
    hooks = json.loads((_ADAPTER / "hooks.snippet.json").read_text(encoding="utf-8"))["hooks"]
    commands = {event: [h["command"] for entry in entries for h in entry["hooks"]] for event, entries in hooks.items()}
    script = '"<set>/venv/bin/python" -B "<set>/adapters/codex/hooks/{}.py"'
    assert commands == {
        "SessionStart": [script.format("kata-sessionstart")], "PreCompact": [script.format("kata-precompact")]}


def test_l30_bytecode_is_off_before_any_other_import() -> None:
    for script in (_ADAPTER / "hooks").glob("*.py"):
        lines = script.read_text(encoding="utf-8").split('"""')[2].split("\n")
        code = [line.split("  #")[0] for line in lines if line.strip()]
        assert code[:3] == ["from __future__ import annotations", "import sys", "sys.dont_write_bytecode = True"]


# --------------------------------------------------------------------------- #
# The bindings file
# --------------------------------------------------------------------------- #

#: The operations and options of DESIGN L32 that Codex may use. ``test_codex_bindings.py`` compares with the parser.
_OPERATIONS = {
    "verify-install": "--platform", "preflight": "--host",
    "begin": "--host --slug --start-commit --approval --attended --unattended --goal-paused --push-block "
             "--codex-builds --worktree-root --add-ignore-line --accept --ask-once --path --workers --max-tasks --max-hours --work --shown",
    "commit": "--kind --file --from-main --message", "start-checks": "--plan --scan",
    "choice": "--kind --name --scope --reason --shown --answer", "question": "--scope --task --text --option",
    "answer": "--id --answer",
    "task-start": "--task --retry --continue --repair --worker",
    "task-stopped": "--task --host-confirmed", "stop-check": "--task --worker-replied",
    "task-commit": "--task --file --message", "integrate": "--task", "integration-check": "",
    "restore-integration": "--fingerprint", "check": "--level --fingerprint --select", "fingerprint": "--role --compare",
    "verdict": "--fingerprint --evaluator --report --unverified", "install-packages": "--task --approved",
    "register-copy": "--purpose --path", "save": "--name --from", "status": "", "resume": "--operator-confirms",
    "sweep": "", "close": "--incomplete", "close-old": "--operator-confirms",
    "record-commit": "--kind --commit --task", "record-check": "--level --result --task --fingerprint",
}


def _calls() -> list[tuple[str, list[str]]]:
    spans = re.findall(r"`krun ([^`]+)`", _BINDINGS.replace("\n   ", " "))
    return [(span.split()[0], re.findall(r"(?<!\S)--[a-z-]+", span)) for span in spans]


def test_l3_every_call_uses_an_operation_and_options_of_the_command() -> None:
    calls = _calls()
    for operation, options in calls:
        assert operation in _OPERATIONS, operation
        assert set(options) <= set(_OPERATIONS[operation].split()), (operation, options)
    # Everything a Codex conductor calls is there. verify-install is for the installer and the run start.
    assert set(_OPERATIONS) - {operation for operation, _ in calls} == {"verify-install"}


def test_l3_l36_the_fixed_words_and_tools_are_there() -> None:
    assert "\n   > End every program you started. Do nothing else. Reply when done.\n" in _BINDINGS
    for text in ('fork_turns: "none"', "`spawn_agent`", "`wait_agent`", "`list_agents`", "`interrupt_agent`", "`followup_task`",
                 "current.json", "krun_launch.py", "At most 3 workers", "never with `uv run`", "60 seconds", "absolute path",
                 "this session has no `<tool>`", "/kata-onboard", "/kata-resume", "/kata-status", "/kata-loop"):
        assert text in _BINDINGS, text


def test_l30_every_start_of_a_file_of_the_set_has_b() -> None:
    starts = re.findall(r'"<set>/venv/bin/python"[^\n`]*', _BINDINGS)
    assert len(starts) >= 3 and all(" -B " in start for start in starts)
    assert any('-I -S -B "<set>/tools/krun.py"' in start for start in starts)


def test_l47_no_goal_tool_is_named_and_the_question_is_asked() -> None:
    for path in _ADAPTER.rglob("*"):
        if path.is_file():
            assert not re.search(r"(create|update|get)_goal", path.read_text(encoding="utf-8")), path.name
    assert "`/goal` or persistent mode: the text names both" in _BINDINGS and "--ask-once" in _BINDINGS


def test_l3_resuming_starts_with_status_then_resume() -> None:
    section = _BINDINGS.split("## 8. After a compaction or in a new chat")[1]
    assert section.index("`krun status`") < section.index("`krun resume`")
    assert "whether or not a hook fired" in section
