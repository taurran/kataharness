"""Who approves, in what scope, and the one question before a run (continuous-runs C2 to C6), called as the conductor does."""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
from krun_runkit import PLAN_PATH, plan_text
from krun_testkit import NOW, fake_codex, plain_git
from test_krun import (  # noqa: F401  (the fixtures of the command)
    FILES,
    MESSAGE,
    PROJECT,
    PYTEST,
    WORK,
    Answer,
    Fresh,
    fresh,
    installed,
    quiet_machine,
    refused_begin,
    session_record,
    write,
)

import codex_session
import krun_env
import krun_permission
from codex_session import Limits, SessionInfo, approval_status

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the stand-in for Codex is a shell script")

FULL = {"reviewer": "user", "mode": "danger-full-access", "policy": "never"}
SCOPE = {"approval": "full-access", "ask_once": "", "path": ("a.txt", "docs/"), "max_tasks": "4"}
OPEN = Limits(True)


def full(policy="never", mode="danger-full-access") -> SessionInfo:
    return SessionInfo("Codex Desktop", policy, "user", mode, "app", "allowed")


def launched(kit: Fresh, **changes) -> Answer:
    """Ask once, answer, and begin."""
    asked = kit.begin(**changes)
    assert (asked.exit, asked.code) == (3, "launch"), asked.text
    answer = kit.begin(**{**changes, "accept": "launch=yes, start it", "shown": asked.json["question"]["items"][0]})
    assert answer.exit == 0, answer.text
    return answer


# --------------------------------------------------------------------------- #
# One place judges the session (C2, C3)
# --------------------------------------------------------------------------- #


def test_c3_full_access_matches_only_when_everything_was_read():
    assert approval_status("full-access", True, full(), OPEN) == approval_status("full-access", False, full(), OPEN) == ("matches", [])


@pytest.mark.parametrize(("info", "limits", "required", "codes"), [
    (full(policy="on-request"), OPEN, False, ["approval-policy-differs"]),
    (full(mode="workspace-write"), OPEN, False, ["sandbox-mode-differs"]),
    (full(policy="unknown"), OPEN, False, ["full-access-not-read"]),
    (full(mode="unknown"), OPEN, False, ["full-access-not-read"]),
    (SessionInfo(), OPEN, False, ["full-access-not-read", "full-access-not-read"]),
    (full(), None, False, ["host-limits-not-read"]),
    (full(), Limits(), False, ["host-limits-not-read"]),
    (full(), Limits(True, ("sandbox mode danger-full-access",)), False, ["host-forbids"]),
    (full(), OPEN, True, ["sandbox-required"]),
])
def test_c3_everything_else_is_refused_and_names_a_way_that_works(info, limits, required, codes):
    status, problems = approval_status("full-access", True, info, limits, sandbox_required=required)
    assert status == "operator-stated" and [one.code for one in problems] == codes
    assert problems[-1].message.endswith(codex_session.SUPERVISED)


def test_c2_preflight_says_which_way_is_possible_before_anything_is_chosen(fresh):
    def ways(**settings) -> tuple[Answer, list]:
        answer = fresh.main("preflight", "--repo", str(fresh.repo), "--host", "codex", deps=session_record(fresh, **settings))
        assert answer.exit == 0
        return answer, [(way["approval"], way["attended"]) for way in answer.json["data"]["permissions"] if way["compatible"]]

    assert ways()[1] == [("automatic", True), ("automatic", False)]
    assert ways(reviewer="user")[1] == [("on-the-spot", True)]
    answer, possible = ways(**FULL)
    assert possible == [("full-access", True), ("full-access", False)]
    assert answer.json["data"]["stages"] == {"installed": True, "repoReady": True, "compatible": True, "authorized": False, "started": False, "completed": False}
    assert [way["reviewedBy"] for way in answer.json["data"]["permissions"] if way["compatible"]] == ["nobody", "nobody"]
    answer, possible = ways(policy="never")  # never asks, and has a sandbox: nothing fits
    write(fresh.repo / "kata.config", "{")
    assert ways()[0].json["data"]["stages"]["repoReady"] is False
    (fresh.repo / "kata.config").unlink()
    answer, possible = ways(policy="never")
    assert possible == [] and answer.json["data"]["stages"]["compatible"] is False
    assert answer.json["notes"][0].startswith("No run can start in this session as it is.") and "Approve for me" in answer.json["notes"][0]


