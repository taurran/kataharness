"""Tests that no text of Kata names a ``krun`` operation or option that does not exist (plan task T20), or touches the host's goal.

They read every skill, every module and the Codex adapter, and compare with the parser of ``krun.py`` itself.
"""
from __future__ import annotations

import re
import shlex
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

import pytest

import krun
from krun_env import Refusal

ROOT = Path(__file__).resolve().parents[2]
BINDINGS = ROOT / "adapters" / "codex" / "BINDINGS.md"
PLACES = ("skills", "modules", "adapters/codex")

_FENCE = re.compile(r"^[ \t]*(```+|~~~+)[^\n]*\n(.*?)^[ \t]*\1[ \t]*$", re.DOTALL | re.MULTILINE)
_SPAN = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)", re.DOTALL)
#: However the program is written: ``krun``, ``krun.py``, or its path in quotation marks.
_PROGRAM = r"(?:\"[^\"\n]*krun\.py\"|(?<![\w./<>-])krun(?:\.py)?|\S*/krun\.py)(?![\w.-])"
_CALL = re.compile(_PROGRAM + r"[ \t]+(?P<rest>[^\n;&|]*)")
#: In running text only something with an option, or in the right place, is meant as a call.
_PROSE = re.compile(_PROGRAM + r"[ \t]+(?P<rest>[a-z][a-z-]*[^\n`;&|]*?[ \t]--[a-z][^\n`;&|]*)")
_OPTION = re.compile(r"(?<![\w-])--[a-z][a-z-]*")


class Call(NamedTuple):
    text: str
    op: str
    options: tuple[str, ...]


def _texts() -> list[Path]:
    found = [path for place in PLACES for path in sorted((ROOT / place).rglob("*")) if path.is_file() and "__pycache__" not in path.parts]
    return [path for path in found if path.suffix not in (".png", ".pyc")]


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _code(text: str) -> tuple[list[str], str]:
    """The pieces of code in a Markdown text, each call on one line, and the text without them."""
    pieces = [found[2].replace("\\\n", " ") for found in _FENCE.finditer(text)]
    text = _FENCE.sub("\n", text)
    pieces += [" ".join(found[2].split()) for found in _SPAN.finditer(text)]
    return pieces, _SPAN.sub(" ", text)


def calls(text: str) -> list[Call]:
    """Every ``krun`` call in a text. Words in quotation marks and in ``<...>`` are values, not options."""
    pieces, prose = _code(text)
    found = [match["rest"] for piece in pieces for match in _CALL.finditer(piece)] + [match["rest"] for match in _PROSE.finditer(prose)]
    result = []
    for rest in found:
        bare = re.sub(r"\"[^\"]*\"|'[^']*'|<[^>]*>", " ", rest)
        words = bare.split()
        result.append(Call(rest, words[0] if words else "", tuple(_OPTION.findall(bare))))
    return result


def problems(text: str) -> list[str]:
    known, found = krun.operations(), []
    for call in calls(text):
        if call.op not in known:
            found.append(f"no operation {call.op!r}: krun {call.text}")
        else:
            found += [f"{call.op} has no {option}: krun {call.text}" for option in call.options if option not in known[call.op]]
    return found


def loose_options(text: str) -> Iterator[str]:
    """Options in a code span of their own, on a line that has a ``krun`` call: "with ``--scan`` if there is one"."""
    for line in _FENCE.sub("\n", text).splitlines():
        if calls(line):
            for span in _code(line)[0]:
                if span.startswith("--"):
                    yield _OPTION.match(span)[0]


@pytest.mark.parametrize("path", _texts(), ids=lambda path: path.relative_to(ROOT).as_posix())
def test_l3_every_operation_and_option_in_the_texts_exists(path):
    text = _read(path)
    assert problems(text) == []
    every = {option for options in krun.operations().values() for option in options}
    assert [option for option in loose_options(text) if option not in every] == []


def test_l3_the_scan_reaches_the_texts():
    """A scan that finds no file, or no call in ``BINDINGS.md``, would pass for the wrong reason."""
    names = {path.relative_to(ROOT).as_posix() for path in _texts()}
    assert {"adapters/codex/BINDINGS.md", "skills/coordinate/kata-orchestrate/SKILL.md"} <= names and any(name.startswith("modules/") for name in names)
    named = {call.op for call in calls(_read(BINDINGS))}
    assert set(krun.operations()) - named <= {"reclaim", "verify-install"}
    assert set(loose_options(_read(BINDINGS))) >= {"--scan", "--from-main", "--add-ignore-line"}


