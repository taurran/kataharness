"""The conductor's text names the right command at the moment where the conductor acts (T22).

DESIGN section 2.4 (rows for ``kata-orchestrate`` and ``kata-worktree``), L1 to L3, L9, L10, L14, L16 to L19, L21,
L24, L30, L32, L36, L38. The tests look at the section in which a step stands and at the order of the calls there.
That a session follows the text can only be seen in a real run.
"""
from __future__ import annotations

import re
import shlex
from pathlib import Path

import pytest
from test_codex_bindings import calls, problems

import install_set
import krun
from krun_env import Refusal

ROOT = Path(__file__).resolve().parents[2]
ORCHESTRATE = "skills/coordinate/kata-orchestrate/SKILL.md"
WORKTREE = "skills/coordinate/kata-worktree/SKILL.md"


def _text(rel: str = ORCHESTRATE) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _flat(text: str) -> str:
    """The text on one line, without emphasis and code marks."""
    return re.sub(r"\s+", " ", re.sub(r"[*`]|^\s*> ?", "", text, flags=re.MULTILINE))


def _section(heading: str, rel: str = ORCHESTRATE) -> str:
    """The text below ``heading``, up to the next heading of the same or a higher level."""
    level = len(heading) - len(heading.lstrip("#"))
    _, found, rest = _text(rel).partition(f"\n{heading}\n")
    assert found, f"{rel} has no heading {heading!r}"
    return re.split(rf"\n#{{1,{level}}} ", rest)[0]


def _cut(text: str, start: str, end: str) -> str:
    """The part of ``text`` from ``start`` up to ``end``. Both must be there, and ``start`` only once."""
    assert text.count(start) == 1, start
    part = text.partition(start)[2]
    assert end in part, end
    return start + part.partition(end)[0]


def _ops(text: str) -> list[str]:
    """The calls of a text in their order, each as its operation with its ``--kind``, ``--level`` or ``--role``."""
    result = []
    for call in calls(text):
        chosen = re.search(r"--(?:kind|level|role) ([\w-]+)", call.text)
        result.append(f"{call.op} {chosen[1]}" if chosen else call.op)
    return result


def _in_order(text: str, *wanted: str) -> None:
    """The first call of each kind comes after the first call of the one before."""
    found = _ops(text)
    places = [found.index(one) if one in found else pytest.fail(f"no call {one!r} in {found}") for one in wanted]
    assert places == sorted(places), list(zip(wanted, places, strict=True))


def _loop_step(number: int) -> str:
    """One numbered step of the loop."""
    starts = {1: "\n1. **Isolate.**", 2: "\n2. **Orient, then dispatch", 3: "\n3. **Gate each task", 4: "\n4. **Integrate.**",
              5: "\n5. **The checkpoint"}
    ends = {1: starts[2], 2: starts[3], 3: starts[4], 4: "\n**Steering channel", 5: "\n## "}
    return _cut(_text(), starts[number], ends[number])


def _gate_step(number: int) -> str:
    gate = "\n" + _section("### The steps of the gate") + "\n9. "
    found = re.search(rf"\n{number}\. .*?(?=\n{number + 1}\. )", gate, re.DOTALL)
    assert found, number
    return found[0]


def _table(text: str) -> dict[str, list[str]]:
    """The rows of the first table of a text, by their first cell."""
    rows = [[cell.strip() for cell in re.split(r"(?<!\\)\|", line)[1:-1]] for line in text.splitlines() if line.startswith("|")]
    return {row[0]: row[1:] for row in rows[2:]}


# --- Both files ---------------------------------------------------------------


@pytest.mark.parametrize("rel, old, new", [(ORCHESTRATE, "0.20.0", "0.20.1"), (WORKTREE, "0.3.0", "0.3.1")])
def test_the_versions_rose(rel, old, new):
    assert f"\nversion: {new}\n" in _text(rel) and f"version: {old}" not in _text(rel)


