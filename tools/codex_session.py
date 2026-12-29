"""codex_session.py - the settings from the record of the current Codex session, and nothing else.

A session record holds a private conversation. This module keeps only the originator, the approval policy, the
approval reviewer, the sandbox mode, whether the sandbox allows connections, its rules for files and the project's folder. Lines are read one at a time, a line of another type is not even parsed,
and no error carries text from the file. A value that does not look like a setting becomes ``unknown``.

The format is Codex's own and has no promise of stability: one JSON object per line with ``type`` and ``payload``.
The first ``session_meta`` line describes the session, and the last ``turn_context`` line holds its current settings.
Anything else is ``unknown``, and the run goes on with what the operator says.

Contract: DESIGN L35.
"""
from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from krun_env import Problem

UNKNOWN = "unknown"

#: The originators of the interactive program in the terminal.
_CLI = ("codex_cli_rs", "codex-tui", "codex-cli")
_APP = "Codex Desktop"

#: One word. A sentence is never a setting, so conversation text in the wrong place is not passed on.
_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}")
_SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{7,63}")
_KINDS = (b'"session_meta"', b'"turn_context"')

#: The names under which Codex records its automatic reviewer.
_AUTOMATIC_REVIEWERS = ("auto_review", "guardian_subagent")


@dataclass(frozen=True)
class SessionInfo:
    """What the record says, as read. It is never proof: a record can be edited by hand."""

    originator: str = UNKNOWN
    approval_policy: str = UNKNOWN
    approval_reviewer: str = UNKNOWN
    sandbox_mode: str = UNKNOWN
    surface: str = UNKNOWN  # "app" | "cli" | "exec" | "unknown"
    network: str = UNKNOWN  # "allowed" | "blocked" | "unknown"
    # What the sandbox does with files besides its usual rules, as (path, pattern or ":root", "write" | "read" | "deny"). Used, never shown.
    files: tuple[tuple[str, str], ...] = ()
    other_rules: bool = False  # there is a rule for files that this module does not know
    project: str | None = None  # the folder that the session works in


def read_session(session_id: str | None, codex_home: str | os.PathLike[str]) -> SessionInfo:
    """The settings of one session. Every field that cannot be read is ``unknown``; nothing is raised."""
    if not session_id or not _SESSION_ID.fullmatch(session_id):
        return SessionInfo()
    originator, settings = None, {}
    try:
        records = list(Path(codex_home, "sessions").rglob(f"rollout-*{session_id}*.jsonl"))
        if len(records) != 1:  # none, or no way to tell which one is meant
            return SessionInfo()
        for kind, payload in _entries(records[0]):
            if kind == "turn_context":
                settings = payload  # the last one is in force, also for a field that it leaves out
            elif originator is None:  # a forked session repeats the entry of its parent further down
                originator = _word(payload.get("originator"), _APP)
    except OSError:
        return SessionInfo()
    originator = originator or UNKNOWN
    policy, project = settings.get("sandbox_policy"), settings.get("cwd")
    files, other_rules = _files(policy, settings.get("permission_profile"))
    return SessionInfo(
        originator=originator,
        approval_policy=_word(_variant(settings.get("approval_policy"))),
        approval_reviewer=_word(settings.get("approvals_reviewer")),
        sandbox_mode=_word(_tag(policy)),
        surface=_surface(originator),
        network=_network(policy),
        files=files,
        other_rules=other_rules,
        project=project if _is_place(project) else None,
    )


def _entries(record: Path) -> Iterator[tuple[str, dict]]:
    """The two kinds of settings entries, as (type, payload). A line that is not whole JSON is left out."""
    with open(record, "rb") as lines:
        for line in lines:
            if not any(kind in line for kind in _KINDS):
                continue
            try:
                entry = json.loads(line)
            except (ValueError, RecursionError):  # not passed on: the error holds the line
                continue
            if not isinstance(entry, dict) or entry.get("type") not in ("session_meta", "turn_context"):
                continue
            if isinstance(entry.get("payload"), dict):
                yield entry["type"], entry["payload"]


def _word(value: object, *also: str) -> str:
    return value if isinstance(value, str) and (value in also or _WORD.fullmatch(value)) else UNKNOWN


def _variant(value: object) -> object:
    """A policy is a word, or an object whose only key is the word (``{"granular": {...}}``)."""
    return next(iter(value)) if isinstance(value, dict) and len(value) == 1 else value


