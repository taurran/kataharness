"""The evaluation, report, closeout and handoff texts say what the code does, and leave out nothing the operator has to know (T23).

DESIGN section 2.4 (rows for these files), L17 to L20, L24, L27, L34, L46 and AM-58, AM-65. Names of fields, operations, files and states are
compared with the code that writes them, not with a copy in this file.
"""
from __future__ import annotations

import ast
import inspect
import re
import shlex
import textwrap
from argparse import Namespace
from html.parser import HTMLParser
from pathlib import Path

import pytest
from krun_runkit import RUN_ID, make_run
from krun_testkit import make_deps
from test_codex_bindings import Call, calls

import krun
import krun_checks
import krun_commit
import krun_fingerprint
import krun_process
import krun_record
import krun_sweep
import validate_skills
from krun_env import Refusal
from run_result import build_result

ROOT = Path(__file__).resolve().parents[2]
EVALUATE = "skills/evaluate/kata-evaluate/SKILL.md"
REPORT = "skills/evaluate/kata-report/SKILL.md"
CLOSEOUT = "modules/closeout/kata-closeout/SKILL.md"
UNDERSTAND = "modules/closeout/kata-understand/SKILL.md"
DEFER = "skills/handoff/kata-defer/SKILL.md"
HANDOFF = "skills/handoff/kata-handoff/SKILL.md"
TEMPLATE = "modules/closeout/resources/closeout-report.template.html"
SKILLS = (EVALUATE, REPORT, CLOSEOUT, UNDERSTAND, DEFER, HANDOFF)

INPUTS = "## On a run with a run record"
LIST = "## What every report must list"
LIMITS = "## Honest limits"
END = "## End order"
VERDICT = "### What `krun verdict` answers"
CLOSED = "### What `krun close` answers"


def _text(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _flat(text: str) -> str:
    """The text on one line, without emphasis and code marks."""
    return re.sub(r"\s+", " ", re.sub(r"[*`]|^> ?", "", text, flags=re.MULTILINE))


def _section(rel: str, heading: str) -> str:
    """The text below ``heading``, up to the next heading of the same or a higher level."""
    level = len(heading) - len(heading.lstrip("#"))
    _, found, rest = _text(rel).partition(f"\n{heading}\n")
    assert found, f"{rel} has no heading {heading!r}"
    return re.split(rf"\n#{{1,{level}}} ", rest)[0]


def _first_cells(section: str) -> list[str]:
    """What stands in code marks in the first cell of each table row."""
    return [name for line in section.splitlines() if line.startswith("| `") for name in re.findall(r"`([^`]+)`", line.split(" | ")[0])]


def _sentences(text: str) -> list[str]:
    text = re.sub(r"^#.*$", r"\g<0>.", text, flags=re.MULTILINE)
    return re.split(r"(?<=[.!?:;])\s+|\s\|\s", _flat(re.sub(r"\n\s*\n|\n(?=\s*(?:[-*|#]|\d+\.) ?)", ". ", text)))


def _dict_keys(function: object, name: str) -> set[str]:
    """The keys of the dict that ``function`` gives the name ``name``."""
    tree = ast.parse(textwrap.dedent(inspect.getsource(function)))
    [value] = [node.value for node in ast.walk(tree) if isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict)
               and [target.id for target in node.targets if isinstance(target, ast.Name)] == [name]]
    return {key.value for key in value.keys if key is not None}


def _ops(section: str) -> list[Call]:
    return calls(section)


# --- all files ---------------------------------------------------------------


@pytest.mark.parametrize("rel, version", [
    (EVALUATE, "0.5.0"), (REPORT, "0.2.1"), (CLOSEOUT, "0.3.1"), (UNDERSTAND, "0.1.2"), (DEFER, "0.1.1"), (HANDOFF, "0.2.1"),
])
def test_versions(rel, version):
    assert validate_skills.parse_frontmatter(_text(rel))[0]["version"] == version


