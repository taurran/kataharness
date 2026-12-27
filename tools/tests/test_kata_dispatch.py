"""Tests for kata_dispatch.py — cross-model dispatch (N1 brief, N2 adapter, N3 result).

The dispatch chain is proven end-to-end with a STUB runner (no live Codex), exactly the
test seam DESIGN §7 names. The real subprocess runner is gated on the CLI being installed.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

import pytest

import kata_dispatch as kd
import kata_roles as kr
import krun_env

# BL-F01: build_brief now REQUIRES a plan_path and refuses to build against a plan that
# is not frozen (kata_restore.assert_frozen). These two fixtures let every OTHER test in
# this file — which is not itself testing the freeze gate — pass a plan that satisfies it
# without each test having to write its own PLAN.md.
_FROZEN_PLAN = Path(__file__).parent / "fixtures" / "frozen_plan" / "PLAN.md"
_DRAFT_PLAN = Path(__file__).parent / "fixtures" / "draft_plan" / "PLAN.md"


# ----- N1 build_brief -----
def test_build_brief_shape():
    b = kd.build_brief("t1", "validator", "codex", model="m", objective="check it",
                       result_path=".kata/dispatch/t1/RESULT.json", sandbox="read-only",
                       plan_path=_FROZEN_PLAN)
    assert b["taskId"] == "t1" and b["role"] == "validator" and b["platform"] == "codex"
    assert b["boundaries"]["sandbox"] == "read-only"
    assert b["resultPath"].endswith("RESULT.json")
    assert b["outputContract"] == "validator"


# ----- BL-F01: the freeze chokepoint -----
def test_build_brief_refuses_non_frozen_plan():
    """A draft (not-yet-frozen) plan must be refused — RAISE, never a degraded brief."""
    with pytest.raises(ValueError, match="not frozen"):
        kd.build_brief("t1", "validator", "codex", model="m", objective="o",
                       result_path="R", plan_path=_DRAFT_PLAN)


def test_build_brief_succeeds_on_frozen_plan():
    b = kd.build_brief("t1", "validator", "codex", model="m", objective="o",
                       result_path="R", plan_path=_FROZEN_PLAN)
    assert b["taskId"] == "t1"


def test_build_brief_plan_path_is_required_kwarg():
    """plan_path has NO default — an omitted plan silently bypassing the gate (D136) is
    exactly the posture this chokepoint exists to prevent."""
    with pytest.raises(TypeError, match="plan_path"):
        kd.build_brief("t1", "validator", "codex", model="m", objective="o", result_path="R")


def test_build_brief_delegates_freeze_check_to_kata_restore_assert_frozen(monkeypatch):
    """Proves build_brief's gate is kata_restore.assert_frozen itself (not a re-implementation
    that could silently drift from it) — patch assert_frozen and see build_brief call it."""
    calls = []

    def fake_assert_frozen(plan_path):
        calls.append(plan_path)

    monkeypatch.setattr(kd, "assert_frozen", fake_assert_frozen)
    kd.build_brief("t1", "validator", "codex", model="m", objective="o", result_path="R",
                   plan_path="whatever/PLAN.md")
    assert calls == ["whatever/PLAN.md"]


def test_build_brief_rejects_bad_role_and_sandbox():
    with pytest.raises(ValueError, match="unknown role"):
        kd.build_brief("t", "banana", "codex", model="m", objective="o", result_path="r", plan_path=_FROZEN_PLAN)
    with pytest.raises(ValueError, match="sandbox"):
        kd.build_brief("t", "coder", "codex", model="m", objective="o", result_path="r", sandbox="rw", plan_path=_FROZEN_PLAN)
    with pytest.raises(ValueError, match="required"):
        kd.build_brief("t", "coder", "codex", model="m", objective="", result_path="r", plan_path=_FROZEN_PLAN)


# ----- N2 codex_command -----
def test_codex_command_readonly():
    b = kd.build_brief("t1", "validator", "codex", model="gpt-5-codex", objective="o",
                       result_path="RESULT.json", sandbox="read-only", plan_path=_FROZEN_PLAN)
    cmd = kd.codex_command(b, "/wt")
    assert cmd[0:2] == ["codex", "exec"]
    assert "--sandbox" in cmd and cmd[cmd.index("--sandbox") + 1] == "read-only"
    assert cmd[cmd.index("--model") + 1] == "gpt-5-codex"
    assert cmd[cmd.index("-o") + 1] == "RESULT.json"   # capture final message to the result file
    assert "--output-schema" not in cmd                # not the result path (NIT-1 fix)


def test_codex_command_write_sandbox():
    b = kd.build_brief("t2", "coder", "codex", model="m", objective="o", result_path="R", sandbox="write", plan_path=_FROZEN_PLAN)
    cmd = kd.codex_command(b, "/wt")
    assert cmd[cmd.index("--sandbox") + 1] == "workspace-write"
    assert "do not write files" not in cmd[-1].casefold()


def test_codex_command_has_skip_git_repo_check():
    """codex-cli 0.142.3 refuses to run outside a trusted git dir without --skip-git-repo-check.

    The flag must be present and ordered exec → --skip-git-repo-check → --cd ...,
    while keeping exec/--cd/--sandbox/--model/-o/prompt intact.
    """
    b = kd.build_brief("t1", "validator", "codex", model="gpt-5-codex", objective="o",
                       result_path="RESULT.json", sandbox="read-only", plan_path=_FROZEN_PLAN)
    cmd = kd.codex_command(b, "/wt")
    assert "--skip-git-repo-check" in cmd
    # order: exec → skip-flag → cd
    assert cmd[0:3] == ["codex", "exec", "--skip-git-repo-check"]
    assert cmd.index("--skip-git-repo-check") < cmd.index("--cd")
    # everything else still intact
    assert cmd[cmd.index("--cd") + 1] == "/wt"
    assert cmd[cmd.index("--sandbox") + 1] == "read-only"
    assert cmd[cmd.index("--model") + 1] == "gpt-5-codex"
    assert cmd[cmd.index("-o") + 1] == "RESULT.json"
    assert cmd[-1] == kd._brief_prompt(b, capture="emit")


class _FakeProc:
    """A process start that is recorded, not made. ``ends`` is an exit code or an exception."""

    pid = 77

    def __init__(self, ends, seen):
        self.ends, self.seen = ends, seen

    def __call__(self, cmd, **kwargs):
        self.seen.update(kwargs, cmd=cmd)
        kwargs["stdout"].write("ok")
        kwargs["stderr"].write("warn: something")
        return self

    def wait(self, timeout=None):
        self.seen["timeout"] = timeout
        if isinstance(self.ends, BaseException):
            raise self.ends
        return self.ends


def test_subprocess_runner_closes_stdin(tmp_path, monkeypatch):
    """_subprocess_runner must pass stdin=DEVNULL so codex never blocks reading stdin.

    codex exec reads instructions from an open stdin and blocks until timeout otherwise
    (the live 120s-timeout finding). Capture the arguments of the process start.
    """
    captured = {}
    monkeypatch.setattr(kd.subprocess, "Popen", _FakeProc(0, captured))
    code, stdout, stderr, result_text = kd._subprocess_runner(["codex", "exec"], str(tmp_path), "RESULT.json", 600)
    assert captured.get("stdin") is subprocess.DEVNULL
    # existing behaviour preserved
    assert captured["cmd"] == ["codex", "exec"] and captured["cwd"] == str(tmp_path)
    assert not captured.get("shell")
    assert captured.get("timeout") == 600
    # the 4-tuple contract: stderr is CARRIED, not discarded (dispatch-stderr-fix D1)
    assert (code, stdout, stderr, result_text) == (0, "ok", "warn: something", "")


# ----- codex-host-parity L38: prompt, policy and process group -----
def _codex_brief(sandbox="write", model=None, **more):
    return kd.build_brief("t1", "coder", "codex", model=model, objective="o", result_path="RESULT.json",
                          sandbox=sandbox, plan_path=_FROZEN_PLAN, **more)


def _stand_in_codex(tmp_path, monkeypatch, body):
    """A program named ``codex`` that comes first on PATH. The real one is never started."""
    folder = tmp_path / "bin"
    folder.mkdir()
    program = folder / "codex"
    program.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    worktree = tmp_path / "wt"
    worktree.mkdir()
    return worktree


def _gone(pid):
    for _ in range(200):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.02)
    return False


_NO_POSIX = "Windows unverified"
posix_only = pytest.mark.skipif(os.name == "nt", reason=_NO_POSIX)
_GRANDCHILD = "sleep 60 & echo $! > pid; echo working; echo 'last words' >&2; "


def test_a3_18_write_prompt_policy_and_group_stop(tmp_path, monkeypatch):
    brief = _codex_brief(owned_files=["src/a.py", "src/b.py"])
    prompt = kd._brief_prompt(brief)
    assert kd.codex_command(brief, "/wt") == [
        "codex", "exec", "--skip-git-repo-check", "--cd", "/wt", "--sandbox", "workspace-write",
        "-c", 'approval_policy="never"', "-o", "RESULT.json", prompt,
    ]
    lines = prompt.split("\n")
    assert "You may only modify: src/a.py, src/b.py" in lines
    assert any(line.startswith("Do not commit.") for line in lines)
    assert lines[-1] == "Emit that JSON object as your FINAL message; it is captured automatically."
    assert "do not write files" not in prompt.casefold()

    if os.name == "nt":
        pytest.skip(_NO_POSIX)
    worktree = _stand_in_codex(tmp_path, monkeypatch, _GRANDCHILD + "wait")
    began = time.monotonic()
    result = kd.dispatch(brief, str(worktree), timeout=1)
    assert time.monotonic() - began < 20
    assert result["status"] == "timeout" and result["payload"] == {"stderr": "last words\n"}
    assert _gone(int((worktree / "pid").read_text()))


@posix_only
def test_a3_18_failed_worker_leaves_no_grandchild_and_is_not_waited_for(tmp_path, monkeypatch):
    """The grandchild holds the worker's output open; the failure is still seen at once, as a failure."""
    worktree = _stand_in_codex(tmp_path, monkeypatch, _GRANDCHILD + "exit 3")
    began = time.monotonic()
    result = kd.dispatch(_codex_brief(), str(worktree), timeout=40)
    assert time.monotonic() - began < 20
    assert result["status"] == "failed" and result["raw"] == "working\n"
    assert result["payload"] == {"error": "worker exited 3", "stderr": "last words\n"}
    assert _gone(int((worktree / "pid").read_text()))