@pytest.mark.parametrize(("said", "code"), [
    ('{"result": {"requirements": {"allowedApprovalPolicies": ["on-request"]}}}', "host-forbids"),
    ('{"result": {"requirements": {"allowedSandboxModes": ["read-only", "workspace-write"]}}}', "host-forbids"),
    ('{"result": {"requirements": {"allowedPermissionProfiles": {":workspace": true}}}}', "host-forbids"),
    ('{"error": {"code": -32601, "message": "unknown method"}}', "host-limits-not-read"),
    ('{"result": {}}', "host-limits-not-read"),
    ('{"result": {"requirements": {"allowedSandboxModes": "all"}}}', "host-limits-not-read"),
    ("not json", "host-limits-not-read"),
    (None, None),
    ('{"result": {"requirements": {"allowedApprovalPolicies": ["never", {"granular": {}}], "allowedPermissionProfiles": {":danger-full-access": true}}}}', None),
])
def test_c3_the_limits_of_the_organization_come_from_codex_itself(fresh, said, code):
    if said:
        write(fresh.fake / "limits.json", said)
    deps = session_record(fresh, **FULL)
    if code:
        refused_begin(fresh, code, deps=deps, **SCOPE)
    else:
        refused_begin(fresh, "launch", 3, deps=deps, **SCOPE)


def test_c3_a_codex_that_does_not_answer_is_stopped_and_counts_as_not_read(fresh, monkeypatch):
    monkeypatch.setattr(krun_permission, "LIMITS_WAIT", 0.3)
    program = write(fresh.top / "silent", "#!/bin/sh\nexec sleep 60\n", 0o755)
    assert krun_permission.read_limits(str(program), fresh.top, dict(os.environ), "posix") == Limits()
    held = write(fresh.top / "held", f"#!{sys.executable}\nimport subprocess, sys\nsubprocess.Popen(['sleep', '20'], start_new_session=True)\nsys.stdin.read()\n", 0o755)
    monkeypatch.setattr(krun_env, "STOP_WAIT", 0.3)
    before = time.monotonic()
    assert krun_permission.read_limits(str(held), fresh.top, dict(os.environ), "posix") == Limits() and time.monotonic() - before < 10
    assert krun_permission.read_limits(str(fresh.top / "absent"), fresh.top, dict(os.environ), "posix") == Limits()


def test_c3_full_access_is_not_taken_from_the_operators_word(fresh):
    refused_begin(fresh, "full-access-not-read", **SCOPE)  # there is no record of this session
    refused_begin(fresh, "approval-policy-differs", deps=session_record(fresh), **SCOPE)
    write(fresh.repo / "kata.config", json.dumps({"mode": "essential", "preflight": {"sandbox_required": True}}))
    refused_begin(fresh, "sandbox-required", deps=session_record(fresh, **FULL), **SCOPE)


def test_c3_claude_code_has_no_full_access(tmp_path, installed, capsys):  # noqa: F811
    refused_begin(Fresh(tmp_path, installed, capsys, host="claude"), "full-access-on-claude", **SCOPE)


# --------------------------------------------------------------------------- #
# One question (C4)
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("without", [{"ask_once": None}, {"path": None}, {"max_tasks": None}])
def test_c3_full_access_needs_one_decision_about_a_limited_scope(fresh, without):
    refused_begin(fresh, "full-access-needs-scope", deps=session_record(fresh, **FULL), **{**SCOPE, **without})