@pytest.mark.parametrize("rel", [ORCHESTRATE, WORKTREE])
def test_l32_every_call_is_taken_by_the_parser_as_it_is_written(rel):
    """A shortened mention may leave options out; a wrong value or option may not. Each operation has one whole call here."""
    parser, short, whole = krun._parser()[0], {}, set()
    assert problems(_text(rel)) == []
    for call in calls(_text(rel)):
        words = shlex.split(re.sub(r"<[^>]*>", "1", call.text.replace("<host>", "claude")))
        fixed = ["--repo", "x"] + ([] if call.op in ("begin", "preflight", "reclaim", "verify-install") else ["--run", "x"])
        try:
            parser.parse_args([words[0], *([] if "--repo" in words else fixed), *words[1:]])
        except Refusal as refusal:
            assert "required" in refusal.message, (call.text, refusal.message)
            short[call.op] = call.text
        else:
            whole.add(call.op)
    if rel == ORCHESTRATE:
        assert set(short) <= whole, {op: text for op, text in short.items() if op not in whole}
        assert set(krun.operations()) - whole <= {"reclaim", "verify-install"}


@pytest.mark.parametrize("rel", [ORCHESTRATE, WORKTREE])
@pytest.mark.parametrize("phrase", [
    "worktree prune", "worktree remove", "worktree add", "remove+prune", "removed+pruned", "git reset", "lone sequential task",
    "sequential single-task waves may share", "non-claude orchestrator", "deferred (ld11)", "ships only the claude adapter",
    "only shipped dispatch adapter", "kata_dispatch.py:",
])
def test_old_instructions_are_gone(rel, phrase):
    assert phrase not in _flat(_text(rel)).lower()


@pytest.mark.parametrize("rel", [ORCHESTRATE, WORKTREE])
def test_stride_e_no_way_around_the_command_or_the_sandbox(rel):
    """Force, skipped hooks, another sandbox mode or a hand-made worktree may only appear in a sentence that forbids it."""
    text = _flat(_text(rel))
    assert not re.search(r"--no-verify|--force\b|danger-full-access|core\.hooksPath|--dangerously|rm -rf", text)
    around = re.findall(r"[^.]*\b(?:by hand|bypass\w*|workaround|way around|instead of krun|without krun)\b[^.]*", text, re.IGNORECASE)
    assert around and all(re.search(r"\b(never|no|not)\b", one, re.IGNORECASE) for one in around), around


# --- The command, the host and the questions ----------------------------------


def test_row_1_and_2_the_host_is_claude_or_codex_and_codex_reads_its_bindings():
    text = _flat(_section("## The run command: krun"))
    assert "`claude` or `codex`" in _section("## The run command: krun")
    assert "adapters/codex/BINDINGS.md" in text and "again after a compaction" in text
    assert "The conductor and initiation skills load it before acting when the host is Codex" in text
    assert "adapters/codex/BINDINGS.md" in _cut(_text(), "\nallowed-tools:", "\nsource:")
    assert "adapters/codex/BINDINGS.md" in _cut(_loop_step(2), "2. **Orient", "AO hook")
    guard = _flat(_cut(_text(), "**Roles load-guard", "**`inlineEval` load-guard"))
    assert '"claude" or "codex"' in guard and "host_platform" in guard


def test_l30_a_missing_or_old_command_stops_worktree_creation_with_the_reinstall_command():
    text = _flat(_section("### If the command is missing or too old"))
    assert "sh install.sh --platform <host>" in text and "install.ps1" in text
    assert f"schema that krun preflight returns is lower than {install_set.SCHEMA}," in text
    assert "no worktree" in text and "Never make a worktree by hand" in text
    assert "sh install.sh --platform " in krun._reinstall("codex")


def test_exit_codes_are_told_where_the_command_is_introduced():
    rows = _table(_section("### Exit codes"))
    assert set(rows) == {"0", "1", "2", "3", "4", "5", "6", "70"}
    assert "Never look for a way around it" in rows["2"][0]
    assert "Ask the operator" in rows["3"][0] and "outside the sandbox" in rows["4"][0] and "krun resume" in rows["70"][0]


def test_a_question_is_recorded_and_answered_before_the_call_is_repeated():
    section = _section("### Exit 3: the operator decides")
    _in_order(section, "question", "answer", "choice skip-test")
    steps = re.findall(r"^\d\. .*?(?=^\d\. |^\S)", section + "\nx", re.DOTALL | re.MULTILINE)
    assert "krun question" in steps[0] and "repeat the call" in _flat(steps[-1]).lower()
    text = _flat(section)
    assert 'begin again with all its options and --accept <code>="<the operator\'s own words>"' in text
    assert "Only the operator answers" in text and "STEERING.md" in text
    assert re.search(r"[Ss]top[^.]*krun close", text)


