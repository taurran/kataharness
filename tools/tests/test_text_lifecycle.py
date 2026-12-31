"""The texts for starting, resuming, planning and building say what ``krun`` really does (plan task T24).

DESIGN section 2.4 (rows for these files), L1, L3, L5, L6, L8, L9, L10, L16, L23, L28, L34, L36, L41, L43. Where the code can
answer, a test asks the code: examples are parsed by the real readers, and names of fields, states and codes come from real calls.
"""
from __future__ import annotations

import inspect
import json
import re
import sys
from argparse import Namespace
from pathlib import Path

import pytest
import yaml
from krun_runkit import PLAN_PATH, SESSION, TASKS, make_run, plan_text
from krun_testkit import make_deps, plain_git
from test_codex_bindings import calls

import graph_gen
import kata_config
import kata_restore
import krun
import krun_checks
import krun_commit
import krun_plan
import krun_record
import krun_resume
import mutation_run
import ts_parse
from krun_env import Question, Refusal
from krun_record import open_run

ROOT = Path(__file__).resolve().parents[2]
LOOP = "skills/coordinate/kata-loop/SKILL.md"
INITIATE = "modules/initiation/kata-initiate/SKILL.md"
READINESS = "skills/coordinate/kata-readiness/SKILL.md"
ORIENT = "skills/handoff/kata-orient/SKILL.md"
SPRINT = "skills/coordinate/kata-sprint/SKILL.md"
BOOTSTRAP = "skills/coordinate/kata-bootstrap/SKILL.md"
TDD = "skills/execute/kata-tdd/SKILL.md"
RUBRIC = "skills/plan/kata-plan/RUBRIC.md"
GRAPH = "skills/plan/kata-graph/SKILL.md"
TYPESCRIPT = "skills/execute/kata-lang-profile/resources/typescript-javascript.md"
GITOPS = "skills/coordinate/kata-gitops/SKILL.md"
ALL = (LOOP, INITIATE, READINESS, ORIENT, SPRINT, BOOTSTRAP, TDD, RUBRIC, GRAPH, TYPESCRIPT, GITOPS)
#: Where a session can enter Kata. Each of them has to find an open run before it starts anything.
FRONT_DOORS = (LOOP, INITIATE, BOOTSTRAP)

RESUME, RESTORE = "## Resume flow: first in a new chat and after a compaction", "## Without a run record"