def test_c4_the_question_says_everything_and_one_answer_starts_the_run(fresh):
    deps = session_record(fresh, **FULL)
    write(fresh.common / "hooks" / "pre-push", "#!/bin/sh\nexec git lfs pre-push \"$@\"\n", 0o755)
    (fresh.repo / ".gitignore").write_text("x\n")
    plain_git(fresh.repo, "commit", "-q", "-a", "-m", "without .kata")
    fresh.head = plain_git(fresh.repo, "rev-parse", "HEAD")
    write(fresh.repo / "a.txt", "changed\n")
    given = {**SCOPE, "deps": deps, "goal_paused": None}
    asked = refused_begin(fresh, "launch", 3, **given)
    text, (shown,) = asked.json["question"]["text"], asked.json["question"]["items"]
    for part in (str(fresh.repo), fresh.head[:12], "nobody reviews anything and there is no sandbox", "approval policy never", "sandbox danger-full-access", "a.txt, docs/",
                 "anywhere on this machine", "At most 3 workers", "4 task starts", "until closeout", "Security scan", "commit hooks run", "its own pre-push hook",
                 ".kata/ to .gitignore", "1 changed", "/goal", "Asked each time", "a new dependency", "credentials", "publishing"):
        assert part in text, part
    assert "automatic reviewer" not in text
    refused_begin(fresh, "operator-stopped", accept="launch=Stop", shown=shown, **given)
    answer = fresh.begin(accept="launch=yes, start it", shown=shown, **given)
    assert answer.exit == 0, answer.text
    record = fresh.record
    assert record["beginAnswers"] == {"launch": "yes, start it"} and record["attended"] is True
    assert (record["approval"]["chosen"], record["approval"]["policy"], record["approval"]["status"]) == ("full-access", "never", "matches")
    assert record["scope"] == {"paths": ["a.txt", "docs/"], "workers": 3, "maxTasks": 4, "maxHours": None, "work": "code"}
    assert text in (fresh.dir / "launch.md").read_text() and "yes, start it" in (fresh.dir / "launch.md").read_text()
    assert "git lfs" in (fresh.common / "hooks" / "pre-push").read_text() and record["pushBlock"]["state"] == "unavailable"
    assert ".kata/" in (fresh.repo / ".gitignore").read_text() and (fresh.repo / "a.txt").read_text() == "changed\n"
    status = fresh.krun("status", deps=deps).json["data"]
    assert status["permission"]["fits"] and status["permission"]["reviewedBy"] == "nobody" and status["attended"] is True
    assert any("anywhere on this machine" in one for one in status["scope"]["advisory"])
    assert status["stages"] == {"installed": True, "repoReady": True, "compatible": True, "authorized": True, "started": True, "completed": False}


@pytest.mark.parametrize("change", [
    {"max_tasks": "5"}, {"path": "b.txt"}, {"attended": None, "unattended": ""}, {"push_block": "no"}, {"slug": "other"}, {"workers": "1"}, {"work": "documents"},
])
def test_c4_an_answer_counts_only_for_what_was_shown(fresh, change):
    deps = session_record(fresh, **FULL)
    shown, = refused_begin(fresh, "launch", 3, deps=deps, **SCOPE).json["question"]["items"]
    again = refused_begin(fresh, "launch", 3, deps=deps, **{**SCOPE, **change}, accept="launch=yes", shown=shown)
    assert again.json["question"]["items"] != [shown] and "does not count" in again.json["question"]["text"]
    refused_begin(fresh, "launch", 3, deps=deps, **SCOPE, accept="launch=yes")  # without what was shown


@pytest.mark.parametrize("answer", ["no", "No.", "stop.", "don\u2019t start", "please do not start it", "not yet", "I'd rather wait"])
def test_c4_words_that_refuse_start_nothing(fresh, answer):
    shown, = refused_begin(fresh, "launch", 3, ask_once="").json["question"]["items"]
    refused_begin(fresh, "operator-stopped", ask_once="", accept=f"launch={answer}", shown=shown)


@pytest.mark.parametrize("answer", ["yes", "Yes, but do not push", "ok", "Start it", "go, no stops", "looks good"])
def test_c4_a_yes_with_a_condition_is_a_yes(answer):
    assert not krun_permission.declines(answer)


def test_c4_one_answer_starts_one_run(fresh):
    deps = session_record(fresh, **FULL)
    shown, = refused_begin(fresh, "launch", 3, deps=deps, **SCOPE).json["question"]["items"]
    assert fresh.begin(deps=deps, **SCOPE, accept="launch=yes", shown=shown).exit == 0
    assert fresh.krun("close", deps=deps).exit == 0
    again = fresh.main("begin", *fresh.options(**SCOPE, accept="launch=yes", shown=shown), deps=deps)
    assert (again.exit, again.code) == (3, "launch")