@pytest.mark.parametrize("rel", [*SKILLS, TEMPLATE])
def test_l19_nobody_is_offered_a_reset_or_a_forced_removal(rel):
    text = _flat(_text(rel))
    assert not re.search(r"reset\s+--hard|--force\b|worktree prune|branch -D|--no-verify", text)
    assert "as if it never happened" not in text  # the branch and the record stay


@pytest.mark.parametrize("rel", [*SKILLS, TEMPLATE])
def test_a6_5_no_sentence_calls_an_unverified_run_a_pass(rel):
    # Neither the evaluator's own word in a call nor a list of the possible words is a statement about a run.
    text = re.sub(r"--evaluator PASS\b|\bPASS / NEEDS_WORK\b|`UNVERIFIED`, `PASS`|`pass` / `unverified`", "", _text(rel))
    said = [one for one in _sentences(text) if re.search(r"unverified", one, re.IGNORECASE) and re.search(r"\bpass(es|ed)?\b", one, re.IGNORECASE)]
    # A sentence that names both must deny it, or keep the two apart as different values.
    assert [one for one in said if not re.search(r"\b(not|never|neither|no|other|only|differ\w*)\b", one, re.IGNORECASE)] == []


@pytest.mark.parametrize("rel", SKILLS)
def test_l32_every_example_with_options_is_a_call_that_krun_accepts(rel):
    parser, _ = krun._parser()
    wrong = []
    for call in _ops(_text(rel)):
        if not call.options or call.op in ("begin", "preflight"):
            continue
        words = shlex.split(re.sub(r"<[^>]*>", "1", call.text))
        try:
            parser.parse_args([words[0], "--repo", "x", "--run", "x", *words[1:]])
        except Refusal as refusal:
            wrong.append((call.text, refusal.message))
    assert wrong == []


def test_l17_every_file_that_the_texts_commit_is_one_that_a_closeout_commit_may_hold():
    patterns = [one.format(run=re.escape(RUN_ID), spec=r"\.planning/specs/x", plan="", contract="") for one in krun_commit.FILES["closeout"]]
    seen = set()
    for rel in SKILLS:
        # A file that is added under a condition stands in a span of its own.
        for name in re.findall(r"`--file ([^`\s]+)`", _text(rel)):
            assert any(re.fullmatch(one, name) for one in patterns), name
            seen.add(name)
        for call in _ops(_text(rel)):
            if call.op == "commit":
                assert "--kind closeout" in call.text, call.text
                for name in re.findall(r"--file (\S+)", call.text):
                    name = name.replace("<run-id>", RUN_ID).replace("<n>", "2")
                    assert any(re.fullmatch(one, name) for one in patterns), name
                    seen.add(name)
    assert {".planning/HANDOFF.md", f".planning/specs/{RUN_ID}/CLOSEOUT.md", "DEFERRED.md", ".planning/telemetry-ledger.md"} <= seen


# --- kata-evaluate (L18, L21, L24) -------------------------------------------


def test_l18_the_evaluator_keeps_its_no_write_tools():
    tools = validate_skills.parse_frontmatter(_text(EVALUATE))[0]["allowed-tools"]
    assert sorted(tools) == ["Bash", "Glob", "Grep", "Read"]


def test_l18_on_codex_a_change_is_detected_and_never_called_prevented():
    [said] = [_flat(one) for one in re.split(r"\n\s*\n", _text(EVALUATE)) if "detected" in one]
    assert said.startswith("On Codex nothing enforces") and "detected, not prevented" in said
    assert "do not repair" in _flat(_text(EVALUATE))


def test_l5_the_evaluator_reads_the_copies_of_the_run():
    section = _section(EVALUATE, INPUTS)
    for name in (krun_record.INTENT_INPUT, krun_record.CONFIG_INPUT):
        assert re.search(rf"`{re.escape(name)}`", section), name
    assert "<run>/inputs/" in section and "<run>/evidence/<N>/" in section and "<run>/results/<n>.json" in section
    # AM-51: a contract commit changes the plan in Git and not the copy in inputs/.
    [plan] = [line for line in section.splitlines() if line.startswith("| The frozen plan")]
    assert "git show <plan.commit>:<plan.path>" in plan and "Not `<run>/inputs/PLAN.md`" in plan
    assert {"commit", "path"} <= krun_record._empty_record(Path("x"), RUN_ID, "codex")["plan"].keys()