def test_c_b1_the_host_table_names_every_operation_that_differs():
    rows = _table(_section("### What differs by host"))
    assert set(rows) == {
        "`start-checks`", "Task commit", "Freeze, contract and closeout commit", "Task, integration and mutation check", "Evaluation check",
        "`krun commit`", "`krun integration-check`, `krun check`", "`krun record-commit`", "`krun record-check`",
    }
    assert all(len(cells) == 3 for cells in rows.values())
    claude, mixed, codex = rows["Freeze, contract and closeout commit"]
    assert claude.index("ordinary commit") < claude.index("krun record-commit") and "krun commit" in mixed and "krun commit" in codex
    claude, mixed, codex = rows["Task commit"]
    assert claude.index("worker") < claude.index("krun record-check") < claude.index("krun record-commit")
    assert mixed.index("krun record-check") < mixed.index("krun task-commit") and "record" not in codex
    claude, _, codex = rows["Evaluation check"]
    assert ".kata/reports/" in claude and "never over `RESULT.json`" in claude and "krun check --level evaluation" in codex
    for name in ("`krun commit`", "`krun integration-check`, `krun check`"):
        assert rows[name][0].startswith("refused")
    for name in ("`krun record-commit`", "`krun record-check`"):
        assert rows[name][2].startswith("refused")


def test_a4_5_resuming_does_not_depend_on_a_hook():
    section = _section("### After a new chat or a compaction")
    _in_order(section, "preflight", "status", "resume", "close-old")
    assert "\n3. `krun status` changes nothing" in section and "\n4. `krun resume` repairs" in section
    text = _flat(section)
    assert "whether or not a hook fired" in text and "merged-and-checked" in text
    assert text.index("Ask the operator") < text.index("--operator-confirms")
    assert "kata_restore.py" in text and "stop and report" in text


# --- Preconditions and phases before the loop ---------------------------------


def test_row_3_freeze_and_contract_commits_go_through_the_command():
    check = _cut(_text(), "**(a) Contract materialized + PLAN committed at freeze.**", "**(b) Pins are fresh.**")
    assert "freeze commit" in _flat(check) and "Run start" in check
    route = _cut(_text(), "**Contract-surface supersede route", "**Human-required**")
    _in_order(route, "commit contract", "record-commit contract", "task-start")
    for name in ("Kata-Supersede: <contract>@<new hash>", "Kata-Invalidated: <task>", "Kata-Run: <run-id>", "Kata-Kind: contract"):
        assert name in route, name


def test_row_4_dependent_tests_come_from_the_function_for_both_languages():
    text = _flat(_cut(_text(), "**Dependent-test-file derivation (R6):**", "\n\n"))
    assert "contract_gate.find_test_files" in text and "Python and TypeScript" in text and "pytest config" not in text
    assert "EMPTY" in text and "never silently treated as vacuously honest" in text


def test_row_5_debug_fixes_use_the_command_for_worktree_and_merge():
    phase = _text().partition("\n## Fix-application phase")[2].partition("\n## ")[0]
    assert "task-start" in _ops(_cut(phase, "2. **Worktree**", "3. **Fix**"))
    assert "integrate" in _ops(_cut(phase, "6. **Apply or DEFER**", "(Debug-mode only"))
    assert ".kata/CLOSEOUT.md" not in phase and ".kata/closeout.html" not in phase


def test_row_6_benchmark_copies_are_recorded():
    phase = _text().partition("\n## Benchmark setup phase")[2].partition("\n## ")[0]
    clone = _cut(phase, "2. **Clone the immutable control per arm**", "**Definition write (A2):**")
    assert "krun register-copy --purpose benchmark --path <absolute folder>" in clone


# --- The loop -----------------------------------------------------------------


def test_row_7_the_run_starts_in_the_order_of_the_design():
    section = _section("### Run start")
    _in_order(section, "preflight", "begin", "start-checks", "commit freeze", "record-commit freeze", "task-start")
    for call in calls(section):
        if call.op == "begin":
            assert "--goal-paused" in call.text and ("--worktree-root" in call.text) == ("--host claude" in call.text)
    assert _text().index("\n### Run start\n") < _text().index("\n1. **Isolate.**")