def test_c4_the_commands_of_the_tests_are_shown_and_bound(fresh):
    write(fresh.repo / "kata.config", json.dumps({"testRunners": [PYTEST]}))
    asked = refused_begin(fresh, "launch", 3, ask_once="")
    assert "py: " in asked.json["question"]["text"] and "-m pytest" in asked.json["question"]["text"]
    write(fresh.repo / "kata.config", json.dumps({"testRunners": [{**PYTEST, "command": ["sh", "-c", "something else"]}]}))
    refused_begin(fresh, "launch", 3, ask_once="", accept="launch=yes", shown=asked.json["question"]["items"][0])


def test_c4_an_edit_in_between_does_not_ask_again(fresh):
    deps = session_record(fresh, **FULL)
    write(fresh.repo / "a.txt", "one\n")
    shown, = refused_begin(fresh, "launch", 3, deps=deps, **SCOPE).json["question"]["items"]
    write(fresh.repo / "INTENT.md", "# Intent\n")
    assert fresh.begin(deps=deps, **SCOPE, accept="launch=yes", shown=shown).exit == 0


@pytest.mark.parametrize("host", ["codex", "claude"])
def test_c4_the_one_question_works_for_the_older_ways_too(tmp_path, installed, capsys, host):  # noqa: F811
    kit = Fresh(tmp_path, installed, capsys, host=host)
    launched(kit, ask_once="", goal_paused=None)
    assert kit.record["approval"]["chosen"] == "automatic" and kit.record["pushBlock"]["state"] == "active"


def test_c4_a_boundary_that_the_operator_wanted_is_said(fresh):
    write(fresh.repo / "kata.config", json.dumps({"delivery": {"shape": "incremental", "boundary": "always-stop"}}))
    assert "stops after each sprint" in fresh.begin(ask_once="").json["question"]["text"]


def test_c4_full_access_with_on_request_still_goes_the_older_way(fresh):
    deps = session_record(fresh, mode="danger-full-access")
    assert refused_begin(fresh, "sandbox-mode", 3, deps=deps).json["question"]
    assert fresh.begin(deps=deps, accept="sandbox-mode=go on").exit == 0
    assert fresh.record["approval"]["chosen"] == "automatic"


@pytest.mark.parametrize("wrong", [{"workers": "4"}, {"workers": "0"}, {"max_tasks": "0"}, {"max_hours": "nan"}, {"max_hours": "inf"}])
def test_c5_wrong_numbers_are_refused(fresh, wrong):
    refused_begin(fresh, "bad-arguments", **wrong)


@pytest.mark.parametrize("path", ["../x", "/x", "*"])
def test_c5_a_path_lies_below_the_project(fresh, path):
    refused_begin(fresh, "plan-invalid", path=path)


# --------------------------------------------------------------------------- #
# The scope and the permission during the run (C5, C6)
# --------------------------------------------------------------------------- #

TWO = {"T1": {"ownership": ["app.py"], "verify": [{"runner": "py", "args": []}]}, "T2": {"ownership": ["lib/b.py"], "verify": [{"runner": "py", "args": []}]}}


class Going:
    """A run with Full Access that is ready for its first task."""

    def __init__(self, kit: Fresh, tasks=TWO, **changes) -> None:
        self.kit, self.deps = kit, session_record(kit, **FULL)
        write(kit.repo / "INTENT.md", "# Intent\n")
        write(kit.repo / "kata.config", json.dumps({"mode": "essential", "testRunners": [PYTEST]}))
        write(kit.repo / PLAN_PATH, plan_text(tasks))
        launched(kit, deps=self.deps, **{**SCOPE, "path": ("app.py", "lib/"), **changes})

    def frozen(self) -> Going:
        self("start-checks", "--plan", PLAN_PATH)
        self("commit", "--kind", "freeze", "--from-main", PLAN_PATH, *MESSAGE)
        return self

    def __call__(self, op: str, *argv: object, exit: int = 0, code: str | None = None) -> Answer:
        answer = self.kit.krun(op, *[str(part) for part in argv], deps=self.deps)
        assert (answer.exit, answer.code) == (exit, code), (op, answer.text)
        return answer


@pytest.fixture
def going(tmp_path, installed, capsys):  # noqa: F811
    def make(**changes) -> Going:
        return Going(Fresh(tmp_path, installed, capsys, files=PROJECT), **changes)
    return make


def test_c5_a_plan_outside_the_allowed_paths_is_refused(going):
    run = going(path="lib/")
    assert run("start-checks", "--plan", PLAN_PATH, exit=2, code="outside-scope").json["refusal"]["items"] == ["app.py"]