def _tag(value: object) -> object:
    """A sandbox policy is an object with the mode as its ``type``, or the mode itself."""
    return value.get("type") if isinstance(value, dict) else value


def _network(policy: object) -> str:
    value = policy.get("network_access") if isinstance(policy, dict) else None
    if value in (True, "enabled"):
        return "allowed"
    return "blocked" if value in (False, "restricted") else UNKNOWN


def _is_place(value: object) -> bool:
    return isinstance(value, str) and os.path.isabs(value) and value.isprintable()


def _files(policy: object, profile: object) -> tuple[tuple[tuple[str, str], ...], bool]:
    """The rules for files that differ from the usual ones, and whether there is one that is not known here.

    ``sandbox_policy`` has the short form: more writable folders, and temporary folders that are closed. Codex writes
    every rule into ``permission_profile``; only there it says what is denied or read-only.
    """
    policy, found, unknown = policy if isinstance(policy, dict) else {}, {}, False
    roots = policy.get("writable_roots")
    found.update({root: "write" for root in (roots if isinstance(roots, list) else []) if _is_place(root)})
    for flag, name in (("exclude_slash_tmp", ":slash_tmp"), ("exclude_tmpdir_env_var", ":tmpdir")):
        if policy.get(flag) is True:
            found[name] = "read"
    system = profile.get("file_system") if isinstance(profile, dict) else None
    entries = system.get("entries") if isinstance(system, dict) else None
    if not isinstance(entries, list):
        return tuple(found.items()), False
    whole_disk = False
    for entry in entries:
        place, access = _rule(entry)
        whole_disk = whole_disk or place == ":root"
        if place is None:
            unknown = True
        elif access in ("deny", "read") and place != ":root" and "missing_path_behavior" not in entry:  # Codex adds those itself, for .git and the like
            found[place] = access
        elif (place, access) == (":root", "write"):
            found[place] = access
    return tuple(found.items()), unknown or not whole_disk


def _rule(entry: object) -> tuple[str | None, object]:
    """One entry of a permission profile as (place, access). The place is None when the entry is not understood."""
    if not isinstance(entry, dict) or not isinstance(entry.get("path"), dict):
        return None, None
    path, access = entry["path"], entry.get("access")
    value = path.get("value")
    kind = value.get("kind") if isinstance(value, dict) and path.get("type") == "special" else None
    place = {"path": path.get("path"), "glob_pattern": path.get("pattern"), "special": f":{kind}"}.get(str(path.get("type")))
    known = place in (":root", ":slash_tmp", ":tmpdir") or _is_place(place)
    if not known or access not in ("write", "read", "deny") or (place, access) == (":root", "deny"):
        return None, None
    return place, access


def _surface(originator: str) -> str:
    if originator == _APP:
        return "app"
    if "exec" in originator:
        return "exec"
    return "cli" if originator in _CLI else UNKNOWN


def approval_status(chosen: str, attended: bool, info: SessionInfo) -> tuple[str, list[Problem]]:
    """Compare the operator's choice, ``automatic`` or ``on-the-spot``, with the session's record.

    ``matches`` needs both settings read and right. Otherwise the status is ``operator-stated``; each problem
    names a setting that differs. No problem then means that the record could not be read.
    """
    if chosen not in ("automatic", "on-the-spot"):
        raise ValueError(f"not a way to approve: {chosen!r}")
    problems = []
    if not attended and chosen != "automatic":
        problems.append(Problem(
            "unattended-needs-automatic",
            "An unattended run needs automatic approval. With on-the-spot approval it would wait for the operator.",
            ("approval",),
        ))
    if info.approval_policy not in ("on-request", UNKNOWN):
        problems.append(Problem(
            "approval-policy-differs",
            f"The session's approval policy is {info.approval_policy}. Kata needs on-request, so that Codex can ask to leave its sandbox.",
            ("approval_policy",),
        ))
    reviewers = _AUTOMATIC_REVIEWERS if chosen == "automatic" else ("user",)
    if info.approval_reviewer not in (*reviewers, UNKNOWN):
        problems.append(Problem(
            "approval-reviewer-differs",
            f"The session's approval reviewer is {info.approval_reviewer}. For {chosen} approval it must be {reviewers[0]}.",
            ("approvals_reviewer",),
        ))
    read = UNKNOWN not in (info.approval_policy, info.approval_reviewer)
    return "matches" if read and not problems else "operator-stated", problems