def test_a_b6_start_checks_is_repeated_with_the_same_scan_until_it_exits_0():
    text = _flat(_section("### Run start"))
    assert "Repeat it after each answer, with the same --plan and the same --scan, until it exits 0" in text
    codes = _table(_section("### Run start"))
    assert set(codes) == {"`starting-check-failed`", "`import-origins`", "`scan-required`", "`signing-failed`", "`hook-not-passed`"}
    source = "".join((ROOT / "tools" / name).read_text(encoding="utf-8") for name in ("krun_start.py", "krun_hooks.py"))
    assert all(f'"{code.strip("`")}"' in source for code in codes)


def test_am_63_a_changed_plan_needs_a_new_run():
    assert "needs a new run" in _flat(_section("### Run start"))
    assert "needs a new run" in _flat(_section("## Escalation (the no-re-plan escape valve)"))


def test_l2_ready_work_is_started_and_the_turn_does_not_end():
    text = _flat(_text().partition("\n## The loop\n")[2].partition("\n### Run start\n")[0])
    assert "Start each ready task without being asked" in text
    assert re.search(r"Do not end your turn while ready work remains\. The one exception is an open question", text)


def test_row_8_every_task_gets_its_own_worktree_from_the_command():
    step = _loop_step(1)
    assert "every task" in _flat(step).lower() and "task-start" in _ops(step)
    assert "no-free-slot" in step and "runs-alone" in step


def test_b_m2_status_comes_before_every_dispatch_in_the_step_that_dispatches():
    head = _cut(_loop_step(2), "2. **Orient", "AO hook")
    assert re.search(r"before every dispatch,? run krun status", _flat(head), re.IGNORECASE)
    _in_order(head, "status", "task-start")


def test_row_9_checkpoints_are_off_for_codex_workers_and_kata_says_so():
    text = _flat(_cut(_loop_step(2), "**Checkpoint mandate", "**Dispatch budget line"))
    assert re.search(r"Codex workers: off", text) and "makes no commit" in text and "board NOTE" in text


def test_row_10_three_codex_workers_and_replacement_only_after_the_stop_is_settled():
    loop = _text().partition("\n## The loop\n")[2].partition("\n## ")[0]
    assert "At most 3 Codex workers" in _flat(loop)
    replace = _cut(loop, "**Replacing a worker.**", "\n3. **Gate each task")
    text = _flat(replace)
    assert text.index("settled") < text.index("--retry") and "new worktree" in text and "§ Kill bindings" in text


def test_row_11_codex_checks_hooks_and_commit_are_one_call():
    step = _cut(_loop_step(3), "**How the finished work is checked and committed.**", "**Security scan is tool-agnostic")
    parts = {name: _cut(step + "\n   - **end", f"- **{name}:**", "\n   - **") for name in (
        "Codex conducts", "Claude Code conducts, Claude worker", "Claude Code conducts, Codex worker")}
    assert _ops(step)[0] == "task-stopped"
    codex = parts["Codex conducts"]
    assert _ops(codex) == ["task-commit", "task-start"] and "--continue" in codex
    claude = parts["Claude Code conducts, Claude worker"]
    assert _ops(claude)[:2] == ["record-check task", "record-commit task"]
    assert _flat(claude).index("The worker has committed") < _flat(claude).index("krun record-check")
    mixed = parts["Claude Code conducts, Codex worker"]
    assert mixed.index("git add -f") < mixed.index("krun record-check") < mixed.index("krun task-commit")


def test_a_b7_both_reasons_for_a_later_skip_are_named_where_the_limit_is_reached():
    text = _section("### When a test cannot be made to pass")
    reasons = [call.text for call in calls(text) if call.op == "choice"]
    assert [re.search(r"--reason ([\w-]+)", one)[1] for one in reasons] == ["fix-limit", "sandbox-refused"]
    flat = _flat(text)
    assert "Unattended" in flat and "krun question --scope task" in flat and "krun does not count" in flat
    assert flat.index("Codex conducts") < flat.index("--reason fix-limit") and "krun refuses these skips" in flat.partition("Claude Code conducts:")[2]
    assert "### When a test cannot be made to pass" in _text().partition("\n## Final gate\n")[2]