def test_c5_workers_and_starts_are_held_and_the_operator_can_add(going):
    run = going(workers="1", max_tasks="1").frozen()
    brief = run("task-start", "--task", "T1").json["data"]["scope"]
    assert brief["paths"] == ["app.py", "lib/"] and brief["advisory"] and "credentials" in brief["askedEachTime"]
    run("task-start", "--task", "T2", exit=2, code="budget-used")
    for wrong in ("tasks=1", "tasks=x", "hours=-1", "money=5", "tasks=nan"):
        run("choice", "--kind", "budget", "--name", wrong, "--answer", "yes", exit=2, code="bad-choice")
    run("choice", "--kind", "budget", "--name", "tasks=2", "--answer", "one more")
    run("choice", "--kind", "budget", "--name", "tasks=3", "--answer", "one more")
    run("task-start", "--task", "T2", exit=2, code="no-free-slot")
    run("task-stopped", "--task", "T1")
    run("task-start", "--task", "T2")
    assert run("status").json["data"]["scope"]["used"]["tasks"] == 2


def test_c5_a_repeat_and_a_continue_count(going):
    run = going(max_tasks="2").frozen()
    for more in ((), ("--continue",)):
        run("task-start", "--task", "T1", *more)
        run("task-stopped", "--task", "T1")
    assert run("status").json["data"]["scope"]["used"]["tasks"] == 2
    run("task-start", "--task", "T1", "--continue", exit=2, code="budget-used")


def test_c5_the_number_of_workers_holds_on_claude_code_too(tmp_path, installed, capsys):  # noqa: F811
    kit = Fresh(tmp_path, installed, capsys, host="claude", files=PROJECT)
    write(kit.repo / PLAN_PATH, plan_text(TWO))
    write(kit.repo / "kata.config", json.dumps({"testRunners": [PYTEST]}))
    launched(kit, ask_once="", workers="1", goal_paused=None)
    integration = Path(kit.record["integration"]["path"])
    write(integration / PLAN_PATH, plan_text(TWO))
    checked = kit.krun("start-checks", "--plan", PLAN_PATH)
    assert checked.exit == 0, checked.text
    plain_git(integration, "add", "-f", PLAN_PATH)
    plain_git(integration, "commit", "-q", "-m", f"freeze\n\nKata-Run: {kit.run_id}\nKata-Kind: freeze")
    assert kit.krun("record-commit", "--kind", "freeze", "--commit", plain_git(integration, "rev-parse", "HEAD")).exit == 0
    assert kit.krun("task-start", "--task", "T1").exit == 0
    assert kit.krun("task-start", "--task", "T2").code == "no-free-slot"


def test_c5_contracts_and_seeds_lie_in_the_paths_too(going):
    run = going()
    run("start-checks", "--plan", PLAN_PATH)
    integration = Path(run.kit.record["integration"]["path"])
    for name in ("other/package.json", "contracts/c/x.py", "lib/package.json"):
        write(integration / name, "{}\n")
    for name in ("other/package.json", "contracts/c/x.py"):
        run("commit", "--kind", "freeze", "--from-main", PLAN_PATH, "--file", name, *MESSAGE, exit=2, code="not-in-kind")
        (integration / name).unlink()
    run("commit", "--kind", "freeze", "--from-main", PLAN_PATH, "--file", "lib/package.json", *MESSAGE)


def test_c5_the_hours_are_held(going):
    run = going(max_tasks=None, max_hours="2").frozen()
    run.deps = replace(run.deps, now=lambda: NOW + timedelta(hours=2))
    assert "2 of 2 hours" in run("task-start", "--task", "T1", exit=2, code="budget-used").text
    run("choice", "--kind", "budget", "--name", "hours=3.5", "--answer", "go on")
    run("task-start", "--task", "T1")