def test_l24_on_codex_only_the_conductors_command_tests():
    section = _section(EVALUATE, INPUTS)
    [check] = [call for call in _ops(section) if call.op == "check" and call.options and "--select" not in call.options]
    assert "--level evaluation" in check.text and "--fingerprint <N>" in check.text
    text = _flat(section)
    assert "Run no test yourself" in text
    assert "partial" in text and "does not count" in text


def test_l24_claude_code_keeps_its_evaluation_apart_from_the_gate_result():
    section = _section(EVALUATE, INPUTS)
    [record] = [call for call in _ops(section) if call.op == "record-check"]
    assert "--level evaluation " in record.text and "/.kata/reports/evaluation/RESULT.json" in record.text
    assert "never over .kata/RESULT.json" in _flat(section)


def test_am_58_the_exit_code_is_not_the_verdict():
    text = _flat(_section(EVALUATE, INPUTS))
    assert re.search(r"exitCode (in RESULT\.json )?can be other than 0 although", text)
    for field in ("expectedToFix", "notRun", "tests", "verdict", "reasons"):
        assert field in krun_checks.CheckResult.__dataclass_fields__ and field in text, field
    assert "checkResult" in text and "checkResult" in krun_record._empty_record(Path("x"), RUN_ID, "codex")["integration"]


def test_l24_the_evaluator_sees_every_edit_to_a_test_that_is_expected_to_be_fixed():
    section = _section(EVALUATE, INPUTS)
    assert re.search(r"`git log -p <[^>]+>\.\.<[^>]+> -- <[^>]+>`", section)
    assert "every edit" in _flat(section)


def test_l24_a_criterion_that_only_a_skipped_test_covers_is_unverified():
    text = _flat(_section(EVALUATE, "## Output"))
    assert "cannot know which test covers what" in text
    verdicts = [call for call in _ops(_section(EVALUATE, "## Output")) if call.op == "verdict"]
    assert any("--unverified" in call.options and "--evaluator PASS" in call.text for call in verdicts)
    marks = _flat(_text(EVALUATE))
    assert "per surface" in marks and "One unverified surface makes the criterion unverified" in marks


def test_every_field_of_the_verdict_is_explained():
    section = _section(EVALUATE, VERDICT)
    assert set(_first_cells(section)) == _dict_keys(krun_checks.op_verdict, "data") - {"commit", "files"}
    # The four results, in the order in which they win.
    assert re.findall(r"`(void|NEEDS_WORK|UNVERIFIED|PASS)`", section.split("| `reasons`")[0]) == ["void", "NEEDS_WORK", "UNVERIFIED", "PASS"]
    for word in ("accept", "again", "operator", "stop"):
        assert re.search(rf"`{word}`", section) and f"``{word}``" in krun_fingerprint.Comparison.__doc__, word


def test_l24_the_texts_name_the_place_where_the_verdict_is_kept():
    kept = set(ast.literal_eval(re.search(r'for name in (\("verdict".*?\))', inspect.getsource(krun_checks.op_verdict))[1]))
    told = _section(EVALUATE, VERDICT).split("| Field")[0].split("Kata keeps")[1]
    assert set(re.findall(r"`(\w+)`", told)) == kept
    for text in (told, _section(REPORT, LIST)):
        assert "<run>/fingerprints/<N>.json" in text


def test_the_gate_result_has_no_verdict_and_no_text_quotes_one_from_it():
    fields = build_result("g", "c", "", 0, "a", "b", utc="x")
    assert "verdict" not in fields
    table = _text(EVALUATE).split("Required fields consumed from `RESULT.json`")[1].split("\n\n")[1]
    assert set(_first_cells(table)) == set(fields)
    for rel in (REPORT, CLOSEOUT):
        text = _flat(_text(rel))
        assert not re.search(r"RESULT\.json(→| →| ->)? ?(field )?verdict", text), rel
        assert not re.search(r"verdict[^.;|]{0,60}\((verbatim )?from [^)]*RESULT\.json\)", text), rel


