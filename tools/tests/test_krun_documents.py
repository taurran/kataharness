"""Runs that write only documents (continuous-runs C7): the rules for a document, and one whole chain."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from krun_runkit import PLAN_PATH, plan_text
from test_krun import MESSAGE, Fresh, installed, quiet_machine, session_record, write  # noqa: F401
from test_krun_permission import FULL, launched

import krun_documents
import krun_plan
from krun_env import Refusal

CHAIN = {
    "a": {"ownership": ["docs/a.md"], "verify": [{"documents": ["docs/a.md"]}]},
    "b": {"ownership": ["docs/b.md"], "verify": [{"documents": ["docs/b.md"]}]},
    "c": {"ownership": ["docs/c.md"], "verify": [{"documents": ["docs/c.md"]}]},
    "synthesis": {"ownership": ["docs/synthesis.md"], "verify": [{"documents": ["docs/synthesis.md"]}], "depends_on": ["a", "b", "c"]},
    "handoff": {"ownership": ["docs/handoff.md"], "verify": [{"documents": ["docs/handoff.md"]}], "depends_on": ["synthesis"]},
}


def study(name: str, body: str = "It holds [S1].", sources: str = "- [S1] a book, page 3", open_points: str = "Nothing is open.") -> str:
    return f"# {name}\n\n{body}\n\n## Sources\n\n{sources}\n\n## Uncertainty\n\n{open_points}\n"


def found(tmp_path: Path, text: str | bytes, task: str = "a", tasks=CHAIN) -> list[str]:
    plan = krun_plan.parse_plan(plan_text(tasks), PLAN_PATH)
    place = tmp_path / "docs" / f"{task}.md"
    place.parent.mkdir(exist_ok=True)
    place.write_bytes(text if isinstance(text, bytes) else text.encode())
    return [one.removeprefix(f"docs/{task}.md: ") for one in krun_documents.problems(tmp_path, plan, [task])]


@pytest.mark.parametrize("text", [
    study("A"),
    study("A").replace("\n", "\r\n"),
    study("A", "It holds [S1] and [S-two].", "1. [S1] a book\n2. [S-two]: https://example.com"),
    study("A", sources="| id | where |\n|---|---|\n| [S1] | a book |"),
    study("A", open_points="- [U-a-1] the number in [S1] is from 2019"),
    study("A").replace("## Sources", "### 7. Sources").replace("## Uncertainty", "## Uncertainties"),
    study("A") + "\n## Next\n\nMore [S1].\n",
    study("A", "It holds [S1]. [Setup](../docs/a.md) is a link, and `[S9]` and `[x](gone.md)` are code.\n\n```\n[S8] [x](gone.md)\n```"),
    study("A", "It holds [S1](#sources) and [S2].", "- [S1](https://example.com) a page\n- **[S2]** a book"),
    study("A", "It holds [S1, S2]. [SQLite] and [Setup][setup] are links.\n\n- a list\n\n    ```\n    [S9]\n    ```\n\n> ~~~\n> [S8]\n> ~~~\n\n[SQLite]: https://example.com\n[setup]: b.md", "- [S1] `src/krun.py`\n\n| [S2] | `x.py` |"),
    study("A", "It holds [S1], see [b](../docs/a.md#part), [web](https://example.com/x) and [here](#sources)."),
])
def test_c7_a_document_with_sources_and_uncertainty_passes(tmp_path, text):
    assert found(tmp_path, text) == []


@pytest.mark.parametrize(("text", "said"), [
    (b"", "it is empty"),
    (b"\xff\xfe", "not UTF-8"),
    ("# A\n\nIt holds.\n", "no section Sources"),
    (study("A", "It holds."), "cites no source"),
    (study("A", "It holds [S1] and [S2]."), "cites S2"),
    (study("A", "It holds [S1, S9]."), "cites S9"),
    (study("A", sources="- [S1]"), "says nothing about where"),
    (study("A", open_points=""), "Uncertainty is empty"),
    (study("A").replace("## Uncertainty", "## Doubts"), "no section Uncertainty"),
    (study("A", open_points="[U-b-1] not mine"), "belong to no task"),
    (study("A", "It holds [S1], see [x](gone.md)."), "gone.md leads to no file"),
    (study("A", "It holds [S1], see [x](../../outside.md)."), "leads to no file"),
    (study("A").replace("## Sources", "```\n## Sources").replace("## Uncertainty", "```\n## Uncertainty"), "no section Sources"),
])
def test_c7_what_is_missing_is_said(tmp_path, text, said):
    assert any(said in one for one in found(tmp_path, text)), found(tmp_path, text)


def test_c7_an_open_point_is_carried_on_until_it_is_resolved(tmp_path):
    for name in "abc":
        assert found(tmp_path, study(name, open_points=f"- [U-{name}-1] is not certain"), name) == []
    lost = found(tmp_path, study("S", open_points="- [U-a-1] resolved: [S1] says so\n- [U-b-1] is still open"), "synthesis")
    assert lost == ["the open point U-c-1 of c is gone. Carry it on in Uncertainty, or say there how it was resolved"]
    assert found(tmp_path, study("S", open_points="- [U-a-1] resolved: [S1] says so\n- [U-b-1], [U-c-1] are still open"), "synthesis") == []
    assert len(found(tmp_path, study("H"), "handoff")) == 2
    assert found(tmp_path, study("H", open_points="[U-b-1] and [U-c-1] are open\n\n[U-a-1] resolved: in the synthesis"), "handoff") == []
    assert found(tmp_path, study("H", open_points="[U-b-1] and [U-c-1] are open"), "handoff") == []


@pytest.mark.parametrize("line", ["[U-a-1] unresolved: the cost", "[U-a-1] not resolved: the cost", "`[U-a-1]` the cost, to be resolved: later", "[U-a-1] the cost"])
def test_c7_an_open_point_stays_open_in_other_words(line):
    assert krun_documents.open_points(study("A", open_points=line)) == {"U-a-1"}
    assert krun_documents.open_points(study("A", open_points="[U-a-1] Resolved: [S1] names it")) == set()


@pytest.mark.parametrize(("task", "code"), [
    ({"ownership": ["app.py"], "verify": [{"documents": ["app.py"]}]}, "not-a-document"),
    ({"ownership": ["docs/"], "verify": [{"documents": ["docs/a.md"]}]}, "not-a-document"),
    ({"ownership": ["AGENTS.md"], "verify": [{"documents": ["AGENTS.md"]}]}, "not-a-document"),
    ({"ownership": ["x/SKILL.md"], "verify": [{"documents": ["x/SKILL.md"]}]}, "not-a-document"),
    ({"ownership": [".github/a.md"], "verify": [{"documents": [".github/a.md"]}]}, "not-a-document"),
    *[({"ownership": [name], "verify": [{"documents": [name]}]}, "not-a-document") for name in ("requirements-dev.txt", "x/CMakeLists.txt", ".claude/agents/x.md", "x/.cursor/rules/y.md")],
    ({"ownership": ["a.md", "b.csv"], "verify": [{"documents": ["a.md"]}]}, "documents-only"),
    ({"ownership": ["a.md"], "verify": [{"command": "true"}]}, "documents-only"),
    ({"ownership": ["a.md", "b.md"], "verify": [{"documents": ["a.md"]}]}, "documents-only"),
    ({"ownership": ["a.md"], "verify": [{"documents": ["a.md"]}], "installs": True}, "documents-only"),
])
def test_c7_a_documents_run_takes_no_other_work(task, code):
    with pytest.raises(Refusal) as refusal:
        krun_documents.refuse_unusable(krun_plan.parse_plan(plan_text({"T1": task}), PLAN_PATH))
    assert refusal.value.code == code


def test_c7_the_ending_counts_in_any_case(tmp_path):
    tasks = {"a": {"ownership": ["docs/A.MD"], "verify": [{"documents": ["docs/A.MD"]}]}}
    write(tmp_path / "docs" / "A.MD", "x")
    assert len(krun_documents.problems(tmp_path, krun_plan.parse_plan(plan_text(tasks), PLAN_PATH), ["a"])) == 2


@pytest.mark.parametrize("entry", [{"documents": []}, {"documents": ["../a.md"]}, {"documents": ["a.md"], "command": "x"}, {"documents": "a.md"}])
def test_c7_a_wrong_entry_is_refused(entry):
    with pytest.raises(Refusal) as refusal:
        krun_plan.parse_plan(plan_text({"T1": {"ownership": ["a.md"], "verify": [entry]}}), PLAN_PATH)
    assert refusal.value.code == "plan-invalid"


@pytest.mark.skipif(os.name == "nt", reason="the stand-in for Codex is a shell script")
def test_c7_three_studies_a_synthesis_and_a_handoff_from_one_answer_to_close(tmp_path, installed, capsys):  # noqa: F811
    """The whole chain with Full Access: one question, three workers at once, a red check and its repair, and no test of the project."""
    kit = Fresh(tmp_path, installed, capsys, files={".gitignore": ".kata/\n/INTENT.md\n/kata.config\n/PLAN.md\n", "test_x.py": "raise SystemExit('a project test ran')\n"})
    deps = session_record(kit, **FULL)
    write(kit.repo / "INTENT.md", "# Intent\n")
    write(kit.repo / "kata.config", json.dumps({"mode": "essential", "target": {"kind": "existing", "baselineGate": "false"}}))
    write(kit.repo / PLAN_PATH, plan_text(CHAIN))

    def do(op: str, *argv: object, exit: int = 0, code: str | None = None) -> dict:
        answer = kit.krun(op, *[str(part) for part in argv], deps=deps)
        assert (answer.exit, answer.code) == (exit, code), (op, answer.text)
        return answer.json["data"]

    def build(task: str, text: str, exit: int = 0) -> None:
        place = Path(kit.record["tasks"][task]["attempts"][-1]["path"])
        write(place / "docs" / f"{task}.md", text)
        do("task-stopped", "--task", task)
        do("stop-check", "--task", task, "--worker-replied", "yes")
        do("task-commit", "--task", task, "--file", f"docs/{task}.md", *MESSAGE, exit=exit)

    launched(kit, deps=deps, approval="full-access", ask_once="", path="docs/", max_tasks="9", work="documents", goal_paused=None)
    started = do("start-checks", "--plan", PLAN_PATH)
    assert started["startingCheck"]["noTests"] is True and started["startingCheck"]["result"] is None
    do("commit", "--kind", "freeze", "--from-main", PLAN_PATH, *MESSAGE)
    for task in "abc":
        do("task-start", "--task", task)
    do("task-start", "--task", "synthesis", exit=2, code="dependency-not-done")
    for task in "abc":
        build(task, study(task, open_points=f"- [U-{task}-1] is not certain"))
        do("integrate", "--task", task)
        checked = do("integration-check")
    assert checked["result"]["commands"][0]["argv"][0] == "(Kata reads)"
    do("task-start", "--task", "synthesis")
    build("synthesis", study("S", open_points="- [U-a-1] is open"), exit=1)  # two open points were dropped
    do("task-start", "--task", "synthesis", "--continue")
    build("synthesis", study("S", open_points="- [U-a-1] is open\n- [U-b-1] resolved: [S1]\n- [U-c-1] is open"))
    do("integrate", "--task", "synthesis")
    do("integration-check")
    do("resume")
    do("task-start", "--task", "handoff")
    build("handoff", study("H", open_points="[U-a-1] and [U-c-1] are open"))
    do("integrate", "--task", "handoff")
    do("integration-check")
    do("check", "--level", "mutation", "--select", "x.json", exit=2, code="documents-only")
    judged = do("fingerprint", "--role", "evaluator")["fingerprint"]
    do("check", "--level", "evaluation", "--fingerprint", judged, "--select", "test_x.py", exit=2, code="cannot-select")
    do("check", "--level", "evaluation", "--fingerprint", judged)
    assert do("verdict", "--fingerprint", judged, "--evaluator", "PASS")["verdict"] == "PASS"
    evidence = Path(kit.record["integration"]["path"]) / ".kata"
    assert json.loads((evidence / "footprint.json").read_text())["codeBearing"] is False and json.loads((evidence / "RESULT.json").read_text())["exitCode"] == 0
    do("sweep")
    do("close")
    status = do("status")
    assert status["stages"]["completed"] is True and status["scope"]["used"]["tasks"] == 6 and status["open"] is False