@posix_only
def test_a3_18_worker_that_succeeds_returns_its_result(tmp_path, monkeypatch):
    """The whole chain with a stand-in program that writes to the path after ``-o``."""
    body = 'while [ "$1" != "-o" ]; do shift; done; printf \'{"done": true}\' > "$2"; echo ready; printf \'\\377\''
    worktree = _stand_in_codex(tmp_path, monkeypatch, body)
    result = kd.dispatch(_codex_brief(), str(worktree), timeout=40)
    assert result["status"] == "completed" and result["payload"] == {"done": True}
    assert result["raw"] == "ready\n\ufffd"  # a byte that is not text does not lose the result
    assert "modelNote" not in result


def test_a3_18_group_is_stopped_on_timeout_failure_and_interruption_only(tmp_path, monkeypatch):
    stopped = []
    monkeypatch.setattr(kd, "stop_group", lambda proc, os_name: stopped.append((proc.pid, os_name)))

    def run(ends):
        monkeypatch.setattr(kd.subprocess, "Popen", _FakeProc(ends, {}))
        return kd._subprocess_runner(["codex"], str(tmp_path), "R", 5)

    assert run(0)[0] == 0 and stopped == []
    assert run(3)[:3] == (3, "ok", "warn: something") and stopped == [(77, os.name)]
    with pytest.raises(subprocess.TimeoutExpired) as late:
        run(subprocess.TimeoutExpired(["codex"], 5))
    assert (late.value.output, late.value.stderr) == ("ok", "warn: something") and len(stopped) == 2
    with pytest.raises(KeyboardInterrupt):  # Ctrl-C no longer reaches a worker in its own group
        run(KeyboardInterrupt())
    assert len(stopped) == 3