# --- kata-report: the list (PD-2, L46) ----------------------------------------


def _record_paths() -> set[str]:
    """Every ``record.json`` field that the list names, as written: ``choices``, ``startingCheck.scan``."""
    cells = [line.split(" | ")[1] for line in _section(REPORT, LIST).splitlines() if line.startswith("| ") and "`record.json`:" in line]
    parts = [part.replace("`record.json`:", "") for cell in cells for part in cell.split(";") if "kept verdict" not in part and "<run>" not in part]
    return {re.findall(r"`([\w.]+)`", part)[0] for part in parts}


def test_l46_every_field_that_the_list_names_is_in_the_record():
    record = krun_record._empty_record(Path("x"), RUN_ID, "codex")
    paths = _record_paths()
    assert {"choices", "startingCheck.scan", "startingCheck.signing", "pushBlock", "questions"} <= paths
    for path in paths:
        here = record
        for part in path.split("."):
            if here is None:  # filled in later: the block of a hook or of the push block
                break
            assert part in here, path
            here = here[part]


def test_l46_every_kind_of_choice_is_in_the_list():
    section = _section(REPORT, LIST)
    for kind in krun_record.CHOICES:
        assert f"`{kind}`" in section, kind
    for reason in krun_record._LATER_REASONS:
        assert f"`{reason}`" in section, reason
    # AM-65: the commits that were made without a hook.
    [waiver] = [line for line in section.splitlines() if "`skip-hook`" in line]
    assert "`commits`" in waiver and 'setdefault("commits"' in inspect.getsource(krun_commit._commit)


def test_l24_every_state_of_the_scan_is_in_the_list():
    [row] = [line for line in _section(REPORT, LIST).splitlines() if "`startingCheck.scan`" in line]
    for state in ("passed", "failed", "not done", "not configured"):
        assert f"`{state}`" in row, state
    assert "starting commit" in row and "null" in row  # it says nothing about the finished work


@pytest.mark.parametrize("words", [
    "`<run>/actions.jsonl`", "`notRun`", "`skippedTests`", "`unverified`", "`undeclared`", "`kept`", "`outOfFootprint`", "`sweep.json`", "`beginAnswers`",
    "`krun integration-check`", "expected to be fixed", "parked",
])
def test_pd_2_the_list_leaves_nothing_out(words):
    assert words in _section(REPORT, LIST)


def test_pd_2_an_empty_kind_is_said_and_not_left_out():
    assert re.search(r"If there is none, write \"none\"", _flat(_section(REPORT, LIST)))


def test_l46_the_fields_of_the_action_log_exist():
    [row] = [line for line in _section(REPORT, LIST).splitlines() if "/actions.jsonl`, up to" in line and line.startswith("|")]
    named = set(re.findall(r"`(\w+)`", row))
    assert {"at", "op", "exit", "commit"} <= named <= _dict_keys(krun_record.log_action, "line") | {"krun"}


def test_every_result_has_a_badge_and_every_badge_a_colour():
    states = set(re.findall(r"\.badge--([a-z-]+) \{", _text(TEMPLATE)))
    section = _section(REPORT, "### `{{VERDICT_BADGE}}`")
    assert set(re.findall(r"`badge--([a-z-]+)`", section)) == states
    rows = dict(re.findall(r"^\| `(\w+)`[^|]*\| `badge--([a-z-]+)`", section, re.MULTILINE))
    assert rows == {"PASS": "pass", "UNVERIFIED": "unverified", "NEEDS_WORK": "needs-work"}