def _text(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _flat(text: str) -> str:
    """The text on one line, without emphasis, quote marks and code marks."""
    return re.sub(r"\s+", " ", re.sub(r"[*`]|^> ?", "", text, flags=re.MULTILINE))


def _section(rel: str, heading: str) -> str:
    """The text below the heading that starts like this, up to the next heading of the same or a higher level."""
    level, found, fenced = len(heading) - len(heading.lstrip("#")), None, False
    for line in _text(rel).splitlines(keepends=True):
        fenced ^= line.lstrip().startswith("```")
        if not fenced and found is None and line.startswith(heading):
            found = []
        elif found is not None:
            if not fenced and re.match(rf"#{{1,{level}}} ", line):  # in a code block it is a comment
                break
            found.append(line)
    assert found, f"{rel} has no heading {heading!r}"
    return "".join(found)


def _bullet(rel: str, start: str) -> str:
    """One list item, from its first words to the next item or paragraph of the same depth."""
    found = re.search(rf"^- \*\*{re.escape(start)}.*?(?=^- |^#|^\S|\Z)", _text(rel), re.DOTALL | re.MULTILINE)
    assert found, f"{rel} has no item {start!r}"
    return _flat(found[0])


def _blocks(rel: str, language: str) -> list[str]:
    return re.findall(rf"^[ ]*```{language}\n(.*?)^[ ]*```", _text(rel), re.DOTALL | re.MULTILINE)


def _operations(text: str) -> list[str]:
    return [call.op for call in calls(text)]


def _before(text: str, *words: str) -> None:
    """Each of ``words`` occurs, for the first time after the one before it."""
    places = [text.find(word) for word in words]
    assert -1 not in places and places == sorted(places), dict(zip(words, places, strict=True))


# --------------------------------------------------------------------------- #
# All files
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("rel, version", [
    (LOOP, "0.2.1"), (INITIATE, "0.9.0"), (READINESS, "0.3.0"), (ORIENT, "0.5.0"), (SPRINT, "0.2.0"), (BOOTSTRAP, "0.8.1"), (TDD, "0.5.1"),
    (GRAPH, "0.2.0"), (GITOPS, "0.2.1"),
])
def test_each_changed_skill_has_its_new_version(rel, version):
    assert yaml.safe_load(_text(rel).split("---\n")[1])["version"] == version


@pytest.mark.parametrize("rel", ALL)
def test_no_text_removes_work_or_records_of_others(rel):
    flat = _flat(_text(rel)).lower()
    for wrong in ("worktree prune", "force-delete", "branch -d ", "discarded, not reused", "cache is disposable", ".kata/ is disposable"):
        assert wrong not in flat, wrong


@pytest.mark.parametrize("rel", ALL)
def test_no_text_calls_an_unverified_surface_verified(rel):
    assert not re.search(r"(codex|windows|linux|jest)[^.]{0,60}\b(is|are|was|were) (fully )?(verified|proven)\b", _flat(_text(rel)), re.IGNORECASE)


@pytest.mark.parametrize("rel", FRONT_DOORS)
def test_l3_codex_reads_the_bindings_before_it_acts(rel):
    first = _text(rel).split("adapters/codex/BINDINGS.md")[0]
    assert len(first) < len(_text(rel)), "the bindings file is not named"
    assert not re.search(r"^## Phase [1-9]|^### 1\.", first, re.MULTILINE), "it is named only after the first phase"
    assert "current.json" in _text(rel), "nothing says where the installed copy is"


@pytest.mark.parametrize("rel", (READINESS, BOOTSTRAP, TYPESCRIPT))
def test_a11_5_every_example_of_test_runners_is_accepted(rel):
    given = [json.loads(block) for block in _blocks(rel, "json") if "testRunners" in block]
    if rel != READINESS:
        assert given, f"{rel} has no example"
    for config in given:
        kata_config.validate_core_config(config, set(), set())
        assert kata_config.validate_test_runners(config)


# --------------------------------------------------------------------------- #
# kata-orient: a new chat finds the run and starts no finished work again
# --------------------------------------------------------------------------- #


def test_a4_5_the_resume_flow_goes_from_finding_the_run_to_taking_it_over():
    flow = _section(ORIENT, RESUME)
    first = list(dict.fromkeys(_operations(flow[flow.index("1. **Find the run.**"):])))
    assert [op for op in first if op in ("preflight", "status", "resume", "task-start")][:3] == ["preflight", "status", "resume"]
    assert "begin" not in first and "start-checks" not in first
    if "task-start" in first:
        assert first.index("task-start") > first.index("resume")
    _before(_text(ORIENT), RESUME, RESTORE)


def test_a4_5_each_step_of_the_resume_flow_names_its_own_operation():
    steps = re.findall(r"^\d\. \*\*.*?(?=^\d\. |^\S|\Z)", _section(ORIENT, RESUME), re.DOTALL | re.MULTILINE)
    assert len(steps) == 5
    for step, operation in zip(steps, ("preflight", "status", "resume"), strict=False):
        assert operation in _operations(step), step[:40]
    assert "status" in _operations(steps[4]) and "`next`" in steps[4]


def test_a4_5_the_resume_flow_needs_no_hook():
    flow = _flat(_section(ORIENT, RESUME))
    assert "whether or not a hook" in flow
    assert not re.search(r"\b(when|if|once|after) (a|the) (\w+ )?hook (fires|fired|runs|ran|says|printed|injects)", flow, re.IGNORECASE)


def test_a4_5_the_description_leads_a_new_chat_here():
    """Codex and Claude Code choose a skill by its description."""
    description = yaml.safe_load(_text(ORIENT).split("---\n")[1])["description"].lower()
    for word in ("resume", "new chat", "compaction"):
        assert word in description, word


def test_a4_5_the_start_of_krun_is_given_whole():
    """A new chat knows nothing. ``krun`` refuses a start without these options."""
    [command] = [block for block in _blocks(ORIENT, "sh") if "krun.py" in block]
    assert re.match(r'"<set>/venv/bin/python" -I -S -B "<set>/tools/krun.py" status --repo "<main>" --run "<run-id>"\n', command)
    flow = _flat(_section(ORIENT, RESUME))
    assert "~/.kata-install/current.json" in flow and "outside the sandbox" in flow


def test_l9_another_session_asks_before_it_resumes():
    flow = _section(ORIENT, RESUME)
    _before(flow, "thisSession", "Has the old session ended, and are its programs gone?", "krun resume --operator-confirms")
    assert "own words" in flow and "confirm-resume" in flow


def test_l9_the_names_in_the_resume_flow_are_those_of_the_command(tmp_path, monkeypatch):
    for name in ("CODEX_THREAD_ID", "CODEX_SESSION_ID", "CLAUDE_CODE_SESSION_ID"):
        monkeypatch.delenv(name, raising=False)
    flow = _section(ORIENT, RESUME)
    assert "openRuns" in inspect.getsource(krun.preflight) and "`openRuns`" in flow
    deps = make_deps()
    made = make_run(tmp_path, worktree=True, deps=deps)
    with open_run(made.repo, made.run.dir.name, "another-session", write=False, deps=deps) as run:
        data = krun_resume.op_status(run, Namespace()).data
    assert data["open"] and not data["thisSession"]
    for name in ("thisSession", "next", "tasks", "questions"):
        assert name in data and f"`{name}`" in flow, name
    assert {"state", "next"} <= set(data["tasks"]["T1"])
    with pytest.raises(Question) as asked, open_run(made.repo, made.run.dir.name, "another-session", write=True, op="resume", deps=deps) as run:
        krun_resume.op_resume(run, Namespace(operator_confirms=None))
    assert f"`{asked.value.code}`" in flow


def test_l9_finished_work_is_never_started_again():
    flow = _flat(_section(ORIENT, RESUME))
    assert re.search(r"[Nn]ever (start|redo)[^.]*merged-and-checked|merged-and-checked[^.]*never (started|redone|done) again", flow)
    assert re.search(r"(board|handoff|memory)[^.]*(is|are) no reason to start", flow), "an old board or handoff could start a task again"
    assert "krun status before every dispatch" in flow


def test_l9_without_a_run_record_codex_stops_and_claude_code_restores():
    section = _flat(_section(ORIENT, RESTORE))
    _before(section, "On Codex", "stop", "On Claude Code", "kata_restore")
    codex = section[section.index("On Codex"):section.index("On Claude Code")]
    assert "kata_restore" not in codex and "report" in codex


def test_l9_the_restore_text_calls_the_functions_as_they_are():
    section = _section(ORIENT, RESTORE)
    for function in (kata_restore.restore, kata_restore.cleanup_stale_task):
        given = re.findall(rf"{function.__name__}\(([^)]*)\)", section)
        assert any("run_id" in one for one in given), function.__name__
        known = set(inspect.signature(function).parameters)
        for one in given:
            assert {word.split("=")[0].strip() for word in one.split(",")} - {"", "..."} <= known, one


def test_a4_5_the_cleanup_text_says_that_the_branch_is_renamed_and_kept(tmp_path):
    """The two sentences that were wrong, compared with what the function does."""
    made = make_run(tmp_path, host="claude")
    run_id = made.run.dir.name
    plain_git(made.repo, "branch", f"kata/{run_id}/task/T1")
    kata_restore.cleanup_stale_task(str(made.repo), "T1", run_id)
    short = plain_git(made.repo, "rev-parse", "--short", made.commit)
    assert plain_git(made.repo, "rev-parse", f"kata-salvage/T1-{short}") == made.commit
    cleanup = _flat(_section(ORIENT, "### C2 cleanup before re-dispatch"))
    assert "kata-salvage/<task_id>-<short-sha>" in cleanup and "renames" in cleanup.lower() and "kept" in cleanup
    assert not re.search(r"(?<!never )(?<!not )\b(deletes|deleted|discards|discarded)\b", cleanup), cleanup


def test_the_handoff_lookup_is_pointed_to():
    assert "Where to find the handoff" in _flat(_section(ORIENT, RESUME))


# --------------------------------------------------------------------------- #
# The front doors: kata-loop, kata-initiate, kata-readiness, kata-bootstrap
# --------------------------------------------------------------------------- #


def test_a_new_chat_in_the_loop_looks_for_an_open_run_first():
    text = _text(LOOP)
    _before(text, "### 0.", "### 1. INITIATION")
    step = _flat(_section(LOOP, "### 0."))
    assert "[[kata-orient]]" in step and "resume flow" in step and "[[kata-initiate]]" in step


@pytest.mark.parametrize("rel, heading", [(INITIATE, "## Phase 0"), (BOOTSTRAP, "## Phase 0")])
def test_the_first_phase_leaves_for_the_resume_flow_when_a_run_is_open(rel, heading):
    phase = _flat(_section(rel, heading))
    assert "[[kata-readiness]]" in phase and re.search(r"open run|run is open", phase)
    assert "[[kata-orient]]" in phase and "resume flow" in phase


def test_readiness_looks_for_an_open_run_before_anything_else_in_the_target():
    scope = _section(READINESS, "## Scope 2")
    _before(scope, "Open run", "clean working tree", "Re-entrant detection")
    item = _bullet(READINESS, "Open run")
    assert "krun preflight" in item and "openRuns" in item and "BLOCK" in item and "[[kata-orient]]" in item
    for answer in ("resume", "close", "stop"):
        assert answer in item
    assert "Unattended" in item


def _loop_back_rows(rel: str) -> dict[str, str]:
    heading = {LOOP: "### Path A", INITIATE: "### Loop-back consumption"}[rel]
    rows = [line for line in _section(rel, heading).splitlines() if line.startswith("|")][2:]
    return {_flat(row.split("|")[1]).strip(): row.split("|")[2] for row in rows}


@pytest.mark.parametrize("rel", (LOOP, INITIATE))
def test_l5_the_four_inputs_come_from_the_newest_run_record_first(rel):
    """A new run has to find what the last one saved, although that branch is not merged."""
    rows = _loop_back_rows(rel)
    assert len(rows) == 4
    places = " ".join(rows.values())
    for name in ("RESULT.json", "understand.md"):
        assert name in krun_record.SAVED_FILES
        _before(places, f"<run>/{name}", f".kata/{name}")
    _before(places, f"<run>/inputs/{krun_record.INTENT_INPUT}")
    [lessons] = [place for name, place in rows.items() if "Lessons" in name]
    _before(lessons, "git show", "LESSONS-LEARNED.md")
    assert "kata/<run-id>/integration" in lessons
    flat = _flat(_text(rel))
    assert "<common>/kata/runs/<run-id>/" in flat and "newest" in flat


def test_l5_the_recall_brief_reads_the_understand_map_from_the_run_record_too():
    [row] = [line for line in _text(INITIATE).splitlines() if line.startswith("| `understand_path`")]
    _before(row, "<run>/understand.md", ".kata/understand.md")


def test_l1_codex_may_conduct_and_offers_only_codex_workers():
    text = _flat(_text(INITIATE))
    assert "must remain host in v1" not in text and "must remain on the host in v1" not in text
    routing = _flat(_section(INITIATE, "### 2e."))
    assert re.search(r"Codex[^.]*(skip this phase|skip it)", routing) and "only Codex workers" in routing
    assert "Claude Code or Codex" in routing
    [row] = [line for line in _section(INITIATE, "### 2c.").splitlines() if line.startswith("| `codex`")]
    assert "this session" in row.lower()


def test_l43_bootstrap_offers_the_test_runners_and_asks_as_the_host_can():
    top = _flat(_text(BOOTSTRAP).split("## Phase 0")[0])
    assert re.search(r"Codex → (a )?numbered plain[- ]text", top) and "Claude → AskUserQuestion" in top
    offer = _flat(_section(BOOTSTRAP, "## Phase 3"))
    for word in ("testRunners", "rebuildable", "krun begin", "never installs a runner", "target.baselineGate"):
        assert word in offer, word
    written = offer[:offer.index("models.adaptive")]
    assert "testRunners" in written, "the list of fields that are written lacks it"


def test_readiness_does_not_call_unfinished_work_disposable():
    item = _bullet(READINESS, "Sprint-progression detection")
    assert "unfinished work" in item and "integration branch" in item and "git show" in item
    assert ".kata/state.json" in item


def test_l41_readiness_warns_about_the_three_gaps_of_the_map(tmp_path):
    (tmp_path / "a.go").write_text("package a\n", encoding="utf-8")
    (tmp_path / "b.ts").write_text("export const = ;\n", encoding="utf-8")
    meta = graph_gen.build_graph(tmp_path)["meta"]
    assert "unmappedFiles" in meta and "unparsedFiles" in meta
    item = _bullet(READINESS, "Gaps in the code map")
    for name in ("unmappedFiles", "unparsedFiles", "unresolvedImports"):
        assert name in item and name in _text("protocol/graph.md")
    assert "WARN" in item


def test_l9_readiness_restores_only_without_a_run_record_and_with_the_run_id():
    item = _bullet(READINESS, "Lost-run detection")
    assert "no run record" in item and "Claude Code" in item and "run_id" in item and "kata/<run-id>/integration" in item
    assert re.search(r"On Codex[^.]*stop", item)
    assert "renamed" in item and "kept" in item


def test_readiness_says_when_no_starting_check_runs():
    item = _bullet(READINESS, "Test files that Kata knows")
    assert "Python, TypeScript" in item and "JavaScript" in item and "WARN" in item and "no starting check" in item


def test_readiness_names_the_packages_that_the_operator_installs():
    scope = _flat(_section(READINESS, "## Scope 2"))
    assert re.search(r"npm and uv", scope) and "operator installs" in scope
    assert "git-lfs" in _flat(_section(READINESS, "## Scope 1"))


def test_readiness_stays_read_only():
    assert not {"Write", "Edit"} & set(yaml.safe_load(_text(READINESS).split("---\n")[1])["allowed-tools"])
    assert set(_operations(_text(READINESS))) <= {"verify-install", "preflight", "status"}


# --------------------------------------------------------------------------- #
# kata-sprint
# --------------------------------------------------------------------------- #


def test_l6_a_sprint_series_is_one_run_and_only_sweeps_in_between():
    section = _section(SPRINT, "## One run for the whole series")
    flat = _flat(section)
    assert "one run" in flat and "final sprint" in flat and "last passing" in flat
    assert re.search(r"krun sweep[^.]*(not|never) krun close", flat)
    steps = [flat.index(step) for step in ("krun start-checks --plan", "freeze commit", "krun task-start")]
    assert steps == sorted(steps) and "no second krun begin" in flat and "task ids that no earlier sprint" in flat


def test_l24_a_series_does_not_go_on_past_unverified():
    stop = _flat(_section(SPRINT, "### Stop-side"))
    assert re.search(r"UNVERIFIED[^.]*neither", stop) and re.search(r"UNVERIFIED[^.]*(STOP|stop)", stop)
    gate = _flat(_section(SPRINT, "### Resume-side"))
    assert re.search(r"verdict is PASS", gate), "UNVERIFIED could count as a green gate"
    assert "UNVERIFIED" in gate


def test_am63_the_text_about_another_plan_is_what_the_command_does(tmp_path, monkeypatch):
    """After the freeze a run takes no plan that ``start-checks`` has not checked. The text may not promise more."""
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SESSION)
    made = make_run(tmp_path, host="claude", worktree=True, codexBuilds=False)
    place = Path(made.run.record["integration"]["path"])
    (place / PLAN_PATH).write_text(plan_text({**TASKS, "T3": ["c.txt"]}), encoding="utf-8")
    run_id = made.run.dir.name
    plain_git(place, "commit", "-qam", f"next plan\n\nKata-Run: {run_id}\nKata-Kind: freeze")
    commit = plain_git(place, "rev-parse", "HEAD")
    with pytest.raises(Refusal) as refused:
        krun_commit.op_record_commit(made.run, Namespace(kind="freeze", commit=commit, task=None))
    assert refused.value.code == "other-plan"
    section = _flat(_section(RUBRIC, "## A frozen plan does not change"))
    assert "other-plan" in section and "new run" in section and "operator" in section and "next sprint" in section
    assert re.search(r"start-checks has not checked never becomes", _flat(_section(SPRINT, "## One run for the whole series")))


