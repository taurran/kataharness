"""What decides about Full Access, without a stand-in for Codex, so that it runs on Windows too (continuous-runs C3, C4)."""
from __future__ import annotations

import json
import os
import sys
import time

import pytest

import codex_session
import krun_env
import krun_permission
from codex_session import Limits, SessionInfo, approval_status

OPEN = Limits(True)


def full(policy="never", mode="danger-full-access") -> SessionInfo:
    return SessionInfo("Codex Desktop", policy, "user", mode, "app", "allowed")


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


@pytest.mark.parametrize("answer", ["yes", "Yes, but do not push", "ok", "Start it", "go, no stops", "looks good", "Do it, don\u2019t stop", "please start, no push", "1", "Yes, start it."])
def test_c4_a_yes_with_a_condition_is_a_yes(answer):
    assert krun_permission.reads_as(answer) == "yes"


@pytest.mark.parametrize(("requirements", "forbids"), [
    (None, 0), ({}, 0), ({"allowedApprovalPolicies": ["on-request"]}, 1), ({"allowedSandboxModes": ["read-only"], "allowedApprovalPolicies": []}, 2),
    ({"allowedPermissionProfiles": {":danger-full-access": False}}, 1), ({"allowedPermissionProfiles": {":danger-full-access": True}}, 0),
])
def test_c3_the_limits_are_read_from_the_answer(requirements, forbids):
    found = krun_permission._limits({"requirements": requirements})
    assert found.read and len(found.forbids) == forbids


@pytest.mark.parametrize("answer", [None, {}, [], {"requirements": []}, {"requirements": {"allowedSandboxModes": "all"}}, {"requirements": {"allowedPermissionProfiles": []}}])
def test_c3_an_answer_in_another_form_was_not_read(answer):
    assert krun_permission._limits(answer) == Limits()


ECHO = """
import json, sys
for line in sys.stdin:
    asked = json.loads(line)
    if "id" in asked:
        print(json.dumps({"method": "news"}), json.dumps({"id": asked["id"], "result": {"requirements": None}}), sep="\\n", flush=True)
"""


def test_c3_a_program_is_asked_line_by_line_and_stopped(tmp_path):
    heard = []

    def reply(line: bytes) -> bytes | None:
        heard.append(json.loads(line))
        last = heard[-1].get("id")
        return None if last == 2 else krun_permission._say({"id": 2}) if last == 1 else b""

    before = time.monotonic()
    krun_env.converse([sys.executable, "-c", ECHO], krun_permission._say({"id": 1}), reply, cwd=tmp_path, env=os.environ, timeout=60, os_name=os.name)
    assert [one.get("id") for one in heard] == [None, 1, None, 2] and time.monotonic() - before < 50


def test_c3_a_silent_program_is_given_up(tmp_path):
    before = time.monotonic()
    krun_env.converse([sys.executable, "-c", "import time; time.sleep(60)"], b"{}\n", lambda line: None, cwd=tmp_path, env=os.environ, timeout=0.5, os_name=os.name)
    assert time.monotonic() - before < 30