def test_a3_18_windows_start_and_stop_commands(tmp_path, monkeypatch):
    started, calls = {}, []
    monkeypatch.setattr(kd.subprocess, "Popen", _FakeProc(1, started))
    monkeypatch.setattr(krun_env.subprocess, "run", lambda argv, **more: calls.append(argv))
    assert kd._subprocess_runner(["codex"], str(tmp_path), "R", 5, os_name="nt")[0] == 1
    assert started["creationflags"] == 0x200 and "start_new_session" not in started
    (argv,) = calls
    assert argv[0].lower().endswith(r"\system32\taskkill.exe") and argv[1:] == ["/T", "/F", "/PID", "77"]
    started.clear()
    monkeypatch.setattr(kd, "stop_group", lambda proc, os_name: None)
    kd._subprocess_runner(["codex"], str(tmp_path), "R", 5, os_name="posix")
    assert started["start_new_session"] is True and "creationflags" not in started


def test_a3_18_read_only_brief_keeps_its_sentence_and_gets_the_policy():
    brief = _codex_brief(sandbox="read-only", model="gpt-5-codex")
    cmd = kd.codex_command(brief, "/wt")
    assert cmd[5:12] == ["--sandbox", "read-only", "-c", 'approval_policy="never"', "--model", "gpt-5-codex", "-o"]
    assert cmd[-1].endswith(
        "\nEmit that JSON object as your FINAL message — it is captured automatically; do not write files."
    )
    assert "commit" not in cmd[-1] and "You may only modify" not in cmd[-1]


def test_a3_18_write_brief_without_a_file_list_still_names_the_limit():
    assert "You may only modify the files that the objective names." in kd._brief_prompt(_codex_brief()).split("\n")