# --------------------------------------------------------------------------- #
# kata-tdd
# --------------------------------------------------------------------------- #


def test_l29_proofs_name_the_interpreter():
    section = _section(TDD, "### Running the PROVE step with mutation_run")
    assert "sys.executable" not in "".join(_blocks(TDD, "python")), "that is the Python of the script, not of the project"
    assert "project's own environment" in section and "bare `python`" in section
    assert "KATA_CHECK_PYTHON" in _section(TDD, "## On Codex")
    for block in _blocks(TDD, "python"):
        compile(block, TDD, "exec")


@pytest.mark.skipif(sys.platform == "win32", reason="Windows unverified")
def test_l23_the_example_proof_is_accepted_and_bites(tmp_path, monkeypatch):
    """The spec in the text, given to the command's own reader and then really run."""
    [block] = [block for block in _blocks(TDD, "json") if "asserted_line" in block]
    [spec] = krun_checks._read_specs([block])
    source = tmp_path / spec["source_path"]
    source.parent.mkdir(parents=True)
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'sample'\nversion = '0'\n", encoding="utf-8")
    source.write_text(f"def total(values):\n    result = 0\n    for value in values:\n{spec['asserted_line']}\n    return result\n", encoding="utf-8")
    test = tmp_path / spec["tests"][0].split("::")[0]
    test.parent.mkdir(parents=True, exist_ok=True)
    name = spec["tests"][0].split("::")[1]
    test.write_text(
        f"import sys\nfrom pathlib import Path\nsys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))\n"
        f"from {source.stem} import total\n\n\ndef {name}():\n    assert total([1, 2]) == 3\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("KATA_CHECK_PYTHON", sys.executable)
    monkeypatch.setenv("KATA_COPY_ROOT", str(tmp_path / ".kata" / "copies"))
    (tmp_path / ".kata" / "copies").mkdir(parents=True)
    [record] = mutation_run.prove_many([spec])
    assert record["testWentRed"] and record["nonVacuous"]


def test_l16_a_codex_worker_commits_nothing():
    section = _flat(_section(TDD, "## On Codex"))
    assert re.search(r"[Mm]ake no commit", section) and "conductor" in section
    assert "also when" in section, "the checkpoint mandate could override it"
    cadence = _flat(_section(TDD, "## Checkpoint cadence"))
    assert re.search(r"Codex worker[^.]*(never|no)", cadence[:900])
    assert "krun" not in _operations(_section(TDD, "## On Codex")), "a worker does not call the command"
    assert not _operations(_section(TDD, "## On Codex"))


def test_l36_long_programs_go_through_the_launcher():
    section = _section(TDD, "## On Codex")
    assert re.search(r'krun_launch\.py"? -- <program>', section) and "end every program" in _flat(section).lower()
    assert "install no package" in _flat(section).lower()


# --------------------------------------------------------------------------- #
# RUBRIC.md: the plan
# --------------------------------------------------------------------------- #


def _example_plan() -> str:
    [block] = [block for block in _blocks(RUBRIC, "yaml") if "status:" in block]
    return block


def test_a5_1_the_example_plan_is_accepted_as_a_run_on_codex_reads_it():
    plan = krun_plan.parse_plan(_example_plan(), "PLAN.md", codex_builds=True)
    kinds = {name for entries in plan.verify.values() for entry in entries for name in entry}
    assert kinds == {"runner", "args", "command"}
    assert any(plan.build_outputs.values()) and any(plan.fixes_tests.values()) and plan.installs


def test_the_runner_of_the_example_plan_is_declared_in_the_example_config():
    plan = krun_plan.parse_plan(_example_plan(), "PLAN.md")
    used = {entry["runner"] for entries in plan.verify.values() for entry in entries if "runner" in entry}
    declared = {runner["id"] for block in _blocks(BOOTSTRAP, "json") if "testRunners" in block for runner in json.loads(block)["testRunners"]}
    assert used and used <= declared


def test_l8_each_new_field_is_explained():
    section = _flat(_section(RUBRIC, "## Checks, build outputs and installs"))
    for field in ("verify", "build_outputs", "fixes_tests", "installs"):
        assert re.search(rf"- {field}:", section), field
    for rule in ("required for every task when Codex builds", "runs alone", "testRunners", "from the top of the project", "never recommend"):
        assert rule in section, rule


def test_l28_the_plan_text_says_who_installs():
    section = _flat(_section(RUBRIC, "## Checks, build outputs and installs"))
    assert "npm" in section and "uv" in section and "operator installs" in section


def test_l42_contract_authors_get_the_rules_for_typescript():
    section = _flat(_section(RUBRIC, "## Contract edges"))
    for word in ("index.ts", "// KATA-CONTRACT-STUB", "every exported"):
        assert word in section, word


# --------------------------------------------------------------------------- #
# kata-graph and the language notes
# --------------------------------------------------------------------------- #


def test_l41_the_graph_text_names_what_the_producer_reads(tmp_path):
    section = _section(GRAPH, "## Tree-sitter floor producer")
    for suffix in ts_parse.SUFFIXES:
        assert f"`*{suffix}`" in section, suffix
    source = "export function f(): void {}\nexport class C { m(): void {} }\nexport interface I {}\nexport type T = string;\nexport enum E { A }\n"
    (tmp_path / "a.ts").write_text(source, encoding="utf-8")
    kinds = {node["symKind"] for node in graph_gen.build_graph(tmp_path)["nodes"] if node.get("symKind")}
    assert kinds == {"function", "class", "method", "interface", "type", "enum"}
    for kind in kinds:
        assert kind in section, kind


def test_the_graph_is_built_with_the_python_of_the_tools_environment():
    section = _section(GRAPH, "## Tree-sitter floor producer")
    command = next(line for line in section.splitlines() if "graph_gen.py" in line and "--root" in line)
    assert "uv run" not in section and "tools/.venv" in section and "-B" in command
    options = set(re.findall(r"--[a-z]+", command))
    assert options == {"--root", "--out", "--prev"}


def test_l43_the_language_notes_declare_a_runner():
    section = _flat(_section(TYPESCRIPT, "## Runners and packages in a Kata run"))
    assert "testRunners" in section and "list" in section and "never installs a runner" in section
    kinds = {runner["kind"] for block in _blocks(TYPESCRIPT, "json") for runner in json.loads(block)["testRunners"]}
    assert kinds and kinds <= {"vitest", "jest"}


def test_l28_the_language_notes_say_who_installs_packages():
    section = _flat(_section(TYPESCRIPT, "## Runners and packages in a Kata run"))
    for word in ("node_modules", "links", "npm", "operator installs", "pnpm", "Yarn", "Bun", "only after the operator approved"):
        assert word in section, word
    assert re.search(r"[Dd]o not (run|start) (an|any) install", section)


# --------------------------------------------------------------------------- #
# kata-gitops
# --------------------------------------------------------------------------- #


def test_l10_branch_names_carry_the_run_id():
    branch = _flat(_section(GITOPS, "## 1. Branch"))
    assert "kata/<run-id>/integration" in branch and "kata/<run-id>/task/<task>" in branch


def test_l34_the_push_block_is_waited_for_and_not_gone_around():
    section = _flat(_section(GITOPS, "### The push block of an open run"))
    assert "pre-push" in section and "krun close" in section and "final sprint" in section
    assert re.search(r"[Nn]ever[^.]*--no-verify", section)
    assert re.search(r"never replace[sd]?", section), "an existing hook of the project stays"
    push = _flat(_section(GITOPS, "## 3. Push the branch"))
    assert "push block" in push


# --------------------------------------------------------------------------- #
# What the first real run on Claude Code found
# --------------------------------------------------------------------------- #

DESIGN_DOC = "skills/plan/kata-design-doc/SKILL.md"
GRILL = "skills/plan/kata-grill/RUBRIC.md"
EVALUATE = "skills/evaluate/kata-evaluate/SKILL.md"


@pytest.mark.parametrize("rel", [GRILL, "skills/plan/kata-grill/resources/DECISION-LEDGER.md", DESIGN_DOC, "skills/evaluate/kata-review/RUBRIC.md"])
def test_a_locked_absolute_needs_a_scope_before_the_freeze(rel):
    text = _flat(_text(rel)).lower()
    assert '"never"' in text and '"any"' in text and "scope" in text


def test_a_scope_never_leaves_out_what_an_attacker_can_reach():
    assert "attacker can reach always counts as real" in _flat(_text(GRILL))
    assert "attacker can reach always belongs in the scope" in _flat(_text("skills/evaluate/kata-review/RUBRIC.md"))


def test_the_evaluator_waves_no_violated_decision_through():
    drift = _flat(_section(EVALUATE, "## Rubric")).partition("3. No drift.")[2].partition("4. Ownership respected.")[0]
    assert "inside the scope is NEEDS_WORK, however small" in drift
    assert "without a stated scope holds as written" in drift and "still NEEDS_WORK" in drift
    assert "only by a recorded decision of the operator" in drift and "disclosed it is not enough" in drift


def test_the_authors_of_design_and_plan_are_started_with_the_agent_tool():
    start = _flat(_section(DESIGN_DOC, "## Precondition"))
    assert "Claude Code: Agent. Codex: spawn_agent" in start and "Not with tools/kata_dispatch.py and not in a worktree" in start
    assert "authored-artifact-gate.md" in start, "the conductor still checks what it did not write"
    for tier in ("essential", "standard", "advanced"):
        plan = _flat(_section(f"skills/plan/kata-plan-{tier}/SKILL.md", "## Precondition"))
        assert "[[kata-design-doc]] (Precondition)" in plan and "authored-artifact-gate.md" in plan
        assert 'sandbox="write"' not in plan


@pytest.mark.parametrize("rel", [GRILL, BOOTSTRAP, INITIATE])
def test_a_subagent_does_not_answer_for_the_operator(rel):
    text = _flat(_text(rel))
    assert "If you are a subagent, you cannot ask the operator." in text and re.search(r"[Nn]ever answer (it|one) yourself", text)


def test_the_board_lies_where_krun_reads_it():
    assert "snapshot_board(str(run.repo))" in inspect.getsource(sys.modules["krun_worktree"])
    for rel in ("skills/coordinate/kata-board/SKILL.md", "skills/coordinate/kata-orchestrate/SKILL.md"):
        assert "<main>/.kata/board.md" in _text(rel), rel


def test_elevate_with_nobody_to_ask_is_one_ledger_line():
    for rel in (GRILL, "skills/plan/kata-grill/resources/DECISION-LEDGER.md"):
        text = _flat(_text(rel))
        assert '"ELEVATE not posed: nobody to ask"' in text and "unattended run" in text, rel


def test_no_text_names_the_skill_kata_freeze():
    """It never existed. The conductor records the approval."""
    for folder in ("skills", "modules", "protocol"):
        for path in (ROOT / folder).rglob("*.md"):
            assert not re.search(r"\bkata-freeze\b", path.read_text(encoding="utf-8")), path
    assert "after the operator's approval, the conductor records" in _flat(_text("protocol/dependencies.md"))
