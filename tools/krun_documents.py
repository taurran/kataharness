"""krun_documents.py - reads the documents of a run that writes only documents, and says what is missing in them.

It starts no program and looks nothing up. Whether a source says what the text claims is for the evaluator.

What a document needs, each in its own section with a heading of any level:

- ``Sources``: a list or table row ``[S1] <where to find it>`` for every ``[S...]`` that the text cites. At least one is cited.
- ``Uncertainty``: what is not known or not certain, or that there is nothing. An open point can have an id, ``[U-<task>-<name>]``.

Each open point of a task that this one depends on must be in this one's ``Uncertainty`` too. It ends when its line says ``resolved:``.
A link to a file of the project must lead to one.

Contract: .planning/specs/continuous-runs/DESIGN.md C7.
"""
from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

import krun_env
from krun_env import Refusal
from krun_plan import Plan

#: The documents that are read, and what else a documents run may own.
TEXTS = (".md", ".markdown")
OTHERS = (".rst", ".adoc", ".txt", ".csv", ".bib", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".pdf")
#: These steer agents, so they are never only a document.
INSTRUCTIONS = ("agents.md", "agents.override.md", "claude.md", "claude.local.md", "gemini.md", "skill.md")
#: Text files that decide what is installed, built or crawled.
_BUILD = re.compile(r"(.*requirements.*|.*constraints.*|cmakelists|robots)\.txt")

_HEADING = re.compile(r" {0,3}(#{1,6})[ \t]+(.*?)[ \t#]*$")
_FENCE = re.compile(r"[ \t]*(?:>[ \t]*)*(?:(?:[-*+]|\d+[.)])[ \t]+)?(?:(```+)(?!.*`)|(~~~+))")
#: A source has any name that begins with S. What only looks like one in the text, such as ``[Setup]``, counts when Sources lists it.
_NAME = r"S[A-Za-z0-9._-]*"
_CITED = re.compile(rf"\[({_NAME}(?:[ \t]*[,;][ \t]*{_NAME})*)\](?!:[ \t]*http)")
_ID = re.compile(r"S[-_]?\d+[a-z]?")
_DEFINED = re.compile(rf"[ \t]*(?:(?:[-*+]|\d+[.)])[ \t]+|\|[ \t]*)?(?:\*\*|__)?\[({_NAME})\](?:\*\*|__)?[:|\s]*(.*)")
_CODE = re.compile(r"(?<!`)(`+)(?!`)(.*?)(?<!`)\1(?!`)")
#: Directly "resolved:", not "unresolved:", "not resolved:" or "to be resolved:".
_RESOLVED = re.compile(r"(?<!not )(?<!be )(?<!never )(?<!yet )\bresolved:")
_OPEN = re.compile(r"\[(U-[A-Za-z0-9._-]+)\]")
_LINK = re.compile(r"\]\(\s*(?:<([^>]*)>|([^)\s]+))")


def refuse_unusable(plan: Plan) -> None:
    """In a documents run every task owns only documents, checks only them, and installs nothing."""
    wrong = [entry for owned in plan.ownership.values() for entry in owned if not _is_document(entry)]
    if wrong:
        raise Refusal("not-a-document", f"this run writes only documents, and the plan gives tasks other files: {', '.join(wrong)}. Name each document itself, no folder, "
                      f"and no file that steers agents. Allowed are {', '.join((*TEXTS, *OTHERS))}", wrong)
    other = [task for task, entries in plan.verify.items() if not entries or any("documents" not in one for one in entries)]
    if other:
        raise Refusal("documents-only", f"this run starts no test or build, so verify of each task is a list of documents: {', '.join(other)}", other)
    missed = [entry for task in plan.tasks for entry in plan.ownership[task] if entry not in checked(plan, [task])]
    if missed:
        raise Refusal("documents-only", f"verify must name every document that a task owns. Missing: {', '.join(missed)}", missed)
    if plan.installs:
        raise Refusal("documents-only", "a run that writes only documents installs nothing", sorted(plan.installs))


def _is_document(entry: str) -> bool:
    path = PurePosixPath(entry)
    steers = any(part.startswith(".") and part != ".planning" for part in path.parts) or path.name.lower() in INSTRUCTIONS or _BUILD.fullmatch(path.name.lower())
    return not entry.endswith("/") and path.suffix.lower() in (*TEXTS, *OTHERS) and not steers


def _is_text(path: str) -> bool:
    return path.lower().endswith(TEXTS)


def checked(plan: Plan, tasks: Iterable[str]) -> list[str]:
    """The documents that ``verify`` names for these tasks."""
    return list(dict.fromkeys(path for task in tasks for entry in plan.verify[task] for path in entry.get("documents", ())))


def problems(root: Path, plan: Plan, tasks: Sequence[str]) -> list[str]:
    """What is wrong with the documents of ``tasks`` in the worktree ``root``."""
    texts: dict[str, str | None] = {}

    def text(path: str) -> str | None:
        if path not in texts:
            texts[path] = _read(root, path)
        return texts[path]

    return [f"{path}: {found}" for task in tasks for path in checked(plan, [task]) for found in _document(root, plan, task, path, text)]


def _read(root: Path, path: str) -> str | None:
    """The text, or None when there is none that can be read."""
    try:
        return krun_env.read_in(root, path).decode("utf-8").replace("\r\n", "\n")
    except (OSError, Refusal, UnicodeDecodeError):
        return None