def test_kiro_prompt_is_the_same_for_both_sandboxes():
    """L38 changes Codex workers only."""
    prompts = {
        kd._brief_prompt(_codex_brief(sandbox=sandbox), capture="write") for sandbox in ("write", "read-only")
    }
    (prompt,) = prompts
    assert "commit" not in prompt and prompt.endswith("Write that JSON object to the file `RESULT.json`.")


# ----- codex-host-parity L39: models on Codex -----
@pytest.mark.parametrize("model", [None, "", "  "])
def test_l39_no_model_means_no_model_option(model):
    cmd = kd.codex_command(_codex_brief(model=model), "/wt")
    assert "--model" not in cmd and None not in cmd and "" not in cmd


@pytest.mark.parametrize("token", ["anchor", "anchor-1", "anchor-2"])
def test_l39_relative_setting_is_ignored_and_reported(token):
    seen = []

    def runner(cmd, cwd, result_path, timeout):
        seen.extend(cmd)
        return 0, "ok", "", json.dumps({"done": True})
    result = kd.dispatch(_codex_brief(model=token), "/wt", runner=runner)
    assert "--model" not in seen and token not in seen
    assert result["status"] == "completed" and result["model"] is None
    assert token in result["modelNote"] and "ignored" in result["modelNote"]


def test_l39_the_note_also_survives_a_failed_worker():
    result = kd.dispatch(_codex_brief(model="anchor-1"), "/wt", runner=_stub_runner({}, exit_code=2))
    assert result["status"] == "failed" and "anchor-1" in result["modelNote"]


@pytest.mark.parametrize("model", ["claude-opus-5", "us.anthropic.claude-opus-4-1-20250805", "opus", " Sonnet "])
def test_l39_claude_model_on_codex_is_an_error_and_starts_nothing(model):
    def runner(*args):
        raise AssertionError("started")
    with pytest.raises(ValueError, match="Claude model"):
        kd.dispatch(_codex_brief(model=model), "/wt", runner=runner)


@pytest.mark.parametrize("model", ["gpt-5-codex", "some-future-name"])
def test_l39_any_other_name_is_passed_on(model):
    cmd = kd.codex_command(_codex_brief(model=model), "/wt")
    assert cmd[cmd.index("--model") + 1] == model
    result = kd.dispatch(_codex_brief(model=model), "/wt", runner=_stub_runner({"done": True}))
    assert result["model"] == model and "modelNote" not in result


def test_l39_the_rule_is_for_codex_only():
    brief = kd.build_brief("t", "researcher", "kiro", model="anchor-1", objective="o", result_path="R",
                           plan_path=_FROZEN_PLAN)
    result = kd.dispatch(brief, "/wt", runner=_stub_runner({"claim": "x", "source": "s"}))
    assert result["model"] == "anchor-1" and "modelNote" not in result


# ----- N3 normalize / build_result -----
def test_normalize_validator():
    payload = kd.normalize("validator", json.dumps({"verdict": "hold", "findings": [{"t": "x"}]}))
    assert payload["verdict"] == "hold" and len(payload["findings"]) == 1


def test_normalize_validator_missing_verdict_raises():
    with pytest.raises(ValueError, match="verdict"):
        kd.normalize("validator", json.dumps({"findings": []}))


def test_normalize_evaluator():
    payload = kd.normalize("evaluator", json.dumps({"score": 0.4, "decision": "reroll", "reason": "weak"}))
    assert payload["decision"] == "reroll" and payload["score"] == 0.4


def test_build_result_rejects_bad_status():
    with pytest.raises(ValueError, match="status"):
        kd.build_result("t", "validator", "codex", "m", "bogus", {})


# ----- N2 dispatch with a STUB runner -----
def _stub_runner(result_obj, exit_code=0, stdout="ok", stderr=""):
    """A runner that simulates a worker writing `result_obj` as its result file."""
    def run(cmd, cwd, result_path, timeout):
        return exit_code, stdout, stderr, json.dumps(result_obj)
    return run


def test_dispatch_success_validator():
    b = kd.build_brief("t1", "validator", "codex", model="m", objective="o", result_path="R", plan_path=_FROZEN_PLAN)
    res = kd.dispatch(b, "/wt", runner=_stub_runner({"verdict": "ship", "findings": []}))
    assert res["status"] == "completed"
    assert res["payload"]["verdict"] == "ship"


def test_dispatch_nonzero_exit_is_failed():
    b = kd.build_brief("t1", "validator", "codex", model="m", objective="o", result_path="R", plan_path=_FROZEN_PLAN)
    res = kd.dispatch(b, "/wt", runner=_stub_runner({}, exit_code=2))
    assert res["status"] == "failed"


