"""The protocol files and documents say what the code does, and claim no more about Codex than was seen (T21).

DESIGN section 2.4 (rows for ``protocol/`` and ``docs/``), L5, L17, L37, L41, L43. When a surface has been
verified in a real run, the documents and ``STATUS`` change together.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

import graph_gen
import install_set
import kata_config
import kata_install
import validate_skills

ROOT = Path(__file__).resolve().parents[2]
TS_MAP = Path(__file__).parent / "fixtures" / "ts" / "map"
#: What the live trials of 2026-12-27 showed, and no more (PLAN section 9). Any other claim about Codex is refused below.
STATUS = "verified on macos in small trials"


def _text(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _flat(text: str) -> str:
    """The text on one line, without emphasis and code marks."""
    return re.sub(r"\s+", " ", re.sub(r"[*`]|^> ?", "", text, flags=re.MULTILINE))


def _row(rel: str, first_cell: str) -> str:
    """The one table row of the file whose first cell is ``first_cell``."""
    [row] = [line for line in _text(rel).splitlines() if line.startswith(f"| {first_cell} |")]
    return row


def _section(rel: str, heading: str) -> str:
    """The text below ``heading``, up to the next heading of the same or a higher level."""
    level = len(heading) - len(heading.lstrip("#"))
    _, found, rest = _text(rel).partition(f"\n{heading}\n")
    assert found, f"{rel} has no heading {heading!r}"
    return re.split(rf"\n#{{1,{level}}} ", rest)[0]


# --- protocol/config.md (L43, L20, L39) -------------------------------------


def test_a11_5_config_documents_the_declared_test_runners():
    row = _row("protocol/config.md", "`testRunners`")
    for key in kata_config._RUNNER_KEYS:
        assert re.search(rf"\b{key}\??: ", row), key
    for kind in kata_config.RUNNER_KINDS:
        assert f'"{kind}"' in row, kind
    assert "**Absent ⇒" in row and "`kata_config.validate_test_runners`" in row


def test_a12_3_config_documents_rebuildable_folders():
    row = _row("protocol/config.md", "`rebuildable`")
    assert "`string[]`" in row and "keeps the worktree" in row and "**Absent ⇒" in row


def test_config_roles_row_has_the_rules_for_codex():
    row = _row("protocol/config.md", "`roles`")
    for text in ("`modelNote`", "LD11", "conducting host", "Claude model", "when Codex conducts"):
        assert text in row, text


# --- protocol/graph.md (L41) ------------------------------------------------


@pytest.fixture(scope="module")
def graphs() -> list[dict]:
    return [graph_gen.build_graph(TS_MAP / name, generated_at="2020-01-01T00:00:00+00:00") for name in ("typescript", "mixed")]


def test_a11_1_every_field_of_a_real_graph_is_documented(graphs):
    sections = {
        "file": _section("protocol/graph.md", "### `file` node"),
        "symbol": _section("protocol/graph.md", "### `symbol` node"),
    }
    for graph in graphs:
        for node in graph["nodes"]:
            for field in node:
                assert f"| `{field}` |" in sections[node["kind"]], (node["kind"], field)
    assert any("declaration" in node for node in graphs[0]["nodes"])  # the sample really has one


def test_a11_1_every_symbol_kind_of_a_real_graph_is_documented(graphs):
    [row] = [line for line in _text("protocol/graph.md").splitlines() if line.startswith("| `symKind` |")]
    documented = set(re.search(r"enum: `([^`]+)`", row)[1].split(r"\|"))
    found = {node["symKind"] for graph in graphs for node in graph["nodes"] if node["kind"] == "symbol"}
    assert "enum" in found and found <= documented


def test_a11_1_every_meta_field_of_a_real_graph_is_documented(graphs):
    section = _section("protocol/graph.md", "## `meta`")
    fields = graphs[0]["meta"].keys()
    assert {"unmappedFiles", "unparsedFiles", "unresolvedImports"} <= fields
    for field in fields:
        assert re.search(rf"\b{field}\b", section), field
    assert "only when" in section  # the three gaps are optional


# --- state.md, handoff.md, observability.md (L5, L17) -----------------------


def test_state_says_what_is_disposable_and_what_is_not():
    [clause] = [c for c in validate_skills.PROTOCOL_PINNED_CLAUSES["state.md"] if "disposable" in c]
    assert "git is authoritative" in clause and ".kata/state.json is disposable" in clause
    assert ".kata/ folder is not" in clause
    text = _flat(_text("protocol/state.md"))
    assert "unfinished work" in text
    assert "losing .kata/ loses nothing" not in text


@pytest.mark.parametrize("rel", ["protocol/state.md", "protocol/handoff.md", "protocol/observability.md"])
def test_protocol_files_name_the_run_record(rel):
    text = _flat(_text(rel))
    assert "<common>/kata/runs/<run-id>/" in text and "Git wins" in text


def test_handoff_is_looked_up_in_the_order_of_the_code():
    section = _flat(_section("protocol/handoff.md", "## Where to find the handoff (codex-host-parity L17)"))
    places = re.findall(r"\b[123]\. ([^,]+),", section)
    assert places == ["The newest run's integration worktree", "That run's integration branch", "The main checkout"]
    assert "git show <branch>:.planning/HANDOFF.md" in section and "find_handoff" in section


def test_line_numbers_that_other_files_cite_still_fit():
    lines = _text("protocol/handoff.md").splitlines()
    assert lines[6].startswith("- **Location:** `.planning/HANDOFF.md`")  # the Claude Code hook cites line 7
    assert "`kind: manual|self|boundary`" in lines[17] and "TERMINOLOGY" in lines[40]  # observability.md cites 18, 41


# --- docs/SETUP.md (L37, T18) -----------------------------------------------


def test_a8_1_setup_names_the_folder_where_codex_looks():
    setup = _text("docs/SETUP.md")
    row = _row("docs/SETUP.md", "**Codex**")
    assert "`~/.agents/skills`" in row and STATUS in row.lower()
    assert "~/.codex/skills" not in setup


def test_setup_names_the_commands_that_complete_a_new_clone(tmp_path):
    section = _section("docs/SETUP.md", "### Kata's installed copy and `krun`").replace('"', "")
    home = "$HOME/.kata-home"
    with pytest.raises(install_set.SetError) as refused:
        kata_install._build_set("codex", tmp_path, tmp_path, "a" * 40, str(tmp_path), None)
    create = str(refused.value).split("create it with: ")[1].replace('"', "").replace(tmp_path.as_posix(), home)
    again = kata_install._reinstall_command("codex", "/kata-home", os_name="posix").replace("/kata-home", home)
    assert create.startswith("uv sync --frozen") and again.startswith("KATA_SRC=")
    assert f"\n{create}\n{again}\n" in section


def test_setup_covers_install_reinstall_and_uninstall():
    section = _section("docs/SETUP.md", "### Kata's installed copy and `krun`")
    for script in ("install.sh --platform codex", "update.sh --platform codex", "uninstall.sh --platform codex"):
        assert script in section, script
    source = _text("tools/kata_install.py")
    options = set(re.findall(r"(?<![\w-])--[a-z][a-z-]+", section)) - {"--frozen", "--project"}
    assert {"--install-root", "--replace-altered", "--uninstall-hooks"} <= options
    for option in options:
        assert f'"{option}"' in source, option


# --- the status of Codex ----------------------------------------------------

_CLAIM = r"(?:live-)?(?:verified|proven)|fully supported|production[- ]ready|works (?:on|in|with|under)"
_NEGATED = re.compile(rf"\b(?:not|no|never|nor|neither|nothing|cannot|until|without)\b(?:[^\w.;]+\w+){{0,5}}?[^\w.;]+(?:{_CLAIM})\b", re.I)

#: The dated record of June 2026 about Codex as a worker of Claude Code (D121). It is history, not today's status.
_HISTORY = {"CONTEXT.md": "## Multi-model layer — now LIVE on Codex (D121, 2026-06-29)"}


def _claims(text: str) -> list[str]:
    """Sentences and table rows that name Codex and call something verified."""
    units: list[str] = []
    for block in re.split(r"\n\s*\n", text):
        rows = [line for line in block.splitlines() if line.lstrip().startswith("|")]
        rest = "\n".join(line for line in block.splitlines() if not line.lstrip().startswith("|"))
        units += rows + re.split(r"(?<=[.!?:;])\s+(?=\W*[A-Z0-9])|\n(?=\s*(?:[-*]|\d+\.) )", rest)
    found = []
    for unit in map(_flat, units):
        rest = re.sub(STATUS, "", unit, flags=re.I)
        if "codex" in unit.lower() and re.search(rf"\b(?:{_CLAIM})\b", _NEGATED.sub("", rest), re.I):
            found.append(unit.strip())
    return found


def _documents() -> list[str]:
    places = ["AGENTS.md", "CLAUDE.md", "CONTEXT.md", "README.md"]
    for folder in ("adapters", "docs", "protocol"):
        places += sorted(path.relative_to(ROOT).as_posix() for path in (ROOT / folder).rglob("*.md"))
    return places


@pytest.mark.parametrize("rel", _documents())
def test_no_document_claims_more_than_the_status_of_codex(rel):
    text = _text(rel)
    if rel in _HISTORY:
        text = text.replace(_section(rel, _HISTORY[rel]), "")
    assert _claims(text) == []


@pytest.mark.parametrize("claim", [
    "| **Codex** | ✅ Built + verified | links the skills |",
    "The Codex app is verified.",
    "Kata is not fast. It is live-proven on a real\nCodex install.",
    "Kata works on the **Codex CLI**.",
    "- Kiro: not verified\n- Codex: verified",
    "Not verified on Windows; verified in the Codex app.",
    "Codex: verified on macOS in small trials, and verified on Linux.",
    "Codex: verified on macOS.",
])
def test_the_claim_check_finds_a_claim(claim):
    assert _claims(claim)


@pytest.mark.parametrize("honest", [
    "| **Codex** | Built, not yet verified | links the skills |",
    "| **Codex** | Verified on macOS in small trials | links the skills |",
    "Kata has never been verified in the Codex app.",
    "No Codex surface is verified.",
    "Codex support is unverified.",
    "Claude Code is verified. Codex is not.",
])
def test_the_claim_check_accepts_an_honest_status(honest):
    assert _claims(honest) == []


@pytest.mark.parametrize("rel", ["AGENTS.md", "README.md", "docs/SETUP.md", "docs/platforms/codex-cli.md"])
def test_the_documents_state_the_status_of_codex(rel):
    assert any(STATUS in unit.lower() for unit in re.split(r"(?<=[.!?])\s|\n\n|\n\|", _flat_lines(rel)) if "codex" in unit.lower())


def _flat_lines(rel: str) -> str:
    """The text with its paragraphs and table rows kept apart, but each on one line."""
    return re.sub(r"(?<!\n)\n(?![\n|])", " ", re.sub(r"[*`]", "", _text(rel)))


def test_context_heading_gives_the_status():
    [heading] = [line for line in _text("CONTEXT.md").splitlines() if line.startswith("## Codex host parity")]
    assert STATUS in heading.lower() and "NOT BUILT" not in heading


@pytest.mark.parametrize(("surface", "more"), [("Codex CLI, interactive", ""), ("Codex CLI, `codex exec`", ", on windows in one"), ("Codex app", "")])
def test_each_surface_has_its_own_status(surface, more):
    assert _row("docs/platforms/codex-cli.md", surface).split("|")[2].strip().lower() == STATUS + more


def test_the_unverified_parts_are_named():
    section = _section("docs/platforms/codex-cli.md", "## Status and limits of the Codex adapter")
    unverified = section.partition("**Not verified yet:**")[2].partition("**Limits:**")[0]
    leads = " ".join(re.findall(r"^- \*\*(.+?)\*\*", unverified, re.MULTILINE))
    for part in ("Windows", "Linux", "Jest", "ruff", "hooks"):
        assert part in leads, part