def test_l28_packages_are_installed_only_after_approval_of_what_was_shown():
    text = _flat(_cut(_loop_step(3), "**New packages.**", "**Security scan is tool-agnostic"))
    first, second = text.index("krun install-packages --task <task>."), text.index("--approved")
    assert first < text.index("exactly") and first < second
    assert "npm and uv" in text and "the operator installs" in text and "--continue" in text


def test_row_12_merge_trailer_and_snapshot_are_one_call_and_the_check_follows():
    step = _loop_step(4)
    _in_order(step, "integrate", "integration-check", "record-check integration", "task-start")
    text = _flat(step)
    assert "Kata-Task" in text and "board snapshot" in text and "merge-conflict" in text
    after = _loop_step(5)
    assert "krun integrate" in after and "Do not call kata_trail.snapshot_board yourself" in _flat(after)


def test_row_13_a_stopped_attempt_is_kept_and_its_replacement_has_a_new_path():
    reroll = _flat(_cut(_text(), "- `reroll` ⇒", "**Liveness-clock semantics"))
    assert "is kept" in reroll and "new worktree" in reroll and "--retry" in reroll
    route = _flat(_cut(_text(), "**Contract-surface supersede route", "**Human-required**"))
    assert "is kept" in route and "new worktree" in route


def test_row_14_the_codex_stop_binding_interrupts_asks_and_checks_from_outside():
    section = _section("### Kill bindings (M4-L2 as amended — per-PLATFORM degrade)")
    codex = _flat(_cut(section, "**Codex host**", "\n- **"))
    assert codex.index("interrupt") < codex.index("ask it to end every program") < codex.index("krun stop-check") and "BINDINGS.md" in codex
    assert "Only confirmed allows a replacement" in _flat(section)
    assert "--host-confirmed" in _cut(section, "**Claude host**", "\n- **")


def test_row_15_dispatch_roles_and_fallback():
    section = _text().partition("\n## Cross-model dispatch")[2].partition("\n## ")[0]
    assert "tools/kata_dispatch.py" in section and "plan_path" in section
    rows = _table(section)
    assert "conducting host" in rows["`orchestrator`"][0].lower() and "conducting host" in rows["`evaluator`"][0].lower()
    fallback = _flat(_cut(section, "**LD7 — Host fallback:**", "\n\n"))
    assert "new worktree" in fallback and "krun task-start --task <task> --retry" in fallback


# --- The gate and the end -----------------------------------------------------

GATE = ("commit closeout", "integration-check", "check mutation", "fingerprint evaluator", "check evaluation", "verdict",
        "fingerprint red-team", "save", "sweep", "close")


def test_c_b2_row_16_the_gate_order_puts_the_mutation_check_before_the_evaluator():
    order = _section("### Order at the gate")
    _in_order(order, *GATE)
    assert "last commit" in _flat(order) and "RESULT.json" in order
    assert "any commit other than the closeout commit of step 6, begin again at 2" in _flat(order)
    assert "fingerprint evaluator" not in _ops(_gate_step(1) + _gate_step(2) + _gate_step(3) + _gate_step(4))
    _in_order(_gate_step(5), "fingerprint evaluator", "check evaluation", "record-check evaluation", "verdict")
    _in_order(_gate_step(2), "check mutation", "register-copy", "record-check integration", "record-check mutation")


def test_row_16_every_result_of_the_verdict_has_its_next_step():
    step = _gate_step(5)
    rows = _table(re.sub(r"^ +\|", "|", step, flags=re.MULTILINE))
    assert set(rows) == {"`PASS`", "`UNVERIFIED`", "`NEEDS_WORK`", "`void`"}
    assert "step 7" in rows["`PASS`"][0] and "step 7" in rows["`UNVERIFIED`"][0] and "step 6" in rows["`NEEDS_WORK`"][0]
    assert "krun restore-integration" in rows["`void`"][0]
    text = _flat(step)
    assert "--unverified" in text and "only a skipped test covers" in text
    assert "detects" in text and "does not prevent" in text