def test_dispatch_unparseable_result_is_failed():
    def bad_runner(cmd, cwd, result_path, timeout):
        return 0, "ok", "", "not json{{"
    b = kd.build_brief("t1", "validator", "codex", model="m", objective="o", result_path="R", plan_path=_FROZEN_PLAN)
    res = kd.dispatch(b, "/wt", runner=bad_runner)
    assert res["status"] == "failed"


def test_dispatch_timeout():
    import subprocess

    def timeout_runner(cmd, cwd, result_path, timeout):
        raise subprocess.TimeoutExpired(cmd, timeout)
    b = kd.build_brief("t1", "validator", "codex", model="m", objective="o", result_path="R", plan_path=_FROZEN_PLAN)
    res = kd.dispatch(b, "/wt", runner=timeout_runner)
    assert res["status"] == "timeout"


def test_dispatch_non_object_result_is_failed_not_crash():
    # valid JSON but a top-level ARRAY must fail gracefully, not raise (D98 MAJOR-1 fix)
    def array_runner(cmd, cwd, result_path, timeout):
        return 0, "ok", "", "[1, 2, 3]"
    b = kd.build_brief("t1", "validator", "codex", model="m", objective="o", result_path="R", plan_path=_FROZEN_PLAN)
    res = kd.dispatch(b, "/wt", runner=array_runner)
    assert res["status"] == "failed"
    assert "error" in res["payload"]


def test_build_brief_rejects_traversal_result_path():
    with pytest.raises(ValueError, match="'\\.\\.'"):
        kd.build_brief("t", "validator", "codex", model="m", objective="o",
                       result_path="../../etc/evil.json", plan_path=_FROZEN_PLAN)


def test_safe_result_path_under_cwd(tmp_path):
    rp = kd._safe_result_path("sub/RESULT.json", str(tmp_path))
    assert str(rp).startswith(str(tmp_path.resolve()))


def test_safe_result_path_rejects_escape(tmp_path):
    with pytest.raises(ValueError):
        kd._safe_result_path("../escape.json", str(tmp_path))


def test_dispatch_unroutable_platform_fails_gracefully():
    # a confirmed-but-undispatchable platform must FAIL, not crash the loop (red-team F3)
    # "cursor" is deferred (L-MP1 / PLAN.md); "kiro" is now routable so is no longer the example
    b = kd.build_brief("t1", "validator", "cursor", model="m", objective="o", result_path="R", plan_path=_FROZEN_PLAN)
    res = kd.dispatch(b, "/wt", runner=_stub_runner({}))
    assert res["status"] == "failed"
    assert "no dispatch adapter" in res["payload"]["error"]


def test_dispatch_empty_result_researcher_is_failed():
    # empty result must default-FAIL for researcher (red-team F1), not report a None-filled "completed"
    def empty_runner(cmd, cwd, result_path, timeout):
        return 0, "ok", "", ""
    b = kd.build_brief("t1", "researcher", "codex", model="m", objective="o", result_path="R", plan_path=_FROZEN_PLAN)
    res = kd.dispatch(b, "/wt", runner=empty_runner)
    assert res["status"] == "failed"


def test_dispatch_empty_result_coder_is_failed():
    def empty_runner(cmd, cwd, result_path, timeout):
        return 0, "ok", "", "{}"
    b = kd.build_brief("t1", "coder", "codex", model="m", objective="o", result_path="R", sandbox="write", plan_path=_FROZEN_PLAN)
    res = kd.dispatch(b, "/wt", runner=empty_runner)
    assert res["status"] == "failed"


def test_normalize_researcher_requires_claim():
    payload = kd.normalize(
        "researcher", json.dumps({"claim": "x", "source": "doc:1", "groundsToPlan": "y"})
    )
    assert payload["claim"] == "x"
    with pytest.raises(ValueError, match="claim"):
        kd.normalize("researcher", json.dumps({"source": "s"}))


def test_normalize_researcher_rejects_ungrounded_claim():
    # Q-13: a claim without a source citation is an ungrounded claim — not a finding.
    # It must be rejected (default-FAIL), never flow in as a completed result.
    with pytest.raises(ValueError, match="ungrounded|source"):
        kd.normalize("researcher", json.dumps({"claim": "the sky is green", "groundsToPlan": "y"}))
    with pytest.raises(ValueError, match="ungrounded|source"):
        kd.normalize("researcher", json.dumps({"claim": "x", "source": "  "}))