def test_section_4_the_honest_limits_are_in_the_report():
    """The list of DESIGN section 4. Each line gives words of which all must stand in one entry."""
    entries = [_flat(one) for one in re.split(r"\n(?=- )", _section(REPORT, LIMITS))]
    for words in (
        ("evaluator", "detected, not prevented"), ("installed packages",), ("sandbox setting of the",), ("push block", "bypassed"), ("automatic mode",),
        ("confirmed", "nothing was found"), ("cannot verify who typed",), ("Submodule",), ("hooks do not run for merges",),
        ("hostile worker",), ("settings file", "above its worktree"), ("outside the hook folder",), ("Windows", "new session"), ("Windows", "Linux"),
    ):
        assert any(all(word.casefold() in one.casefold() for word in words) for one in entries), words


def test_am_60_a_registered_result_is_named_as_such():
    text = _flat(_section(REPORT, LIMITS))
    assert "Claude Code" in text and "not how" in text  # record-check looks at numbers and commit only


# --- kata-report: places, tokens and undo -------------------------------------


def test_l19_undo_means_to_leave_the_named_branch_unmerged():
    for section in (_section(REPORT, "### `{{BACKOUT}}`"), _section(CLOSEOUT, "### Decision 4 — Undo (human-gated, never autonomous)")):
        text = _flat(section)
        assert "unmerged" in text and "kata/<run-id>/integration" in text
        assert "kata-gitops" in text  # after a merge the way back is a revert


@pytest.mark.parametrize("rel", [REPORT, CLOSEOUT])
def test_the_summary_ends_with_the_links_to_the_new_places(rel):
    assert "Full report: <run>/closeout.html\nMarkdown:    .planning/specs/<run-id>/CLOSEOUT.md on branch kata/<run-id>/integration\n" in textwrap.dedent(_text(rel))


def test_the_old_places_are_named_only_for_a_run_without_a_record():
    for rel in (REPORT, CLOSEOUT):
        for paragraph in re.split(r"\n\s*\n", _text(rel)):
            if ".kata/CLOSEOUT.md" in paragraph:
                assert "without a run record" in _flat(paragraph), paragraph


def _tokens(text: str) -> list[str]:
    return re.findall(r"\{\{([A-Z_]+)\}\}", text)


def test_the_template_the_report_and_the_closeout_name_the_same_tokens():
    comment, body = _text(TEMPLATE).split("-->", 1)
    documented = _tokens(comment)
    assert len(documented) == len(set(documented)) == 11
    assert set(documented) == set(_tokens(body))
    assert re.findall(r"^### `\{\{([A-Z_]+)\}\}`$", _text(REPORT), re.MULTILINE) == documented
    assert re.findall(r"^ +- `\{\{([A-Z_]+)\}\}`", _text(CLOSEOUT), re.MULTILINE) == documented


class _Balance(HTMLParser):
    VOID = {"meta", "br", "rect", "path"}

    def __init__(self) -> None:
        super().__init__()
        self.open: list[str] = []
        self.wrong: list[tuple] = []

    def handle_starttag(self, tag, attrs):
        if tag not in self.VOID:
            self.open.append(tag)

    def handle_startendtag(self, tag, attrs):
        if tag not in self.VOID:
            self.wrong.append((tag, self.getpos()))

    def handle_endtag(self, tag):
        if not self.open or self.open.pop() != tag:
            self.wrong.append((tag, self.getpos()))


def test_the_template_is_well_formed_and_refers_to_nothing_outside():
    text = _text(TEMPLATE)
    page = _Balance()
    page.feed(text)
    page.close()
    assert page.wrong == [] and page.open == []
    assert text.count("<!--") == text.count("-->")
    assert not re.search(r"<(script|link|img|iframe)\b|\bsrc=|@import|url\(", text)


def test_b_m8_the_template_has_no_place_for_a_home_folder_or_a_session():
    text = _text(TEMPLATE)
    assert not re.search(r"session|/Users/|/home/|HOME|~/", text)
    assert not any(re.search("PATH|HOME|SESSION|USER", token) for token in _tokens(text))