def test_am_58_the_stored_verdict_counts_not_the_exit_code_in_the_file():
    text = _flat(_gate_step(2))
    assert "The result that krun stored counts." in text and "exitCode in RESULT.json can be non-zero while the stored verdict is PASS" in text


def test_row_17_a_repair_is_a_new_attempt_and_unverified_never_enters_the_fix_loop():
    step = _gate_step(6)
    assert 'krun task-start --task <task> --repair "<reason>"' in step and "new attempt" in _flat(step)
    assert re.search(r"UNVERIFIED never enters (this|the fix) loop", _flat(step))


def test_row_18_the_red_team_runs_under_a_fingerprint_and_also_on_unverified():
    step = _gate_step(7)
    head = _flat(step.partition("**Scope")[0])
    assert re.search(r"returns PASS or UNVERIFIED", head)
    found = [call.text for call in calls(step) if call.op == "fingerprint"]
    assert "--role red-team" in found[0] and "--compare" in found[1]


def test_row_19_closeout_commit_contents_order_and_telemetry():
    step = _gate_step(8)
    for name in (".planning/HANDOFF.md", ".planning/specs/<run-id>/CLOSEOUT.md", "DEFERRED.md", "ASSUMPTIONS.md", "LESSONS-LEARNED.md"):
        assert name in step, name
    ledger = _cut(step + "\nEND", "**Telemetry ledger closeout", "\nEND")
    _in_order(ledger, "save", "question", "answer")
    text = _flat(ledger)
    assert "telemetry-row.json" in text and text.index("--name telemetry-row.json") < text.index("kata_telemetry.append_ledger_row(<resolved path>, row)")
    end = _flat(step.partition("**Advisor after-action rollup")[0])
    alone = end.partition("Without the closeout module you do all of it:")[2]
    assert end.index("krun save") < end.index("Without the closeout module") and "krun close --incomplete" in end
    assert alone.index("CLOSEOUT.md") < alone.index("make the closeout commit") < alone.index("krun sweep") < alone.index("krun close")


# --- kata-worktree ------------------------------------------------------------


def test_worktree_recipe_is_made_of_command_calls():
    recipe = _section("## Recipe", WORKTREE)
    _in_order(recipe, "begin", "task-start", "integrate", "sweep", "close")
    assert not re.search(r"\bgit (-C|worktree|merge|branch)\b", recipe)
    assert "[[kata-orchestrate]]" in recipe


def test_worktree_rules_have_no_shared_worktree():
    rules = _flat(_section("## Rules", WORKTREE))
    assert "Every task gets its own worktree" in rules and "share" not in rules.partition("Branch from")[0]


def test_l19_removal_rules():
    text = _flat(_section("## Removing worktrees", WORKTREE))
    for wanted in ("merged", "integration check passed", "uncommitted", "still uses", "deletes no branch", "never forced"):
        assert wanted in text, wanted
    assert "right after the integration check" in text and "git status --porcelain" in text and "Never delete" in text


def test_am_114_findings_that_share_a_file_share_a_task():
    """`krun` refuses a plan in which two tasks own one file, so no text may ask for that."""
    phase = _flat(_text().partition("\n## Fix-application phase")[2].partition("\n## ")[0])
    assert "Findings whose repairs touch the same file share one task" in phase
    rubric = _flat((ROOT / "skills/plan/kata-plan/RUBRIC.md").read_text(encoding="utf-8"))
    standard = _flat((ROOT / "skills/plan/kata-plan-standard/SKILL.md").read_text(encoding="utf-8"))
    assert "(one wave after another)" not in rubric and "sequence shared-file contention" not in standard
    assert "one file has one owner" in rubric and "one file has one owner" in standard


def test_am_113_every_text_that_writes_the_design_or_the_plan_names_the_place():
    """The freeze commit takes them from no other place."""
    for name in ("skills/plan/kata-design-doc/SKILL.md", "protocol/authored-artifact-gate.md",
                 *(f"skills/plan/kata-plan-{tier}/SKILL.md" for tier in ("essential", "standard", "advanced"))):
        text = _flat((ROOT / name).read_text(encoding="utf-8"))
        places = [text[found.end():found.end() + 80] for found in re.finditer(r"writ(?:ing|ten) it into the main tree", text)]
        assert places and all(".planning/specs/<name>/" in place for place in places), (name, places)