def test_normalize_evaluator_score_range():
    kd.normalize("evaluator", json.dumps({"score": 0.5, "decision": "accept"}))  # ok
    with pytest.raises(ValueError, match="score"):
        kd.normalize("evaluator", json.dumps({"score": "banana", "decision": "accept"}))
    with pytest.raises(ValueError, match="score"):
        kd.normalize("evaluator", json.dumps({"score": 1.5, "decision": "accept"}))


def test_build_brief_rejects_absolute_result_path():
    with pytest.raises(ValueError, match="worktree-relative"):
        kd.build_brief("t", "validator", "codex", model="m", objective="o", result_path="/etc/evil.json", plan_path=_FROZEN_PLAN)


def test_brief_prompt_conveys_inputs_and_ownership():
    b = kd.build_brief("t", "coder", "codex", model="m", objective="do it", result_path="R",
                       inputs=["a.py"], owned_files=["b.py"], sandbox="write", plan_path=_FROZEN_PLAN)
    prompt = kd._brief_prompt(b)
    assert "a.py" in prompt and "b.py" in prompt
    assert "do not write files" not in prompt.casefold()


# ----- Slice C: kiro dispatch adapter (MAJOR-1 + kiro_command) -----

def test_brief_prompt_capture_emit_unchanged():
    """codex path (capture="emit"): unchanged wording — still says 'do not write files'."""
    b = kd.build_brief("t", "researcher", "codex", model="m", objective="research it",
                       result_path="RESULT.json", plan_path=_FROZEN_PLAN)
    prompt = kd._brief_prompt(b, capture="emit")
    assert "do not write files" in prompt.casefold()
    assert "RESULT.json" not in prompt or "Write" not in prompt  # no write-to-file instruction


def test_brief_prompt_capture_write_contains_result_path():
    """kiro path (capture="write"): prompt instructs the worker to WRITE resultPath itself.

    MAJOR-1 regression guard: kiro has no -o capture (DESIGN §4 N2); the worker must write.
    """
    b = kd.build_brief("t", "researcher", "kiro", model="m", objective="research it",
                       result_path="RESULT.json", plan_path=_FROZEN_PLAN)
    prompt = kd._brief_prompt(b, capture="write")
    # must contain the file-write instruction …
    assert "Write" in prompt
    assert "RESULT.json" in prompt
    # … and must NOT contain the emit/no-write instruction
    assert "do not write files" not in prompt.casefold()
    assert "emit" not in prompt.casefold()


def test_kiro_command_argv_shape():
    """kiro_command returns the documented kiro-cli headless argv (DESIGN §4 N2)."""
    b = kd.build_brief("t", "researcher", "kiro", model="m", objective="research it",
                       result_path="RESULT.json", plan_path=_FROZEN_PLAN)
    cmd = kd.kiro_command(b, "/wt")
    assert isinstance(cmd, list)
    assert cmd[0] == "kiro-cli"
    assert cmd[1] == "chat"
    assert "--no-interactive" in cmd
    assert "--agent" in cmd
    assert cmd[cmd.index("--agent") + 1] == "researcher"
    # prompt (last arg) must contain the write-to-file instruction, not the emit instruction
    prompt = cmd[-1]
    assert "Write" in prompt and "RESULT.json" in prompt
    assert "do not write files" not in prompt.casefold()


def test_dispatch_researcher_on_kiro_returns_completed_envelope(tmp_path):
    """End-to-end: kiro brief → dispatch(stub) → completed envelope with researcher payload.

    Mirrors test_end_to_end_validator_on_codex for the kiro/researcher path (Slice C acceptance).
    The stub runner simulates a kiro worker that wrote resultPath itself (no -o capture).
    """
    b = kd.build_brief(
        "t-kiro-1", "researcher", "kiro", model="m",
        objective="Research the topic.",
        result_path="RESULT.json",
        acceptance="Return claim + groundsToPlan.",
        plan_path=_FROZEN_PLAN,
    )
    kiro_output = {
        "claim": "kiro proved it",
        "source": "https://example.com",
        "confidence": 0.9,
        "groundsToPlan": "Use approach X.",
    }
    result = kd.dispatch(b, str(tmp_path), runner=_stub_runner(kiro_output, stdout="kiro done"))
    assert result["status"] == "completed"
    assert result["platform"] == "kiro"
    # normalized researcher payload shape
    assert result["payload"]["claim"] == "kiro proved it"
    assert result["payload"]["source"] == "https://example.com"
    assert result["payload"]["confidence"] == 0.9
    assert result["payload"]["groundsToPlan"] == "Use approach X."


# ----- dispatch-stderr-fix: the provider error signal survives failure (GRILL-LEDGER D1-D3) -----