def test_c6_a_changed_permission_stops_new_work_and_nothing_else(going):
    run = going().frozen()
    run("task-start", "--task", "T1")
    run.deps = session_record(run.kit)  # the operator switched to automatic review with a sandbox
    shown = run("status").json["data"]["permission"]["shown"]
    for op in (("task-start", "--task", "T2"), ("integration-check",), ("start-checks", "--plan", PLAN_PATH), ("check", "--level", "evaluation")):
        assert shown in run(*op, exit=2, code="permission-changed").text
    run("task-stopped", "--task", "T1")
    run("sweep")
    resumed = run("resume").json["data"]
    assert not resumed["permission"]["fits"] and "--kind permission" in resumed["next"][0]
    run("choice", "--kind", "permission", "--name", "full-access", "--shown", shown, "--answer", "yes", exit=2, code="needs-new-launch")
    run("choice", "--kind", "permission", "--name", "automatic", "--shown", "0" * 64, "--answer", "yes", exit=2, code="not-shown")
    run("choice", "--kind", "permission", "--name", "on-the-spot", "--shown", shown, "--answer", "yes", exit=2, code="approval-reviewer-differs")
    run("choice", "--kind", "permission", "--name", "automatic", "--shown", shown, "--answer", "yes, like this")
    assert (run.kit.record["approval"]["chosen"], run.kit.record["approval"]["sandboxMode"]) == ("automatic", "workspace-write")
    run("task-start", "--task", "T2")
    run.deps = session_record(run.kit, **FULL)  # and back: a run does not get Full Access again this way
    run("check", "--level", "evaluation", exit=2, code="permission-changed")


def test_c6_a_sandbox_that_was_opened_during_the_run_is_noticed(tmp_path, installed, capsys):  # noqa: F811
    kit = Fresh(tmp_path, installed, capsys, files=PROJECT)
    assert kit.begin(deps=session_record(kit)).exit == 0
    write(kit.repo / PLAN_PATH, plan_text(WORK))
    opened = session_record(kit, mode="danger-full-access")
    answer = kit.krun("start-checks", "--plan", PLAN_PATH, deps=opened)
    assert answer.code == "permission-changed" and answer.json["refusal"]["items"] == ["sandbox-opened"]
    shown = kit.krun("status", deps=opened).json["data"]["permission"]["shown"]
    assert kit.krun("choice", "--kind", "permission", "--name", "automatic", "--shown", shown, "--answer", "I know", deps=opened).exit == 0
    assert kit.krun("status", deps=opened).json["data"]["permission"]["fits"]


def test_c6_a_network_that_was_opened_during_the_run_is_noticed(tmp_path, installed, capsys):  # noqa: F811
    kit = Fresh(tmp_path, installed, capsys, files=PROJECT)
    deps = session_record(kit)
    assert kit.begin(deps=deps).exit == 0
    kit.edit(lambda record: record["approval"].update(network="allowed"))
    assert kit.krun("status", deps=deps).json["data"]["permission"]["fits"]
    kit.edit(lambda record: record["approval"].update(network="blocked"))
    path, = (kit.top / "codex" / "sessions").rglob("*.jsonl")
    write(path, path.read_text().replace('"type": "workspace-write"', '"type": "workspace-write", "network_access": true'))
    seen = kit.krun("status", deps=deps).json["data"]["permission"]
    assert [one["code"] for one in seen["problems"]] == ["network-opened"]
    assert kit.krun("choice", "--kind", "permission", "--name", "automatic", "--shown", seen["shown"], "--answer", "I opened it", deps=deps).exit == 0
    assert kit.krun("status", deps=deps).json["data"]["permission"]["fits"]


def test_c6_nobody_accepts_a_change_in_an_unattended_run(going):
    run = going(attended=None, unattended="").frozen()
    run("task-start", "--task", "T1")
    run.deps = session_record(run.kit)
    shown = run("status").json["data"]["permission"]["shown"]
    run("choice", "--kind", "permission", "--name", "automatic", "--shown", shown, "--answer", "yes", exit=2, code="unattended")
    run("choice", "--kind", "budget", "--name", "tasks=9", "--answer", "yes", exit=2, code="unattended")


def test_section_3_a_run_of_an_older_kata_goes_on(tmp_path, installed, capsys):  # noqa: F811
    kit = Fresh(tmp_path, installed, capsys, files=PROJECT)
    assert kit.begin().exit == 0
    kit.edit(lambda record: record.pop("scope"))
    write(kit.repo / PLAN_PATH, plan_text(WORK))
    write(kit.dir / "inputs" / "kata.config", json.dumps({"testRunners": [PYTEST]}))
    assert kit.krun("start-checks", "--plan", PLAN_PATH).exit == 0
    assert kit.krun("status").json["data"]["permission"]["fits"]
