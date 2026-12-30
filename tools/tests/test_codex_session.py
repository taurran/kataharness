"""Tests for codex_session: the settings of a session record, and never a word of the conversation (DESIGN L35).

All records here are made by hand. No test reads a real Codex folder.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import codex_session
from codex_session import SessionInfo, approval_status, read_session

ID = "0199aaaa-bbbb-7ccc-8ddd-eeeeffff0001"
SECRET = "PLANTED private words"


FILES = (("special", ":root", "read"), ("special", ":project", "write"), ("special", ":slash_tmp", "write"), ("special", ":tmpdir", "write"))


def line(kind: str, **payload) -> str:
    return json.dumps({"timestamp": "2026-01-02T03:04:05Z", "type": kind, "payload": payload})


def settings(policy="on-request", reviewer="user", sandbox="workspace-write", **more) -> str:
    return line("turn_context", approval_policy=policy, approvals_reviewer=reviewer, sandbox_policy={"type": sandbox}, **more)


def meta(originator="Codex Desktop") -> str:
    return line("session_meta", id=ID, originator=originator, base_instructions={"text": SECRET})


def write(home: Path, *lines: str, name: str = f"rollout-2026-01-02T03-04-05-{ID}.jsonl", day: str = "02") -> Path:
    record = home / "sessions" / "2026" / "01" / day / name
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text("".join(f"{text}\n" for text in lines), encoding="utf-8")
    return record


def test_a5_3_the_four_fields_and_the_surface(tmp_path):
    write(tmp_path, meta(), settings())
    assert read_session(ID, tmp_path) == SessionInfo("Codex Desktop", "on-request", "user", "workspace-write", "app", files=FILES)


@pytest.mark.parametrize(("originator", "surface"), [
    ("Codex Desktop", "app"), ("codex_exec", "exec"), ("codex_cli_rs", "cli"), ("codex-tui", "cli"),
    ("something_new", "unknown"), ("codex desktop", "unknown"), ("Codex", "unknown"), ("", "unknown"),
])
def test_a5_3_surface_from_the_originator(tmp_path, originator, surface):
    write(tmp_path, meta(originator))
    assert read_session(ID, tmp_path).surface == surface


def test_a5_3_the_last_settings_and_the_first_originator_count(tmp_path):
    write(tmp_path, meta("codex_exec"), meta("Codex Desktop"), settings(policy="never", reviewer="user"),
          settings(reviewer="auto_review", sandbox="danger-full-access"))
    assert read_session(ID, tmp_path) == SessionInfo("codex_exec", "on-request", "auto_review", "danger-full-access", "exec", "allowed")


def test_a5_3_a_setting_missing_from_the_last_entry_is_unknown_not_old(tmp_path):
    write(tmp_path, meta(), settings(), line("turn_context", approval_policy="on-request"))
    info = read_session(ID, tmp_path)
    assert (info.approval_policy, info.approval_reviewer, info.sandbox_mode) == ("on-request", "unknown", "unknown")


def test_a5_3_other_forms_of_the_values(tmp_path):
    write(tmp_path, meta(), line("turn_context", approval_policy={"granular": {"rules": True}}, approvals_reviewer=7, sandbox_policy="read-only"))
    info = read_session(ID, tmp_path)
    assert (info.approval_policy, info.approval_reviewer, info.sandbox_mode) == ("granular", "unknown", "read-only")


def test_a5_3_a_made_up_mode_is_shown_as_read(tmp_path):
    write(tmp_path, meta(), settings(sandbox="super-safe"))
    assert read_session(ID, tmp_path).sandbox_mode == "super-safe"


@pytest.mark.parametrize(("policy", "network", "roots"), [
    ({"network_access": True, "writable_roots": ["/a b/c", "rel", 7, "/x\ny"]}, "allowed", (*FILES, ("path", "/a b/c", "write"))),
    ({"network_access": False, "exclude_slash_tmp": True, "exclude_tmpdir_env_var": True}, "blocked", FILES[:2]),
    ({"network_access": False, "writable_roots": SECRET}, "blocked", FILES),
    ({"network_access": "enabled"}, "allowed", FILES), ({"network_access": "restricted"}, "blocked", FILES),
    ({"network_access": SECRET, "writable_roots": [SECRET]}, "unknown", FILES), ({}, "unknown", FILES), ("workspace-write", "unknown", FILES),
])
def test_am_104_connections_and_opened_folders(tmp_path, monkeypatch, policy, network, roots):
    monkeypatch.setattr(codex_session.os.path, "isabs", lambda path: path.startswith("/"))
    policy = {"type": "workspace-write", **policy} if isinstance(policy, dict) else policy
    write(tmp_path, meta(), line("turn_context", sandbox_policy=policy))
    info = read_session(ID, tmp_path)
    assert (info.network, info.files, info.other_rules, info.own_profile) == (network, roots, False, False)


def test_a5_3_no_record_or_no_clear_record_is_unknown(tmp_path):
    nothing = SessionInfo("unknown", "unknown", "unknown", "unknown", "unknown")
    assert read_session(ID, tmp_path) == nothing
    write(tmp_path, meta(), settings())
    for session in (None, "", "*", "0199", "../" + ID, ID[:-1] + "2", "[0-9]" * 3):
        assert read_session(session, tmp_path) == nothing
    write(tmp_path, meta(), settings(), day="03")
    assert read_session(ID, tmp_path) == nothing


def test_a5_3_a_record_that_cannot_be_opened_is_unknown(tmp_path):
    write(tmp_path, meta()).unlink()
    (tmp_path / "sessions" / f"rollout-x-{ID}.jsonl").mkdir()
    assert read_session(ID, tmp_path) == SessionInfo()


def test_a5_3_no_conversation_text_in_output_or_errors(tmp_path, capsys, caplog, monkeypatch):
    broken = settings()[:-2] + SECRET
    parsed = []
    real = json.loads
    monkeypatch.setattr(codex_session.json, "loads", lambda text: parsed.append(text) or real(text))
    write(
        tmp_path, line("event_msg", originator="codex_exec", session_meta="", message=SECRET),
        meta(), settings(developer_instructions=SECRET),
        line("response_item", role="user", content=[{"text": SECRET}]),
        line("event_msg", message=SECRET),
        json.dumps({"type": "response_item", "payload": {"approval_policy": SECRET, "note": '"turn_context"'}}),
        json.dumps({"type": "event_msg", "turn_context": SECRET, "payload": {"approval_policy": "never"}}),
        broken, '"turn_context"', "[" * 100_000 + '"turn_context"',
        json.dumps({"type": "turn_context", "payload": SECRET}),
    )
    info = read_session(ID, tmp_path)
    assert info == SessionInfo("Codex Desktop", "on-request", "user", "workspace-write", "app", files=FILES)
    assert not any(b'"role"' in text for text in parsed)  # an ordinary conversation line is not even parsed
    shown = capsys.readouterr()
    assert "PLANTED" not in repr(info) + shown.out + shown.err + caplog.text


def test_a5_3_a_sentence_in_place_of_a_setting_is_unknown(tmp_path, capsys):
    write(tmp_path, meta(SECRET + " exec"), settings(policy=SECRET, reviewer=SECRET, sandbox=SECRET))
    info = read_session(ID, tmp_path)
    assert info == SessionInfo()
    assert "PLANTED" not in str(approval_status("automatic", True, info)) + capsys.readouterr().out


# --------------------------------------------------------------------------- #
# The operator's choice against the record
# --------------------------------------------------------------------------- #


def info(policy="on-request", reviewer="user") -> SessionInfo:
    return SessionInfo("Codex Desktop", policy, reviewer, "workspace-write", "app")


@pytest.mark.parametrize(("chosen", "attended", "reviewer"), [
    ("on-the-spot", True, "user"), ("automatic", True, "auto_review"), ("automatic", False, "auto_review"),
    ("automatic", False, "guardian_subagent"),
])
def test_a5_2_the_record_matches_the_choice(chosen, attended, reviewer):
    assert approval_status(chosen, attended, info(reviewer=reviewer)) == ("matches", [])


@pytest.mark.parametrize(("chosen", "attended", "found", "named"), [
    ("automatic", False, info(reviewer="user"), ["approvals_reviewer"]),
    ("on-the-spot", False, info(reviewer="user"), ["approval"]),
    ("on-the-spot", False, SessionInfo(), ["approval"]),
    ("on-the-spot", True, info(reviewer="auto_review"), ["approvals_reviewer"]),
    ("automatic", True, info(policy="never", reviewer="auto_review"), ["approval_policy"]),
    ("automatic", True, info(policy="never", reviewer="unknown"), ["approval_policy"]),
    ("on-the-spot", False, info(policy="never", reviewer="auto_review"), ["approval", "approval_policy", "approvals_reviewer"]),
])
def test_a5_2_each_difference_is_named_and_never_matches(chosen, attended, found, named):
    status, problems = approval_status(chosen, attended, found)
    assert status == "operator-stated"
    assert [item for problem in problems for item in problem.items] == named


@pytest.mark.parametrize("found", [SessionInfo(), info(policy="unknown"), info(reviewer="unknown")])
def test_a5_2_an_unread_setting_is_operator_stated_without_a_problem(found):
    assert approval_status("on-the-spot", True, found) == ("operator-stated", [])


def test_a5_2_an_unknown_choice_is_a_mistake_of_the_caller():
    with pytest.raises(ValueError, match="not a way to approve"):
        approval_status("auto", True, info())