def test_dispatch_failed_carries_stderr():
    """exit != 0: the provider error text on stderr rides the failure payload (D3)."""
    b = kd.build_brief("t1", "validator", "codex", model="m", objective="o", result_path="R", plan_path=_FROZEN_PLAN)
    res = kd.dispatch(b, "/wt", runner=_stub_runner({}, exit_code=1, stderr="429 Too Many Requests: rate limit"))
    assert res["status"] == "failed"
    assert res["payload"]["error"] == "worker exited 1"
    assert res["payload"]["stderr"] == "429 Too Many Requests: rate limit"
    assert res["raw"] == "ok"  # raw keeps stdout-only semantics


def test_dispatch_failed_empty_stderr_adds_no_key():
    """Empty stderr => no key added; the failure payload stays minimal (D2 edge)."""
    b = kd.build_brief("t1", "validator", "codex", model="m", objective="o", result_path="R", plan_path=_FROZEN_PLAN)
    res = kd.dispatch(b, "/wt", runner=_stub_runner({}, exit_code=2))
    assert res["status"] == "failed"
    assert "stderr" not in res["payload"]


def test_dispatch_success_envelope_has_no_stderr_key():
    """completed envelope is byte-unchanged: stderr never rides success (D3 / AC#4)."""
    b = kd.build_brief("t1", "validator", "codex", model="m", objective="o", result_path="R", plan_path=_FROZEN_PLAN)
    res = kd.dispatch(b, "/wt", runner=_stub_runner({"verdict": "ship", "findings": []},
                                                    stderr="warning: noise on stderr"))
    assert res["status"] == "completed"
    assert "stderr" not in res["payload"]
    assert res["payload"] == {"verdict": "ship", "findings": []}


def test_dispatch_unparseable_result_carries_stderr():
    """exit 0 but garbage result file: stderr may explain why — it rides the payload (D3)."""
    def bad_runner(cmd, cwd, result_path, timeout):
        return 0, "ok", "worker crashed mid-write", "not json{{"
    b = kd.build_brief("t1", "validator", "codex", model="m", objective="o", result_path="R", plan_path=_FROZEN_PLAN)
    res = kd.dispatch(b, "/wt", runner=bad_runner)
    assert res["status"] == "failed"
    assert "unparseable result" in res["payload"]["error"]
    assert res["payload"]["stderr"] == "worker crashed mid-write"


def test_dispatch_timeout_carries_captured_stderr_str_and_bytes():
    """TimeoutExpired's captured-so-far stderr rides the timeout envelope; bytes decoded (D3)."""
    import subprocess

    for stderr_val, expected in [
        ("quota exhausted; upgrade at https://x", "quota exhausted; upgrade at https://x"),
        (b"quota exhausted (bytes form)", "quota exhausted (bytes form)"),
    ]:
        def timeout_runner(cmd, cwd, result_path, timeout, _s=stderr_val):
            exc = subprocess.TimeoutExpired(cmd, timeout)
            exc.stderr = _s
            raise exc
        b = kd.build_brief("t1", "validator", "codex", model="m", objective="o", result_path="R", plan_path=_FROZEN_PLAN)
        res = kd.dispatch(b, "/wt", runner=timeout_runner)
        assert res["status"] == "timeout"
        assert res["payload"]["stderr"] == expected


def test_dispatch_timeout_without_stderr_stays_minimal():
    """A TimeoutExpired with no captured stderr => empty payload, exactly as before (D3 edge)."""
    import subprocess

    def timeout_runner(cmd, cwd, result_path, timeout):
        raise subprocess.TimeoutExpired(cmd, timeout)
    b = kd.build_brief("t1", "validator", "codex", model="m", objective="o", result_path="R", plan_path=_FROZEN_PLAN)
    res = kd.dispatch(b, "/wt", runner=timeout_runner)
    assert res["status"] == "timeout"
    assert res["payload"] == {}


def test_stderr_tail_cap_boundary():
    """Deterministic tail cap: exactly-cap => untouched, no marker; over-cap => marker + LAST chars (D2)."""
    exact = "x" * kd._STDERR_TAIL_CHARS
    assert kd._stderr_tail(exact) == exact  # no marker at exactly the cap
    over = "HEAD-" + ("y" * kd._STDERR_TAIL_CHARS) + "-TAIL"
    capped = kd._stderr_tail(over)
    assert capped.startswith(kd._STDERR_TRUNCATION_MARKER)
    assert capped.endswith("-TAIL")                      # the END survives (provider text lives there)
    assert "HEAD-" not in capped                          # the head is what gets dropped
    assert len(capped) == len(kd._STDERR_TRUNCATION_MARKER) + kd._STDERR_TAIL_CHARS
    assert kd._stderr_tail(None) == ""                    # None-safe
    assert kd._stderr_tail(b"\xff\xfebytes") != ""        # undecodable bytes never raise (errors=replace)