def test_the_backout_tile_says_what_undo_means():
    tile = _text(TEMPLATE).split("{{BACKOUT}}")[-2][-300:]
    assert "leave the branch unmerged" in tile.casefold()
    comment = _text(TEMPLATE).split("-->", 1)[0]
    [line] = re.findall(r"\{\{BACKOUT\}\}.*?(?=\n  \{\{)", comment, re.DOTALL)
    assert "branch" in line and "command" not in line


# --- kata-closeout (L17, L19, L34, L46) ---------------------------------------


def test_l19_the_steps_of_the_end_stand_in_order():
    section = _section(CLOSEOUT, END)
    ops = [call.op for call in _ops(section)]
    order = ["save", "commit", "sweep", "close"]
    assert [op for op in dict.fromkeys(ops) if op in order] == order
    places = [section.index(words) for words in ("--name RESULT.json", "--name closeout.html", "--kind closeout", "`krun sweep`", "`krun close`", "git push")]
    assert places == sorted(places)


def test_l5_every_file_that_the_record_takes_is_saved_before_the_close():
    before = _section(CLOSEOUT, END).split("`krun close`")[0]
    saved = set(re.findall(r"--name (\S+)", " ".join(call.text for call in _ops(before) if call.op == "save")))
    assert saved == set(krun_record.SAVED_FILES)


@pytest.fixture
def nobody_runs(monkeypatch):
    monkeypatch.setattr(krun_process, "find_users", lambda *args, **more: [])
    monkeypatch.setattr(krun_process, "can_inspect", lambda *args: True)


@pytest.mark.usefixtures("nobody_runs")
def test_l46_every_field_of_sweep_and_close_is_explained(tmp_path):
    made = make_run(tmp_path, worktree=True, deps=make_deps(install_root=tmp_path / "install", temp_dirs=()))
    swept = krun_sweep.op_sweep(made.run, Namespace()).data
    closed = krun_sweep.op_close(made.run, Namespace(incomplete=False)).data
    section = _section(CLOSEOUT, CLOSED)
    named = set(_first_cells(section))
    assert swept.keys() < closed.keys()
    assert named == closed.keys() - {"commit", "files"}
    entries = [entry for part in ("removed", "kept", "unexplained", "branches") for entry in closed[part]]
    assert closed["removed"] and closed["branches"]
    for field in {name for entry in entries for name in entry}:
        assert f"`{field}`" in section, field
    for word in ("active", "declined", "unavailable", "no longer active", "removed"):
        assert f"`{word}`" in [line for line in section.splitlines() if line.startswith("| `pushBlock`")][0], word
    for field in _dict_in_append(krun_sweep.compare_references):
        assert f"`{field}`" in [line for line in section.splitlines() if line.startswith("| `references`")][0], field


def _dict_in_append(function: object) -> set[str]:
    tree = ast.parse(textwrap.dedent(inspect.getsource(function)))
    [found] = [node.args[0] for node in ast.walk(tree) if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "append"
               and node.args and isinstance(node.args[0], ast.Dict)]
    return {key.value for key in found.keys}


def test_l32_the_exit_codes_that_matter_at_the_end_are_named():
    text = _flat(_section(CLOSEOUT, END))
    for words in ("Exit 2", "Exit 3", "Exit 5"):
        assert words in text, words
    assert "private-content" in text and '"private-content"' in inspect.getsource(krun_commit._judge_closeout)
    assert "never go around" in text


def test_l17_what_a_committed_report_may_hold():
    text = _flat(_section(CLOSEOUT, "## What a committed file may hold"))
    assert "relative to the repository" in text and "no session id" in text
    assert "Kata does not check quotes" in text
    for kind in ("skip", "waiver", "expected to be fixed", "accepted change"):
        assert kind in text, kind
    assert "beginAnswers" in text  # answers that never go in
    assert "<run>/" in text and "not in the repository" in text  # where the full log is
    assert "may hold" in _flat(_text(REPORT)) and "kata-closeout" in _text(REPORT)