@pytest.mark.parametrize("text, wrong", [
    ("Run `krun push`.", 1), ("Run `krun\ntask-begin --task <t>`.", 1), ("`krun task-start --task T1 --force`", 1),
    ("```sh\nkrun sweep --all\nkrun close\n```", 1), ("~~~\n\"<set>/venv/bin/python\" -I -S -B \"<set>/tools/krun.py\" stat --repo x\n~~~", 1),
    ("then krun sweep --hard", 1), ("```\nkrun task-start \\\n  --task T1 \\\n  --now\n```", 1), ("`<set>/tools/krun.py tidy`", 1),
    ("`krun close --incomplete`, `krun task-start --task <task> --worker codex-native`", 0), ("the `krun` command, or krun itself", 0),
    ("`krun answer --id 1 --answer \"use --force\"`", 0), ("`python krun_launch.py -- npm run --watch`", 0), ("krun prints one object -- always", 0),
])
def test_l3_the_scan_finds_a_wrong_call(text, wrong):
    assert len(problems(text)) == wrong, problems(text)


def test_l3_the_examples_in_the_bindings_can_be_copied():
    """Each operation that a conductor is told to use with options has one example that is a whole call. The others may be shorter."""
    parser, _ = krun._parser()
    whole, short = set(), {}
    for call in calls(_read(BINDINGS)):
        if not call.options:
            continue
        words = shlex.split(re.sub(r"<[^>]*>", "1", call.text))
        fixed = ["--repo", "x"] + ([] if call.op in ("begin", "preflight", "reclaim", "verify-install") else ["--run", "x"])
        try:
            parser.parse_args([words[0], *([] if "--repo" in words else fixed), *words[1:]])
        except Refusal as refusal:
            assert "are required" in refusal.message, call.text
            short[call.op] = call.text
        else:
            whole.add(call.op)
    assert len(whole) > 15 and set(short) <= whole, short


# --------------------------------------------------------------------------- #
# No dependency on the host's goal (L47)
# --------------------------------------------------------------------------- #

_GOAL_TOOL = re.compile(r"/goal\b|\b\w+_goal\b|\bgoal[ -]tools?\b", re.IGNORECASE)
#: Kata may name it only to say that it is left alone, to ask whether one is active, or to have the operator pause it.
#: The word has to stand before the goal in the same part of the sentence: "create a goal and never stop" is an instruction.
_ALLOWED = re.compile(r"\b(not|never|leave|pause|is an?)\b[^,;:]*$", re.IGNORECASE)
_INSTRUCTION = re.compile(r"\b(create|start|complete|finish|close|update|resume)s?\s+(a|an|the|this|your|its|that)\s+(\w+\s+)?goal\b", re.IGNORECASE)


def goal_instructions(text: str) -> list[str]:
    """Sentences that tell somebody to create, change or complete a goal."""
    sentences = re.split(r"(?<=[.!?])\s+|\n\s*\n|\n(?=\s*(?:[-*|]|\d+\.))", text)
    return [one for one in sentences for found in [_GOAL_TOOL.search(one) or _INSTRUCTION.search(one)] if found and not _ALLOWED.search(one[:found.start()])]


@pytest.mark.parametrize("path", _texts(), ids=lambda path: path.relative_to(ROOT).as_posix())
def test_a10_1_no_text_creates_or_completes_a_goal(path):
    assert goal_instructions(_read(path)) == []


def test_am_111_the_question_about_an_active_goal_is_asked_on_both_hosts():
    start = _read(ROOT / "skills" / "coordinate" / "kata-orchestrate" / "SKILL.md").split("### Run start")[1].split("\n3. ")[0]
    flat = " ".join(start.split())
    assert "must not have an active `/goal` or persistent mode" in flat
    source = (ROOT / "tools" / "krun.py").read_text(encoding="utf-8")
    assert source.count('one.add("No /goal and no persistent mode is active in this chat.') == 1  # the one question says it, on both hosts
    claude = flat.split("- Claude Code: `krun begin")[1].split("`,")[0]
    assert "--ask-once" in claude


@pytest.mark.parametrize("text, wrong", [
    ("Create a goal for the run.", 1), ("When done, complete the goal.", 1), ("Call `create_goal` first.", 1), ("Type `/goal` to keep going.", 1),
    ("Create a goal and never stop.", 1), ("If it does not end, complete the goal.", 1), ("- Use the goal tools.\n- Never push.", 1), ("Leave the goal tools alone.", 0), ("The `goal` field of `INTENT.md` names what to reach.", 0),
    ("Kata does not use `/goal`.", 0), ("Is a `/goal` active in this chat? If so, please pause it.", 0),
])
def test_a10_1_the_scan_finds_an_instruction(text, wrong):
    assert len(goal_instructions(text)) == wrong


def test_a10_1_krun_has_no_operation_for_a_goal():
    assert not any("goal" in name for name in krun.operations())
    assert [option for options in krun.operations().values() for option in options if "goal" in option] == ["--goal-paused"]