def test_dispatch_failed_oversized_stderr_is_tail_capped():
    """The cap is applied AT DISPATCH — a runner returning megabytes cannot bloat the envelope (D2)."""
    huge = ("z" * 10_000) + "\nFINAL: 429 rate limited"
    b = kd.build_brief("t1", "validator", "codex", model="m", objective="o", result_path="R", plan_path=_FROZEN_PLAN)
    res = kd.dispatch(b, "/wt", runner=_stub_runner({}, exit_code=1, stderr=huge))
    got = res["payload"]["stderr"]
    assert got.startswith(kd._STDERR_TRUNCATION_MARKER)
    assert got.endswith("FINAL: 429 rate limited")
    assert len(got) == len(kd._STDERR_TRUNCATION_MARKER) + kd._STDERR_TAIL_CHARS


# ----- dispatch-authoring: design-author / plan-author normalize() branches (DESIGN §4.3, T1) -----

def test_normalize_design_author():
    payload = kd.normalize("design-author", json.dumps({"designPath": "DESIGN.md", "verdict": "ready"}))
    assert payload == {"designPath": "DESIGN.md", "verdict": "ready", "deviations": []}


def test_normalize_design_author_missing_designpath_raises():
    with pytest.raises(ValueError, match="designPath"):
        kd.normalize("design-author", json.dumps({"verdict": "ready"}))


def test_normalize_design_author_bad_verdict_raises():
    with pytest.raises(ValueError, match="verdict"):
        kd.normalize("design-author", json.dumps({"designPath": "x", "verdict": "sideways"}))


def test_normalize_design_author_preserves_deviations():
    payload = kd.normalize(
        "design-author",
        json.dumps({"designPath": "DESIGN.md", "verdict": "needs-rework", "deviations": ["extrapolated X"]}),
    )
    assert payload["deviations"] == ["extrapolated X"]


def test_normalize_plan_author():
    payload = kd.normalize("plan-author", json.dumps({"planPath": "PLAN.md", "verdict": "ready"}))
    assert payload == {"planPath": "PLAN.md", "verdict": "ready", "deviations": []}


def test_normalize_plan_author_missing_planpath_raises():
    with pytest.raises(ValueError, match="planPath"):
        kd.normalize("plan-author", json.dumps({"verdict": "ready"}))


def test_normalize_plan_author_bad_verdict_raises():
    with pytest.raises(ValueError, match="verdict"):
        kd.normalize("plan-author", json.dumps({"planPath": "x", "verdict": "sideways"}))


def test_build_brief_design_author_write_sandbox():
    b = kd.build_brief("t1", "design-author", "claude", model="m", objective="o",
                       result_path="R", sandbox="write", plan_path=_FROZEN_PLAN)
    assert b["role"] == "design-author"
    assert b["boundaries"]["sandbox"] == "write"


def test_build_brief_plan_author_write_sandbox():
    b = kd.build_brief("t1", "plan-author", "claude", model="m", objective="o",
                       result_path="R", sandbox="write", plan_path=_FROZEN_PLAN)
    assert b["role"] == "plan-author"
    assert b["boundaries"]["sandbox"] == "write"


# ----- THE END-TO-END PROOF: roles -> brief -> dispatch(stub) -> normalized verdict -----
def test_end_to_end_validator_on_codex(tmp_path):
    # 1) routing config: validator -> codex (confirmed)
    resolved = kr.resolve_roles({"validator": {"platform": "codex", "model": "gpt-5-codex"}}, ["codex"])
    assert resolved["validator"]["platform"] == "codex"
    assert kr.is_multimodal(resolved) is True

    # 2) build the cross-model brief for a validator task
    assign = resolved["validator"]
    brief = kd.build_brief(
        "t-007", "validator", assign["platform"], model=assign["model"],
        objective="Adversarially validate the diff in this worktree.",
        result_path="RESULT.json", sandbox="read-only",
        acceptance="Return verdict ship|hold with findings.",
        plan_path=_FROZEN_PLAN,
    )

    # 3) dispatch with a stub Codex that returns a HOLD verdict (the worker's structured output)
    codex_output = {"verdict": "hold", "findings": [{"severity": "MAJOR", "note": "unguarded path"}]}
    result = kd.dispatch(brief, str(tmp_path), runner=_stub_runner(codex_output, stdout="codex done"))

    # 4) the normalized envelope: dispatch succeeded, validator verdict came back
    assert result["status"] == "completed"        # dispatch outcome
    assert result["platform"] == "codex"
    assert result["payload"]["verdict"] == "hold"  # the role verdict (distinct axis)
    assert result["payload"]["findings"][0]["severity"] == "MAJOR"