def _document(root: Path, plan: Plan, task: str, path: str, text: Callable[[str], str | None]) -> list[str]:
    if not _is_text(path):
        try:
            return [] if krun_env.read_in(root, path) else ["it is empty"]
        except (OSError, Refusal):
            return ["it does not exist"]
    content = text(path)
    if content is None:
        return ["it does not exist, or is not UTF-8 text"]
    if not content.strip():
        return ["it is empty"]
    body, sections = _split(content)
    return [*_sources(body, sections.get("sources")), *_uncertainty(plan, task, sections, text), *_links(root, path, _CODE.sub("", _without_blocks(content)))]


def _without_blocks(text: str) -> str:
    """The text without code blocks."""
    kept, fence = [], ""
    for line in text.split("\n"):
        mark = _FENCE.match(line)
        if mark and not fence:
            fence = mark[1] or mark[2]
        elif fence:
            if mark and (mark[1] or mark[2]).startswith(fence) and not line[mark.end():].strip():
                fence = ""
        else:
            kept.append(line)
    return "\n".join(kept)


def _split(text: str) -> tuple[str, dict[str, str]]:
    """The text outside the two sections, and each of them. Code there cites nothing. In the sections only its marks go, because a path or an id may be written as code."""
    sections: dict[str, list[str]] = {}
    body: list[str] = []
    name, level = None, 0
    for line in _without_blocks(text).split("\n"):
        heading = _HEADING.match(line)
        if heading and (name is None or len(heading[1]) <= level):
            word = re.sub(r"^[\d.)\s]+", "", heading[2]).strip(" *_:").casefold()
            name = {"source": "sources", "uncertainties": "uncertainty"}.get(word, word)
            name, level = (name, len(heading[1])) if name in ("sources", "uncertainty") else (None, 0)
            if name:
                sections.setdefault(name, [])
                continue
        if name is None:
            body.append(_CODE.sub("", line))
        else:
            sections[name].append(_CODE.sub(r"\2", line))
    return "\n".join(body), {name: "\n".join(lines) for name, lines in sections.items()}


def _sources(body: str, section: str | None) -> list[str]:
    if section is None:
        return ["it has no section Sources"]
    defined = {found[1]: found[2].strip(" |") for line in section.split("\n") if (found := _DEFINED.match(line))}
    cited = {name for group, after in _names(body) for name in group if name in defined or (_ID.fullmatch(name) and after not in ("(", "["))}
    found = [f"the source {name} says nothing about where it is" for name, where in defined.items() if not where]
    if unknown := sorted(cited - set(defined)):
        found.append(f"it cites {', '.join(unknown)}, which Sources does not list")
    if not cited:
        found.append("its text cites no source, as in [S1]")
    return found


def _names(body: str) -> list[tuple[list[str], str]]:
    """The names in each pair of brackets, as in ``[S1, S2]``, and the character that follows."""
    return [(re.split(r"[ \t]*[,;][ \t]*", found[1]), body[found.end():found.end() + 1]) for found in _CITED.finditer(body)]


def _uncertainty(plan: Plan, task: str, sections: Mapping[str, str], text: Callable[[str], str | None]) -> list[str]:
    section = sections.get("uncertainty")
    if section is None:
        return ["it has no section Uncertainty"]
    if not section.strip():
        return ["its section Uncertainty is empty. Say what is not certain, or that nothing is open"]
    here = set(_OPEN.findall(section))
    before = {name: other for other in plan.depends_on[task] for path in checked(plan, [other]) if _is_text(path) for name in open_points(text(path) or "")}
    # Every document of the task may carry a part of them.
    carried = here.union(*(_OPEN.findall(_split(text(path) or "")[1].get("uncertainty", "")) for path in checked(plan, [task]) if _is_text(path)))
    found = [f"the open point {name} of {other} is gone. Carry it on in Uncertainty, or say there how it was resolved" for name, other in sorted(before.items()) if name not in carried]
    known = {name for other in _all_before(plan, task) for path in checked(plan, [other]) if _is_text(path)
             for name in _OPEN.findall(_split(text(path) or "")[1].get("uncertainty", ""))}  # also what an earlier task resolved
    foreign = sorted(name for name in here if name not in known and not name.startswith(f"U-{task}-"))
    if foreign:
        found.append(f"the ids {', '.join(foreign)} belong to no task that this one depends on. An own id starts with U-{task}-")
    return found


def _all_before(plan: Plan, task: str) -> set[str]:
    """The tasks that this one depends on, directly or through others."""
    found: set[str] = set()
    ahead = list(plan.depends_on[task])
    while ahead:
        if (one := ahead.pop()) not in found:
            found.add(one)
            ahead += plan.depends_on[one]
    return found


def open_points(text: str) -> set[str]:
    """The ids in ``Uncertainty`` whose line does not say that they are resolved."""
    section = _split(text)[1].get("uncertainty", "")
    return {name for line in section.split("\n") if not _RESOLVED.search(line.casefold()) for name in _OPEN.findall(line)}


def _links(root: Path, path: str, text: str) -> list[str]:
    found = []
    for target in (one or other for one, other in _LINK.findall(text)):
        place = unquote(target.partition("#")[0].partition("?")[0])
        if not place or re.match(r"[A-Za-z][A-Za-z0-9+.-]*:", place) or place.startswith("//"):
            continue
        inside = os.path.normpath(place.lstrip("/") if place.startswith("/") else os.path.join(os.path.dirname(path), place))
        if inside.startswith("..") or not os.path.lexists(root / inside):
            found.append(f"its link to {target} leads to no file of the project")
    return found
