"""codex_session.py - the settings from the record of the current Codex session, and nothing else.

A session record holds a private conversation. This module keeps only the originator, the approval policy, the
approval reviewer, the sandbox mode, whether the sandbox allows connections, and its rules for files. Lines are read one at a time, a line of another type is not even parsed,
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

#: The places that have a name: the whole disk, the two temporary folders, and the project when the record does not say where it is.
SPECIAL = (":root", ":slash_tmp", ":tmpdir", ":project")
FULL_ACCESS = "danger-full-access"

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
    # All rules for files, as (kind, place, access): "special" with one of SPECIAL, "path", or "pattern", and "write" | "read" | "deny".
    # Empty means not read, or that there is no sandbox. Used, never shown.
    files: tuple[tuple[str, str, str], ...] = ()
    other_rules: bool = False  # there is a rule for files that this module does not know
    own_profile: bool = False  # the operator wrote the profile. It can hold limits that the record does not show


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
    mode, network, files, other_rules = _from_profile(settings) or _from_policy(settings)
    active = settings.get("active_permission_profile")
    name = active.get("id") if isinstance(active, dict) else None
    return SessionInfo(
        originator=originator,
        approval_policy=_word(_variant(settings.get("approval_policy"))),
        approval_reviewer=_word(settings.get("approvals_reviewer")),
        sandbox_mode=mode,
        surface=_surface(originator),
        network=network,
        files=files,
        other_rules=other_rules,
        own_profile=isinstance(name, str) and not name.startswith(":"),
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


def _place(value: object) -> str | None:
    """An absolute path as it is usually written, or None. Windows has a longer form of the same path."""
    if not isinstance(value, str) or not value.isprintable():
        return None
    if os.name == "nt" and value.startswith("\\\\?\\"):
        value = value[4:] if value[4:8].upper() != "UNC\\" else "\\\\" + value[8:]
    return value if os.path.isabs(value) else None


_Sandbox = tuple[str, str, tuple[tuple[str, str, str], ...], bool]


def _from_profile(settings: dict) -> _Sandbox | None:
    """Mode, network, rules for files and whether one is not known, from ``permission_profile``, or None without a known one.

    This entry holds every rule. The mode is only a word for it: Codex has none for a profile that the operator wrote.
    """
    profile = settings.get("permission_profile")
    if not isinstance(profile, dict):
        return None
    if profile.get("type") in ("disabled", "external"):  # no sandbox, or one that Codex leaves to its environment
        return FULL_ACCESS, "allowed", (), False
    system = profile.get("file_system")
    if profile.get("type") != "managed" or not isinstance(system, dict):
        return None
    network = {"enabled": "allowed", "restricted": "blocked"}.get(str(profile.get("network")), UNKNOWN)
    if system.get("type") == "unrestricted":
        return "workspace-write", network, (("special", ":root", "write"),), False
    entries = system.get("entries")
    if system.get("type") != "restricted" or not isinstance(entries, list):
        return None
    found, unknown = {}, False
    for entry in entries:
        rule = _rule(entry, settings.get("cwd"))
        if rule is None:
            unknown = True
        elif rule:
            found[rule[:2]] = max(rule[2], found.get(rule[:2], rule[2]), key=("read", "write", "deny").index)  # as Codex decides
    files = tuple((*place, access) for place, access in found.items())
    writes = any(access == "write" and place not in (":slash_tmp", ":tmpdir") for _, place, access in files)
    return "workspace-write" if writes else "read-only", network, files, unknown or ("special", ":root") not in found


def _rule(entry: object, project: object) -> tuple[str, str, str] | tuple[()] | None:
    """One entry as (kind, place, access). Empty when Codex adds it itself to every sandbox, None when it is not understood."""
    path = entry.get("path") if isinstance(entry, dict) else None
    if not isinstance(path, dict):
        return None
    access, value = {"none": "deny"}.get(str(entry.get("access")), entry.get("access")), path.get("value")
    if access not in ("write", "read", "deny"):
        return None
    if path.get("type") == "special":
        name = value.get("kind") if isinstance(value, dict) else None
        if name == "inherited_metadata":
            return ()
        if name in ("project_roots", "current_working_directory"):
            below = value.get("subpath")
            if below is None:
                return ("path", folder, access) if (folder := _place(project)) else ("special", ":project", access)
            place = _place(os.path.join(str(_place(project)), below)) if isinstance(below, str) else None
            return ("path", place, access) if place else None
        place = f":{name}"
        return ("special", place, access) if place in SPECIAL[:3] and (place, access) != (":root", "deny") else None
    if path.get("type") == "glob_pattern":  # Codex takes patterns only to deny
        pattern = _place(path.get("pattern"))
        return ("pattern", pattern, access) if pattern and access == "deny" else None
    place = _place(path.get("path"))
    if path.get("type") != "path" or not place:
        return None
    # Codex protects .git, .codex and the like in every folder that it opens, and marks those entries.
    return () if access == "read" and "missing_path_behavior" in entry else ("path", place, access)


def _from_policy(settings: dict) -> _Sandbox:
    """The same from ``sandbox_policy``, the older and shorter form."""
    policy, project = settings.get("sandbox_policy"), settings.get("cwd")
    mode = _word(_tag(policy))
    policy = policy if isinstance(policy, dict) else {}
    network = {True: "allowed", "enabled": "allowed", False: "blocked", "restricted": "blocked"}.get(_plain(policy.get("network_access")), UNKNOWN)
    if mode in (FULL_ACCESS, "external-sandbox"):
        return FULL_ACCESS, "allowed", (), False
    if mode not in ("workspace-write", "read-only"):
        return mode, network, (), False
    files = [("special", ":root", "read")]
    if mode == "workspace-write":
        files.append(("path", folder, "write") if (folder := _place(project)) else ("special", ":project", "write"))
        files += [("special", name, "write") for flag, name in (("exclude_slash_tmp", ":slash_tmp"), ("exclude_tmpdir_env_var", ":tmpdir"))
                  if policy.get(flag) is not True]
        roots = policy.get("writable_roots")
        files += [("path", place, "write") for root in (roots if isinstance(roots, list) else []) if (place := _place(root))]
    # Codex also wrote its rules in fuller forms. One that is there and was not understood can hold more than this short one.
    fuller = any(settings.get(name) is not None for name in ("permission_profile", "file_system_sandbox_policy"))
    return mode, network, tuple(files), fuller


def _plain(value: object) -> object:
    return value if isinstance(value, (bool, str)) else None


def _surface(originator: str) -> str:
    if originator == _APP:
        return "app"
    if "exec" in originator:
        return "exec"
    return "cli" if originator in _CLI else UNKNOWN


@dataclass(frozen=True)
class Limits:
    """What the organization allows, as Codex itself says. ``read`` is false when it did not answer, which is never a yes."""

    read: bool = False
    forbids: tuple[str, ...] = ()


#: The ways to approve. With the last one nobody does, and there is no sandbox.
FULL = "full-access"
WAYS = ("automatic", "on-the-spot", FULL)
SUPERVISED = ("The nearest way that works: set this chat to ask for approval. With \"Approve for me\" use automatic; "
              "to answer requests yourself use on-the-spot.")


def approval_status(
    chosen: str, attended: bool, info: SessionInfo, limits: Limits | None = None, *, sandbox_required: bool = False
) -> tuple[str, list[Problem]]:
    """Compare the operator's choice, one of ``WAYS``, with the session's record. Every caller that judges a session uses this.

    ``matches`` needs every setting read and right. Otherwise the status is ``operator-stated``; each problem names a setting that
    differs. No problem then means that the record could not be read. That is never enough for ``full-access``, which also needs ``limits``.
    """
    if chosen not in WAYS:
        raise ValueError(f"not a way to approve: {chosen!r}")
    if chosen == FULL:
        problems = _not_full(info, limits or Limits(), sandbox_required)
        return "operator-stated" if problems else "matches", problems
    problems = []
    if not attended and chosen != "automatic":
        problems.append(Problem(
            "unattended-needs-automatic",
            "An unattended run needs automatic approval. With on-the-spot approval it would wait for the operator.",
            ("approval",),
        ))
    if info.approval_policy not in ("on-request", UNKNOWN):
        also = f" Or, if the operator wants a run that nobody reviews and nothing confines: {FULL}." if info.approval_policy == "never" else ""
        problems.append(Problem(
            "approval-policy-differs",
            f"The session's approval policy is {info.approval_policy}. Kata needs on-request, so that Codex can ask to leave its sandbox.{also}",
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


def _not_full(info: SessionInfo, limits: Limits, sandbox_required: bool) -> list[Problem]:
    """Why this is not shown to be a session with Full Access that the organization allows."""
    found = []
    for name, value, needed in (("approval_policy", info.approval_policy, "never"), ("sandbox_mode", info.sandbox_mode, FULL_ACCESS)):
        what = name.replace("_", " ")
        if value == UNKNOWN:
            found.append(Problem("full-access-not-read", f"Kata could not read the session's {what}, and Full Access is never assumed.", (name,)))
        elif value != needed:
            found.append(Problem(f"{name.replace('_', '-')}-differs", f"The session's {what} is {value}. With Full Access it is {needed}.", (name,)))
    if sandbox_required:
        found.append(Problem("sandbox-required", "preflight.sandbox_required is set in kata.config, and with Full Access there is no sandbox.", ("preflight.sandbox_required",)))
    if not found and not limits.read:
        found.append(Problem("host-limits-not-read", "Codex did not say what the organization allows, and that is never taken for a yes.", ("configRequirements/read",)))
    if not found and limits.forbids:
        found.append(Problem("host-forbids", f"The organization's settings for Codex do not allow Full Access: {', '.join(limits.forbids)}.", limits.forbids))
    if found:
        last = found.pop()
        found.append(Problem(last.code, f"{last.message} {SUPERVISED}", last.items))
    return found