def test_l17_claude_code_commits_by_itself_and_registers_it():
    section = _section(CLOSEOUT, END)
    [record] = [call for call in _ops(section) if call.op == "record-commit"]
    assert "--kind closeout" in record.text
    for name in krun_commit.TRAILERS["closeout"]:
        assert f"{name}: " in section, name


def test_l17_the_telemetry_row_needs_the_word_that_the_code_looks_for():
    section = _section(CLOSEOUT, END)
    [question] = [call for call in _ops(section) if call.op == "question" and krun_commit._LEDGER in call.text]
    assert "--scope run" in question.text and "--option approve" in question.text
    assert '== "approve"' in inspect.getsource(krun_commit._refuse_unapproved_row)
    assert section.index("--name telemetry-row.json") < section.index("--option approve") < section.index("--file .planning/telemetry-ledger.md")


def test_l17_copies_in_the_main_checkout_are_named_compared_and_never_deleted():
    text = _flat(_section(CLOSEOUT, "## Copies left in the main checkout"))
    assert "git hash-object" in text and "git rev-parse" in text
    assert "before" in text and "pull" in text and "never deletes" in text
    assert "INTENT.md" in text and "kata.config" in text


def test_l34_nothing_is_published_while_the_push_block_stands():
    section = _section(CLOSEOUT, "### Decision 2 — Git actions (only if satisfied or explicitly requested)")
    text = _flat(section)
    assert "after krun close" in text and "push block" in text
    assert re.search(r"--incomplete[^.]*push block (stays|remains)", text)
    assert "krun never pushes" in text


def test_l24_an_unverified_run_is_put_before_the_operator():
    text = _flat(_section(CLOSEOUT, "### Decision 1 — Satisfaction"))
    assert "UNVERIFIED" in text and "by name" in text and "operator decides" in text


def test_the_debug_section_goes_to_the_new_places_too():
    """``kata-debrief`` still writes ``.kata/CLOSEOUT.md``; the closeout has to say which files are meant."""
    [section] = re.findall(r"\n## Step 3b.*?(?=\n## )", _text(CLOSEOUT), re.DOTALL)
    assert "kata-debrief" in section and "Step 2a" in section and "Step 2b" in section and "names the old places" in _flat(section)


# --- kata-understand, kata-defer, kata-handoff --------------------------------


def test_l5_the_map_goes_to_the_run_record():
    section = _section(UNDERSTAND, "## Output shape — the understand-map artifact")
    [save] = [call for call in _ops(section) if call.op == "save"]
    assert "--name understand.md" in save.text
    assert "<run>/understand.md" in section and "before" in _flat(section)


def test_l17_workers_return_entries_and_the_conductor_writes_them():
    section = _section(DEFER, "## Append discipline")
    text = _flat(section)
    assert "worker writes neither file" in text and "in its report" in text and "conductor" in text
    [commit] = [call for call in _ops(section) if call.op == "commit"]
    assert "--file DEFERRED.md" in commit.text and "--file ASSUMPTIONS.md" in commit.text
    assert "before the evaluator" in text and "integration worktree" in text


def test_l17_the_handoff_lives_in_the_integration_worktree():
    heading = "## Where the handoff lies on a run with a run record"
    section = _section(HANDOFF, heading)
    text = _flat(section)
    assert "in the integration worktree, not in the operator's checkout" in text and "protocol/handoff.md" in text
    [commit] = [call for call in _ops(section) if call.op == "commit"]
    assert "--file .planning/HANDOFF.md" in commit.text
    assert "fingerprint" in text  # writing there while a judge works voids the result
    assert "run record" in text and "after that" in text  # a later decision


def test_the_limit_of_the_pre_compact_hook_is_stated():
    hook = _text("adapters/claude/hooks/kata-precompact.py")
    assert 'repo_root / ".planning" / "HANDOFF.md"' in hook and "find_handoff" not in hook
    text = _flat(_section(HANDOFF, "## Where the handoff lies on a run with a run record"))
    assert "pre-compact hook" in text and "looks only at .planning/HANDOFF.md" in text
